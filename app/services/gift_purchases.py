"""Create an immutable non-payable quote for the chosen wish product.

A quote never grants access and cannot trigger a payment. An integration must
later link it to a verified payment and a delivery entitlement.
"""
from __future__ import annotations

import hashlib
import json
from decimal import Decimal, InvalidOperation
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.crm.models import GiftPurchase
from app.services.settings_service import get_setting

CHOICES = frozenset({"collage", "video", "both"})
COLLAGE_PRICE_KEY = "wayforpay_wallpaper_price_uah"
VIDEO_PRICE_KEY = "wayforpay_video_story_price_uah"


class GiftPriceUnavailable(ValueError):
    """A selected product has no valid tariff; no quote or payment exists."""

    def __init__(self, product: str):
        self.product = product
        super().__init__(f"{product.capitalize()} price must be configured before quoting")


async def db_price(session: AsyncSession, key: str, fallback: Decimal | None = None) -> Decimal | None:
    raw = await get_setting(session, key, "" if fallback is None else str(fallback))
    try:
        value = Decimal(raw)
    except (InvalidOperation, TypeError, ValueError):
        return None
    if not value.is_finite() or not 0 < value <= 100000 or value.as_tuple().exponent < -2:
        return None
    return value



def quote_amounts(
    choice: str, *, collage_price: Decimal | None, video_price: Decimal | None
) -> tuple[Decimal, Decimal, Decimal]:
    if choice not in CHOICES:
        raise ValueError("Unsupported gift product")
    if choice in {"collage", "both"} and (
        collage_price is None or not collage_price.is_finite() or collage_price <= 0
    ):
        raise GiftPriceUnavailable("collage")
    if choice in {"video", "both"} and (
        video_price is None or not video_price.is_finite() or video_price <= 0
    ):
        raise GiftPriceUnavailable("video")
    amounts = (
        collage_price if choice in {"collage", "both"} else Decimal("0"),
        video_price if choice in {"video", "both"} else Decimal("0"),
    )
    for key, amount in zip(("collage", "video"), amounts, strict=True):
        if amount.as_tuple().exponent < -2 or amount > 100000:
            raise GiftPriceUnavailable(key)
    return (*amounts, sum(amounts, Decimal("0")))


def quote_key(
    user_id: int,
    *,
    choice: str,
    goals: list[str],
    photos: list[str],
    style: str,
    collage_amount: Decimal,
    video_amount: Decimal,
    photo_digests: list[str] | None = None,
) -> str:
    snapshot = {
        "owner": user_id,
        "choice": choice,
        "goals": goals,
        "photos": photos,
        "photo_digests": photo_digests,
        "style": style,
        "collage_uah": str(collage_amount),
        "video_uah": str(video_amount),
    }
    return hashlib.sha256(
        json.dumps(snapshot, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


async def selected_gift_amounts(
    factory: async_sessionmaker[AsyncSession] | None, settings: Settings, choice: str,
) -> tuple[Decimal, Decimal, Decimal]:
    """Read only tariffs for requested deliverables, never create a payable order."""
    collage = settings.wayforpay_wallpaper_price_uah if choice in {"collage", "both"} else None
    video = settings.wayforpay_video_story_price_uah if choice in {"video", "both"} else None
    if factory is not None:
        async with factory() as session:
            if choice in {"collage", "both"}:
                collage = await db_price(session, COLLAGE_PRICE_KEY, collage)
            if choice in {"video", "both"}:
                video = await db_price(session, VIDEO_PRICE_KEY, video)
    return quote_amounts(choice, collage_price=collage, video_price=video)


async def create_gift_quote(
    factory: async_sessionmaker[AsyncSession],
    *,
    settings: Settings,
    user_id: int,
    choice: str,
    goals: list[str],
    photo_paths: list[str | Path],
    style: str,
) -> GiftPurchase:
    if user_id < 1 or style not in {"dark", "light", "color"}:
        raise ValueError("Invalid owner or visual style")
    if not 5 <= len(goals) <= 9 or any(not value.strip() for value in goals):
        raise ValueError("The gift requires 5 to 9 nonempty goals")
    paths = [str(path) for path in photo_paths]
    if not 1 <= len(paths) <= 7 or any(not Path(path).is_absolute() for path in paths):
        raise ValueError("The gift requires 1 to 7 absolute source photo paths")
    # A photo may be replaced at the same path during a resumed Telegram order.
    # Bind the quote to the actual bytes, not only its mutable file path.
    photo_digests = []
    for path in paths:
        digest = hashlib.sha256()
        with open(path, "rb") as source:
            for chunk in iter(lambda: source.read(1024 * 1024), b""):
                digest.update(chunk)
        photo_digests.append(digest.hexdigest())
    async with factory() as session:
        collage_price = (await db_price(session, COLLAGE_PRICE_KEY, settings.wayforpay_wallpaper_price_uah)
                         if choice in {"collage", "both"} else None)
        video_price = (await db_price(session, VIDEO_PRICE_KEY, settings.wayforpay_video_story_price_uah)
                       if choice in {"video", "both"} else None)
        collage, video, total = quote_amounts(choice, collage_price=collage_price, video_price=video_price)
        request_key = quote_key(
            user_id, choice=choice, goals=goals, photos=paths,
            style=style, collage_amount=collage, video_amount=video,
            photo_digests=photo_digests,
        )
        existing = await session.scalar(
            select(GiftPurchase).where(GiftPurchase.request_key == request_key)
        )
        if existing is not None:
            return existing
        purchase = GiftPurchase(
            request_key=request_key, telegram_user_id=user_id,
            product_choice=choice,
            includes_collage=choice in {"collage", "both"},
            includes_video=choice in {"video", "both"},
            currency="UAH", collage_amount=collage, video_amount=video,
            total_amount=total, goals=list(goals),
            photo_paths=paths, visual_style=style, status="quoted",
        )
        session.add(purchase)
        try:
            await session.commit()
        except IntegrityError:
            # Two concurrent requests with the same key produce a single quote.
            await session.rollback()
            existing = await session.scalar(
                select(GiftPurchase).where(GiftPurchase.request_key == request_key)
            )
            if existing is None:
                raise
            return existing
        await session.refresh(purchase)
        return purchase
