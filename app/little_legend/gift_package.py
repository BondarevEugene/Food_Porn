"""Commercial gift package: private dedication and explicit server-side pricing."""
from __future__ import annotations

import os
import unicodedata
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models import AppSetting
from app.little_legend.pilot_cover import PILOT_COVER_SCENE_ID
from app.little_legend.writer_queue import JobStatus

if TYPE_CHECKING:
    from app.config import Settings
    from app.little_legend.illustration_queue_store import IllustrationJob
    from app.little_legend.router import StoryDraft

BASE_PRICE_KEY = "little_legend_digital_price_uah"
GIFT_SURCHARGE_KEY = "little_legend_gift_surcharge_uah"
DEDICATION_LIMIT = 280


class BookPackage(StrEnum):
    STANDARD = "standard"
    GIFT = "gift"


@dataclass(frozen=True)
class GiftPrice:
    base_minor: int
    surcharge_minor: int

    @property
    def total_minor(self) -> int:
        return self.base_minor + self.surcharge_minor


def package_checkout_allowed(story_id: int) -> bool:
    """The reviewed pilot sample is not a new order; leave its edition untouched."""
    return not (os.getenv("APP_ENV") == "pilot" and story_id == 2)


def test_gift_checkout_enabled(settings: Settings) -> bool:
    """Opting into test mode must not send a new gift to a production merchant."""
    from app.services.wayforpay import TEST_MERCHANT_ACCOUNT, TEST_MERCHANT_SECRET

    account = settings.wayforpay_merchant_account.strip()
    secret = settings.wayforpay_merchant_secret_key.get_secret_value().strip()
    return (
        settings.wayforpay_test_mode
        and account in {"", TEST_MERCHANT_ACCOUNT}
        and secret in {"", TEST_MERCHANT_SECRET}
    )


def normalized_dedication(value: str) -> str:
    value = unicodedata.normalize("NFC", value)
    if any(unicodedata.category(char).startswith("C") and char not in "\n\r\t" for char in value):
        raise ValueError("invalid_gift_dedication")
    value = " ".join(value.split())
    if not 1 <= len(value) <= DEDICATION_LIMIT:
        raise ValueError("invalid_gift_dedication")
    return value


def _price_minor(raw: str | None) -> int | None:
    if raw is None:
        return None
    if not raw.isascii() or not raw.isdecimal() or len(raw) > 6 or not 0 <= int(raw) <= 100000:
        raise ValueError("invalid_crm_gift_price")
    return int(raw) * 100 or None


async def gift_prices(session: AsyncSession) -> tuple[int | None, GiftPrice | None]:
    """Read base/supplement in one DB snapshot; zero disables the corresponding offer."""
    rows = (await session.execute(select(AppSetting.key, AppSetting.value).where(
        AppSetting.key.in_((BASE_PRICE_KEY, GIFT_SURCHARGE_KEY))
    ))).all()
    values = dict(rows)
    base = _price_minor(values.get(BASE_PRICE_KEY))
    try:
        surcharge = _price_minor(values.get(GIFT_SURCHARGE_KEY))
    except ValueError:
        # Malformed gift-specific settings must not disable the ordinary book.
        surcharge = None
    return base, GiftPrice(base, surcharge) if base and surcharge else None


def approved_cover_preview_job(
    draft: StoryDraft, jobs: list[IllustrationJob], *, story_id: int, owner_id: int,
) -> IllustrationJob | None:
    """Match the paid book cover rule, preferring its dedicated pilot art if present."""
    graph, manuscript = draft.graph, draft.manuscript
    if graph is None or not graph.nodes or manuscript is None or not manuscript.parent_approved:
        return None
    first = min(graph.nodes, key=lambda node: node.order)
    matches = [chapter for chapter in manuscript.chapters if chapter.scene_id == first.id]
    if len(matches) != 1 or not matches[0].approved:
        return None
    choose_scene = (
        PILOT_COVER_SCENE_ID
        if any(job.scene_id == PILOT_COVER_SCENE_ID for job in jobs) else first.id
    )
    covers = [job for job in jobs if job.scene_id == choose_scene]
    if len(covers) != 1:
        return None
    cover = covers[0]
    if (
        cover.owner_id != owner_id or cover.story_id != story_id
        or cover.premium_manifest_fingerprint is not None
        or cover.status != JobStatus.COMPLETED
        or cover.expected_revision != matches[0].revision
    ):
        return None
    return cover
