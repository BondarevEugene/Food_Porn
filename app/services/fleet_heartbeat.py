"""Publish opt-in, anonymous operational signals to the configured OmniBotCRM."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import re
import time
from dataclasses import dataclass, field
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
from aiogram import Bot
from aiogram.exceptions import TelegramAPIError

from app.services import (
    managed_channels,
    managed_commerce,
    managed_menu_steps,
    managed_presentation,
    managed_storefront,
)

logger = logging.getLogger(__name__)
INTERVAL_SECONDS = 60


@dataclass(frozen=True)
class FleetHeartbeat:
    origin: str
    bot_key: str
    secret: str = field(repr=False)
    inventory: dict | None = None
    channel_presence: dict | None = None
    commerce_presence: dict | None = None

    @classmethod
    def from_settings(cls, settings) -> FleetHeartbeat | None:
        url = getattr(settings, "omni_fleet_crm_url", "").strip()
        if not url:
            return None
        secret = settings.omni_fleet_ingest_secret.get_secret_value()
        key = settings.omni_fleet_bot_key.strip()
        try:
            target = urlsplit(url)
            valid = (
                target.scheme == "https" and target.hostname and not target.username
                and not target.password and target.path in ("", "/")
                and not target.query and not target.fragment and target.port in (443, None)
                and re.fullmatch(r"[a-z0-9_-]{1,64}", key) and len(secret) >= 24
            )
        except ValueError:
            valid = False
        if not valid:
            logger.warning("Fleet heartbeat disabled: invalid origin or credentials")
            return None
        inventory = None
        channel_presence = None
        commerce_presence = None
        if url.rstrip("/") == managed_presentation.ORIGIN and key == "food_porn":
            try:
                inventory = managed_presentation.payment_inventory(settings)
            except (AttributeError, ValueError):
                # Keep the heartbeat available when status data is incomplete.
                logger.warning("Payment configuration status unavailable")
            try:
                channel_presence = managed_channels.readiness(settings)
            except (AttributeError, ValueError):
                logger.warning("Channel configuration status unavailable")
            try:
                commerce_presence = managed_commerce.inventory(settings)
            except (AttributeError, ValueError):
                logger.warning("Commerce configuration status unavailable")
        return cls(url.rstrip("/"), key, secret, inventory, channel_presence, commerce_presence)

    async def send_once(self, bot: Bot, client: httpx.AsyncClient) -> int:
        identity = await bot.get_me(request_timeout=5)
        data = {
            "type": "bot.fleet_heartbeat",
            "event_id": uuid4().hex,
            "data": {"telegram_bot_id": identity.id, "telegram_username": identity.username},
        }
        raw = json.dumps(data, separators=(",", ":")).encode()
        stamp = str(int(time.time()))
        signature = hmac.new(self.secret.encode(), stamp.encode() + b"." + raw, hashlib.sha256)
        response = await client.post(
            f"{self.origin}/api/v1/events", content=raw,
            headers={"X-Bot-Key": self.bot_key, "X-Timestamp": stamp,
                     "X-Signature": signature.hexdigest(), "Content-Type": "application/json"},
        )
        response.raise_for_status()
        result = response.json()
        if not isinstance(result, dict) or result.get("ok") is not True:
            raise ValueError("Fleet signal not acknowledged")
        return identity.id

    async def run(self, bot: Bot) -> None:
        async with httpx.AsyncClient(timeout=5, follow_redirects=False) as client:
            while True:
                try:
                    ident = await self.send_once(bot, client)
                    logger.info("OmniFactory fleet heartbeat acknowledged")
                    await asyncio.gather(
                        managed_menu_steps.refresh(
                            client, origin=self.origin, key=self.bot_key, secret=self.secret, telegram_id=ident,
                            prefer_flexible=True,
                        ),
                        managed_commerce.refresh(
                            client, origin=self.origin, key=self.bot_key, secret=self.secret, telegram_id=ident,
                            presence=self.commerce_presence,
                        ),
                        managed_channels.refresh(
                            client, origin=self.origin, key=self.bot_key, secret=self.secret, telegram_id=ident,
                            presence=self.channel_presence,
                        ),
                        managed_presentation.refresh(
                            client, origin=self.origin, key=self.bot_key, secret=self.secret, telegram_id=ident,
                            inventory=self.inventory,
                        ),
                        managed_storefront.refresh(
                            client, origin=self.origin, key=self.bot_key, secret=self.secret, telegram_id=ident,
                        ),
                    )
                except (httpx.HTTPError, TelegramAPIError, TimeoutError, ValueError) as exc:
                    logger.warning("Fleet heartbeat not confirmed (%s)", type(exc).__name__)
                await asyncio.sleep(INTERVAL_SECONDS)
