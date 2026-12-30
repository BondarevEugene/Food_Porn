"""Transactional review storage using the existing app_settings table."""

import json
from dataclasses import asdict
from uuid import uuid4

from sqlalchemy import select

from app.config import get_settings
from app.database.models import AppSetting, Customer, Menu, MenuStatus
from app.services.portrait_appearance import PRESETS
from app.services.portrait_review import ROLES, PortraitReview
from app.services.seasonal_looks import seasonal_catalog, seasonal_prompt
from app.services.settings_service import get_vip_users


class PortraitReviewStore:
    def __init__(self, session, *, username: str | None = None):
        self.session = session
        self.username = username

    async def _locked(self, menu_id: int, customer_id: int):
        menu = await self.session.scalar(
            select(Menu).where(Menu.id == menu_id).with_for_update()
        )
        if menu is None or menu.customer_id != customer_id:
            raise ValueError("Order unavailable")
        key = f"portrait_review:{menu_id}"
        row = await self.session.get(AppSetting, key)
        return key, row

    async def change(self, menu_id: int, customer_id: int, operation, *, limit: int = 2):
        """Caller must commit before starting any external generation."""
        key, row = await self._locked(menu_id, customer_id)
        payload = json.loads(row.value) if row else {}
        review = PortraitReview(**payload["review"]) if row else PortraitReview(
            included_revisions=max(0, limit)
        )
        customer = await self.session.get(Customer, customer_id)
        if customer is not None:
            settings = get_settings()
            if customer.telegram_user_id in settings.admin_telegram_ids:
                review.included_revisions = -1
            else:
                names = await get_vip_users(self.session, settings.default_vip_users)
                candidate = (self.username or "").strip().lstrip("@").casefold()
                if self.username is not None:
                    payload["verified_username"] = candidate
                else:
                    candidate = payload.get("verified_username", "")
                vip = customer.telegram_user_id in settings.free_generation_telegram_ids or (
                    bool(candidate) and candidate in {name.strip().lstrip("@").casefold() for name in names}
                )
                setting_key = "portrait_revision_vip" if vip else "portrait_revision_standard"
                setting = await self.session.get(AppSetting, setting_key)
                default = 20 if vip else 5
                try:
                    review.included_revisions = min(100, max(0, int(setting.value))) if setting else default
                except (ValueError, TypeError):
                    review.included_revisions = default
        result = operation(review, payload)
        payload["review"] = asdict(review)
        value = json.dumps(payload, ensure_ascii=False)
        if row is None:
            self.session.add(AppSetting(key=key, value=value))
        else:
            row.value = value
        await self.session.flush()
        return result

    async def reserve(self, menu_id: int, customer_id: int, role: str):
        def operation(review, payload):
            review.begin_revision(role)
            token = uuid4().hex
            payload["reservation"] = token
            return token

        return await self.change(menu_id, customer_id, operation)

    async def complete(self, menu_id: int, customer_id: int, role: str,
                       token: str, variant: str):
        def operation(review, payload):
            if payload.get("reservation") != token or review.pending_role != role:
                raise ValueError("Stale revision")
            review.record(role, variant)
            payload.pop("reservation", None)

        await self.change(menu_id, customer_id, operation)

    async def fail(self, menu_id: int, customer_id: int, token: str):
        """Release a failed reservation without refunding an uncertain API charge."""
        def operation(review, payload):
            if payload.get("reservation") != token or not review.pending_role:
                raise ValueError("Stale revision")
            review.pending_role = None
            payload.pop("reservation", None)

        await self.change(menu_id, customer_id, operation)

    async def initialize(self, menu_id: int, customer_id: int,
                         portraits: dict[str, str], *, limit: int = 2):
        def operation(review, payload):
            for role, variant in portraits.items():
                if not review.variants[role]:
                    review.record(role, variant)
            return review

        return await self.change(menu_id, customer_id, operation, limit=limit)

    async def read(self, menu_id: int, customer_id: int):
        _, row = await self._locked(menu_id, customer_id)
        if row is None:
            raise ValueError("Gallery unavailable")
        return await self.change(menu_id, customer_id, lambda review, payload: review)

    async def choose(self, menu_id: int, customer_id: int, role: str, index: int):
        def operation(review, payload):
            variants = review.variants.get(role, [])
            if not 0 <= index < len(variants):
                raise ValueError("Unknown variant")
            review.select(role, variants[index])
            return review

        return await self.change(menu_id, customer_id, operation)

    async def approve(self, menu_id: int, customer_id: int):
        return await self.change(
            menu_id, customer_id, lambda review, payload: review.approve()
        )

    async def mode(self, menu_id: int, customer_id: int):
        _, row = await self._locked(menu_id, customer_id)
        if row is None:
            return None
        payload = json.loads(row.value)
        return payload.get("mode") or ("manual" if any(payload["review"]["variants"].values()) else None)

    async def set_mode(self, menu_id: int, customer_id: int, mode: str):
        if mode not in ("auto", "manual"):
            raise ValueError("Unknown portrait mode")

        def operation(review, payload):
            if payload.get("mode") or any(review.variants.values()):
                raise ValueError("Portrait mode already selected")
            payload["mode"] = mode
            if mode == "manual":
                payload["initial_setup"] = "editing"

        await self.change(menu_id, customer_id, operation)

    async def initial_setup(self, menu_id: int, customer_id: int):
        """Read the initial setup state and previously recorded portraits."""
        def operation(review, payload):
            return (
                payload.get("initial_setup"),
                dict(payload.get("appearance", {})),
                dict(payload.get("notes", {})),
                dict(review.selected),
            )

        return await self.change(menu_id, customer_id, operation)

    async def confirm_initial(self, menu_id: int, customer_id: int, role: str):
        """Freeze both initial prompts only after each role is confirmed."""
        def operation(review, payload):
            if role not in ("cover", "spread") or payload.get("initial_setup") != "editing":
                raise ValueError("Initial setup unavailable")
            if review.approved or review.pending_role or any(review.variants.values()):
                raise ValueError("Initial setup unavailable")
            confirmed = payload.setdefault("initial_confirmed", [])
            if role not in confirmed:
                confirmed.append(role)
            ready = set(confirmed) == {"cover", "spread"}
            if ready:
                payload["initial_setup"] = "ready"
            return ready

        return await self.change(menu_id, customer_id, operation)

    async def choose_preset(self, menu_id: int, customer_id: int, role: str, code: str):
        """Freeze a ready-made look for both initial scenes, or one gallery revision.

        Disabled or unknown seasonal buttons fail closed. Existing selections retain
        their snapshot, so admin changes cannot alter an order already in progress.
        """
        if role not in ROLES:
            raise ValueError("Unknown portrait role")
        menu = await self.session.scalar(select(Menu).where(Menu.id == menu_id).with_for_update())
        if menu is None or menu.customer_id != customer_id or menu.status not in (MenuStatus.QUEUED, MenuStatus.FAILED, MenuStatus.PARTIAL_SUCCESS) or menu.source_channel != "telegram":
            raise ValueError("Order unavailable")
        from app.services.kids_menu import kids_theme
        if kids_theme(menu):
            raise ValueError("Kids menu has no personal portraits")
        customer = await self.session.get(Customer, customer_id)
        if customer is None:
            raise ValueError("Customer unavailable")
        if code in PRESETS:
            choices = dict(PRESETS[code])
            note = ""
        else:
            theme = (await seasonal_catalog(self.session)).get(code)
            if theme is None or not theme.available_on():
                raise ValueError("Look unavailable")
            choices = {"makeup": "original", "hair": "original", "retouch": "minimal", "expression": "soft_smile"}
            note = seasonal_prompt(theme, customer.country or "")
        def operation(review, payload):
            if review.approved or review.pending_role:
                raise ValueError("Review locked")
            initial = not any(review.variants.values())
            if initial:
                if payload.get("mode") not in (None, "manual") or payload.get("initial_setup") == "ready":
                    raise ValueError("Initial portrait already selected")
                payload["mode"] = "manual"
                payload["initial_setup"] = "ready"
                payload["initial_confirmed"] = list(ROLES)
                menu.status = MenuStatus.QUEUED
                menu.dispatch_pending = True
                parts = ROLES
            else:
                if not all(review.variants.values()) or not review.can_revise:
                    raise ValueError("Revision unavailable")
                parts = (role,)
            for part in parts:
                payload.setdefault("appearance", {})[part] = dict(choices)
                payload.setdefault("notes", {})[part] = note
                payload.setdefault("presets", {})[part] = code
            return initial, -1 if review.included_revisions == -1 else review.remaining
        return await self.change(menu_id, customer_id, operation)
