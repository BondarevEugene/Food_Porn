"""
==========================================================
FOOD_PORN

Module: Settings Management Service
Layer: Services
==========================================================
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models import AppSetting


async def get_setting(session: AsyncSession, key: str, default: str = "") -> str:
    result = await session.execute(select(AppSetting).where(AppSetting.key == key))
    setting = result.scalars().first()
    return setting.value if setting else default

async def set_setting(session: AsyncSession, key: str, value: str, description: str | None = None) -> None:
    result = await session.execute(select(AppSetting).where(AppSetting.key == key))
    setting = result.scalars().first()
    if setting:
        setting.value = value
        if description:
            setting.description = description
    else:
        setting = AppSetting(key=key, value=value, description=description)
        session.add(setting)
    await session.commit()

async def get_vip_users(session: AsyncSession, default_users: list[str] | None = None) -> list[str]:
    defaults = default_users if default_users is not None else ["Voloshka0602", "MenuDishesForLove", "bondarev_e"]
    val = await get_setting(session, "vip_usernames", ",".join(defaults))
    return [u.strip() for u in val.split(",") if u.strip()]


async def get_paid_test_user_ids(session: AsyncSession) -> set[int]:
    """Return owner IDs that temporarily follow the commercial checkout path."""
    value = await get_setting(session, "paid_test_telegram_ids", "")
    result: set[int] = set()
    for item in value.split(","):
        try:
            if item.strip():
                result.add(int(item.strip()))
        except ValueError:
            continue
    return result

async def get_collage_price(session: AsyncSession) -> int:
    val = await get_setting(session, "collage_price_uah", "500")
    try:
        return int(val)
    except ValueError:
        return 500


PRODUCT_KEYS = ("menu", "gift", "video", "little_legend")
PRODUCT_MODES = ("public", "test", "off")


def product_mode_allows(mode: str, is_admin: bool) -> bool:
    return mode == "public" or (mode == "test" and is_admin)


async def product_modes(session: AsyncSession) -> dict[str, str]:
    return {
        key: await get_setting(session, f"product_availability_{key}", "public")
        for key in PRODUCT_KEYS
    }


async def product_available(product: str, telegram_id: int) -> bool:
    from app.config import get_settings
    from app.database.session import async_session_maker

    if product not in PRODUCT_KEYS:
        return False
    async with async_session_maker() as session:
        mode = await get_setting(session, f"product_availability_{product}", "public")
    return product_mode_allows(mode, telegram_id in get_settings().admin_telegram_ids)
