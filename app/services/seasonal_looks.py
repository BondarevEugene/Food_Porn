"""Owner-managed optional portraits. Disabled themes are never selectable."""
from __future__ import annotations

import json
import re
from datetime import date, datetime
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import select

from app.database.models import AppSetting

PREFIX = "portrait_seasonal:"
MAX_THEMES = 20
BUSINESS_TZ = ZoneInfo("Europe/Kyiv")
NEW_YEAR_START = date(2026, 12, 25)
NEW_YEAR_END = date(2027, 1, 14)


class SeasonalLook(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    code: str = Field(pattern=r"^s_[a-z0-9_]{1,20}$")
    enabled: bool = False
    title_ru: str = Field(min_length=1, max_length=48)
    title_uk: str = Field(min_length=1, max_length=48)
    title_en: str = Field(min_length=1, max_length=48)
    direction: str = Field(min_length=10, max_length=230)
    national: bool = False
    starts_on: date | None = None
    ends_on: date | None = None
    repeat_yearly: bool = False

    @model_validator(mode="after")
    def validate_period(self):
        if (self.starts_on is None) != (self.ends_on is None):
            raise ValueError("Specify both start and end dates, or leave both empty")
        if self.starts_on is None:
            if self.repeat_yearly:
                raise ValueError("Annual repetition requires both dates")
        elif not self.repeat_yearly and self.starts_on > self.ends_on:
            raise ValueError("End date cannot precede start date")
        return self

    def available_on(self, day: date | None = None) -> bool:
        """Manual switch plus inclusive dates evaluated in the Kyiv business timezone."""
        if not self.enabled:
            return False
        if self.starts_on is None or self.ends_on is None:
            return True
        day = day or datetime.now(BUSINESS_TZ).date()
        if not self.repeat_yearly:
            return self.starts_on <= day <= self.ends_on
        start = (self.starts_on.month, self.starts_on.day)
        end = (self.ends_on.month, self.ends_on.day)
        current = (day.month, day.day)
        # E.g. December 25 – January 14 crosses the calendar-year boundary.
        return start <= current <= end if start <= end else current >= start or current <= end

    @field_validator("title_ru", "title_uk", "title_en", "direction")
    @classmethod
    def single_line(cls, value: str) -> str:
        if any(ord(char) < 32 for char in value):
            raise ValueError("Use a single line")
        return value


DEFAULTS = {
    "s_new_year": SeasonalLook(code="s_new_year", enabled=True, starts_on=NEW_YEAR_START, ends_on=NEW_YEAR_END, repeat_yearly=True, title_ru="❄️ Снегурочка",
                              title_uk="❄️ Снігуронька", title_en="❄️ Snow Maiden",
                              direction="Sophisticated Snow Maiden adult holiday look: sapphire velvet dress, white faux-fur trim, silver embroidery, elegant tiara, warm festive lights. Fully clothed, tasteful glamour."),
    "s_santa": SeasonalLook(code="s_santa", enabled=True, starts_on=NEW_YEAR_START, ends_on=NEW_YEAR_END, repeat_yearly=True, title_ru="🎅 Мой Санта",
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
            payload = json.loads(row.value)
            if not isinstance(payload, dict):
                raise ValueError("Invalid stored seasonal look")
            code = row.key.removeprefix(PREFIX)
            # Preserve settings saved before the calendar was introduced; bundled
            # holiday looks acquire their new default dates without altering titles
            # or the owner's switch. Explicit null dates on newer rows stay null.
            if code in ("s_new_year", "s_santa") and not any(
                key in payload for key in ("starts_on", "ends_on", "repeat_yearly")
            ):
                payload.update(starts_on=NEW_YEAR_START, ends_on=NEW_YEAR_END, repeat_yearly=True)
            model = SeasonalLook.model_validate(payload)
            if row.key != PREFIX + model.code:
                raise ValueError("Seasonal look key mismatch")
            result[model.code] = model
        except (ValueError, TypeError):
            code = row.key.removeprefix(PREFIX)
            if code in result:
                result[code] = result[code].model_copy(update={"enabled": False})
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
    await session.merge(AppSetting(key=PREFIX + look.code, value=look.model_dump_json(),
                                   description="Owner-managed seasonal portrait look"))
