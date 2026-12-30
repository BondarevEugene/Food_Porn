"""Owner-managed optional portraits. Disabled themes are never selectable."""
from __future__ import annotations

import json
import re

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select

from app.database.models import AppSetting

PREFIX = "portrait_seasonal:"
MAX_THEMES = 20


class SeasonalLook(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    code: str = Field(pattern=r"^s_[a-z0-9_]{1,20}$")
    enabled: bool = False
    title_ru: str = Field(min_length=1, max_length=48)
    title_uk: str = Field(min_length=1, max_length=48)
    title_en: str = Field(min_length=1, max_length=48)
    direction: str = Field(min_length=10, max_length=230)
    national: bool = False

    @field_validator("title_ru", "title_uk", "title_en", "direction")
    @classmethod
    def single_line(cls, value: str) -> str:
        if any(ord(char) < 32 for char in value):
            raise ValueError("Use a single line")
        return value


DEFAULTS = {
    "s_new_year": SeasonalLook(code="s_new_year", enabled=True, title_ru="❄️ Снегурочка",
                              title_uk="❄️ Снігуронька", title_en="❄️ Snow Maiden",
                              direction="Sophisticated Snow Maiden adult holiday look: sapphire velvet dress, white faux-fur trim, silver embroidery, elegant tiara, warm festive lights. Fully clothed, tasteful glamour."),
    "s_santa": SeasonalLook(code="s_santa", enabled=True, title_ru="🎅 Мой Санта",
                           title_uk="🎅 Мій Санта", title_en="🎅 My Santa",
                           direction="Sophisticated adult masculine Santa holiday look: burgundy velvet tailored coat, ivory faux-fur trim, subtle gold accents, warm festive lights. Preserve natural hair and beard; no fake beard."),
    "s_national": SeasonalLook(code="s_national", title_ru="🌾 Национальный наряд",
                              title_uk="🌾 Національне вбрання", title_en="🌾 National attire",
                              direction="Respectful traditional celebratory clothing and textiles appropriate to the explicitly registered country, no caricature.",
                              national=True),
}


async def seasonal_catalog(session) -> dict[str, SeasonalLook]:
    rows = await session.scalars(select(AppSetting).where(AppSetting.key.startswith(PREFIX, autoescape=True)))
    result = dict(DEFAULTS)
    for row in rows:
        try:
            model = SeasonalLook.model_validate_json(row.value)
            if row.key == PREFIX + model.code:
                result[model.code] = model
        except ValueError:
            continue
    return result


def seasonal_prompt(look: SeasonalLook, country: str = "") -> str:
    # Country is a registration label, not a nationality inference or instruction.
    country = country.strip()
    if not country or len(country) > 50 or not re.fullmatch(r"[^\W\d_]+(?:[ .'-][^\W\d_]+)*", country):
        country = ""
    suffix = f" Country label: {country}." if look.national and country else ""
    if look.national and not country:
        suffix = " No country specified; use neutral festive attire."
    return look.direction + suffix


async def store_seasonal(session, look: SeasonalLook) -> None:
    catalog = await seasonal_catalog(session)
    if look.code not in catalog and len(catalog) >= MAX_THEMES:
        raise ValueError("Maximum 20 seasonal looks")
    await session.merge(AppSetting(key=PREFIX + look.code, value=json.dumps(look.model_dump(), ensure_ascii=False),
                                   description="Owner-managed seasonal portrait look"))
