"""
==========================================================
FOOD_PORN

Module: Database Repositories
Layer: Persistence

Responsibilities:
    - Encapsulate customer, menu, item, and cache queries
    - Persist workflow and generation status changes
    - Keep SQLAlchemy operations out of Telegram handlers
    - Robust normalization and enterprise-grade error handling
==========================================================
"""

import logging
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.database.models import (
    Customer,
    FileKind,
    GeneratedFile,
    GenerationStatus,
    ImageCache,
    ItemCategory,
    Language,
    Menu,
    MenuItem,
    MenuStatus,
    PortmoneSandboxPayment,
    WallpaperExport,
    WallpaperOrder,
    WallpaperSceneVersion,
    WayForPayPayment,
)
from app.services.kids_menu import THEMES, clean_display_name, kids_theme, validate_kids_item
from app.services.menu_format import MENU_FORMATS
from app.services.menu_photo_consent import menu_photo_fingerprint

logger = logging.getLogger(__name__)

SKIP_WORDS = frozenset({"пас", "pass", "skip", "пропустить"})


def is_skipped_title(title: str) -> bool:
    return title.strip().casefold() in SKIP_WORDS


class CustomerRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def by_telegram_id(self, telegram_user_id: int) -> Customer | None:
        result = await self.session.execute(
            select(Customer).where(Customer.telegram_user_id == telegram_user_id)
        )
        return result.scalar_one_or_none()

    async def by_phone(self, phone: str) -> Customer | None:
        result = await self.session.execute(select(Customer).where(Customer.phone == phone))
        return result.scalar_one_or_none()

    async def register(
            self,
            *,
            telegram_user_id: int,
            phone: str,
            name: str,
            language: Language,
            country: str,
            city: str,
            source_channel: str = "telegram",
            external_user_id: str | None = None,
    ) -> Customer:
        customer = await self.by_phone(phone)
        if customer is None:
            customer = Customer(
                telegram_user_id=telegram_user_id,
                phone=phone,
                name=name,
                language=language,
                country=country,
                city=city,
                source_channel=source_channel,
                external_user_id=external_user_id,
            )
            self.session.add(customer)
        else:
            customer.telegram_user_id = telegram_user_id
            customer.name = name
            customer.language = language
            customer.country = country
            customer.city = city
            customer.last_seen_at = datetime.now(UTC)
            customer.source_channel = source_channel
            customer.external_user_id = external_user_id
        await self.session.commit()
        await self.session.refresh(customer)
        return customer

    async def touch(self, customer: Customer) -> None:
        customer.last_seen_at = datetime.now(UTC)
        await self.session.commit()


class MenuRepository:
    def __init__(self, session: AsyncSession, *, processing_token: str | None = None, processing_menu_id: int | None = None) -> None:
        self.session = session
        self.processing_token = processing_token
        self.processing_menu_id = processing_menu_id

    async def _commit(self) -> None:
        """Serialize menu writes against lease takeover in the same transaction."""
        if self.processing_token is not None:
            if self.processing_menu_id is None:
                raise ValueError("processing_menu_id required with processing_token")
            row = await self.session.execute(
                select(Menu.processing_token, Menu.processing_lease_until)
                .where(Menu.id == self.processing_menu_id)
                .with_for_update()
            )
            current = row.one_or_none()
            now = await self.session.scalar(select(func.now()))
            if (current is None or current.processing_token != self.processing_token
                    or current.processing_lease_until is None
                    or current.processing_lease_until <= now):
                await self.session.rollback()
                raise RuntimeError(f"Processing lease lost for menu {self.processing_menu_id}")
        await self.session.commit()

    async def create(
        self,
        customer: Customer,
        *,
        source_channel: str | None = None,
        meal_period: str | None = None,
        visual_style: str | None = None,
        managed_menu_step: str | None = None,
        managed_photo_first: str | None = None,
        managed_dish_entry: str | None = None,
    ) -> Menu:
        if managed_photo_first not in (None, "cover", "spread"):
            raise ValueError("Invalid managed photo order")
        if managed_dish_entry not in (None, "cuisine"):
            raise ValueError("Invalid managed dish entry")
        menu = Menu(
            customer_id=customer.id,
            status=MenuStatus.DRAFT,
            source_channel=source_channel or customer.source_channel or "telegram",
            meal_period=meal_period,
            visual_style=visual_style,
            managed_menu_step=managed_menu_step,
            managed_photo_first=managed_photo_first,
            managed_dish_entry=managed_dish_entry,
        )
        self.session.add(menu)
        await self._commit()
        await self.session.refresh(menu)
        return menu

    async def repeat_completed(self, menu_id: int, telegram_user_id: int) -> Menu:
        """Create a fresh draft from a paid order, without copying personal media or payment."""
        original = await self.get(menu_id, full=True, for_update=True)
        if (original is None or original.customer.telegram_user_id != telegram_user_id
                or original.status != MenuStatus.COMPLETED or not original.is_paid):
            raise ValueError("Completed order unavailable")
        draft = Menu(
            customer_id=original.customer_id,
            source_channel="telegram",
            status=MenuStatus.DRAFT,
            meal_period=original.meal_period,
            visual_style=original.visual_style,
            output_format=original.output_format,
            selection_mode=original.selection_mode,
            selected_cuisine=original.selected_cuisine,
            servings=original.servings,
            menu_mood=original.menu_mood,
            include_drinks=original.include_drinks,
            include_dessert=original.include_dessert,
        )
        self.session.add(draft)
        await self.session.flush()
        for item in original.items:
            self.session.add(MenuItem(
                menu_id=draft.id,
                category=item.category,
                meal_slot=item.meal_slot,
                position=item.position,
                title=item.title,
                generation_status=(
                    GenerationStatus.DONE if item.title == "—" else GenerationStatus.PENDING
                ),
            ))
        draft_id = draft.id
        await self._commit()
        return await self.get(draft_id, full=True)

    async def get(self, menu_id: int, *, full: bool = False, for_update: bool = False) -> Menu | None:
        statement = select(Menu).where(Menu.id == menu_id)
        if for_update:
            statement = statement.with_for_update()
        if full:
            statement = statement.options(
                selectinload(Menu.customer), selectinload(Menu.items), selectinload(Menu.files)
            )
        result = await self.session.execute(statement)
        return result.scalar_one_or_none()

    async def add_item(
            self,
            *,
            menu_id: int,
            category: ItemCategory | str,
            position: int,
            title: str,
    ) -> MenuItem:
        """Добавляет блюдо в меню с защитой от несоответствия регистра Enum."""
        normalized_title = title.strip()
        skipped = is_skipped_title(normalized_title)

        # Превращаем категорию в корректный Enum или нижний регистр для БД
        if isinstance(category, str):
            try:
                cat_enum = ItemCategory(category.lower())
            except ValueError:
                cat_enum = ItemCategory.MAIN
        else:
            cat_enum = category

        menu = await self.get(menu_id)
        if menu is not None and kids_theme(menu) and not skipped:
            validate_kids_item(normalized_title, cat_enum)
        item = MenuItem(
            menu_id=menu_id,
            category=cat_enum,
            position=position,
            title="—" if skipped else normalized_title,
            generation_status=GenerationStatus.DONE if skipped else GenerationStatus.PENDING,
        )
        self.session.add(item)
        await self._commit()
        await self.session.refresh(item)
        return item

    async def reset_items(self, menu_id: int) -> None:
        await self.session.execute(delete(MenuItem).where(MenuItem.menu_id == menu_id))
        await self._commit()

    async def replace_category_items(
        self,
        *,
        menu_id: int,
        category: ItemCategory,
        titles: list[str],
    ) -> None:
        menu = await self.get(menu_id)
        if menu is not None and kids_theme(menu):
            for title in titles:
                validate_kids_item(title, category)
        await self.session.execute(
            delete(MenuItem).where(MenuItem.menu_id == menu_id, MenuItem.category == category)
        )
        self.session.add_all(
            MenuItem(
                menu_id=menu_id,
                category=category,
                position=position,
                title=title,
                generation_status=GenerationStatus.PENDING,
            )
            for position, title in enumerate(titles, start=1)
        )
        await self._commit()
        self.session.expire_all()

    async def set_premium_preferences(
        self, menu_id: int, **changes: object
    ) -> Menu:
        """Save an editable menu configuration; never mutate paid orders."""
        allowed = {
            "selection_mode", "selected_cuisine", "visual_style", "servings", "output_format",
            "menu_mood", "include_drinks", "include_dessert", "kids_display_name", "managed_menu_step",
        }
        if not changes or set(changes) - allowed:
            raise ValueError("Invalid menu preference keys")
        menu = await self.get(menu_id, for_update=True)
        if menu is None:
            raise LookupError(f"Menu {menu_id} not found")
        if menu.status not in (MenuStatus.DRAFT, MenuStatus.FAILED) or menu.is_paid:
            raise ValueError("Paid or processing menu preferences cannot be changed")
        if "managed_menu_step" in changes:
            from app.services.managed_menu_steps import transition

            current, next_step = transition(menu.managed_menu_step)
            field = {"mood": "menu_mood", "appearance": "visual_style"}.get(current)
            if not field or field not in changes or changes["managed_menu_step"] != next_step:
                raise ValueError("Managed menu is at a different step")
        if "servings" in changes and (
            type(changes["servings"]) is not int
            or not 1 <= changes["servings"] <= 12
        ):
            raise ValueError("Servings must be 1–12")
        if "selection_mode" in changes and changes["selection_mode"] not in ("manual", "cuisine"):
            raise ValueError("Invalid selection mode")
        if "visual_style" in changes:
            allowed_styles = THEMES if kids_theme(menu) else (
                "premium_dark", "premium_light", "premium_colorful", "dark", "light", "color",
            )
            if changes["visual_style"] not in allowed_styles:
                raise ValueError("Invalid visual style")
        if "kids_display_name" in changes:
            if not kids_theme(menu):
                raise ValueError("A kids name is only used in kids menus")
            name = changes["kids_display_name"]
            if name is not None:
                if not isinstance(name, str):
                    raise ValueError("Invalid name")
                changes["kids_display_name"] = clean_display_name(name)
        if "menu_mood" in changes and changes["menu_mood"] not in (
            "romantic", "cozy", "festive", "light", "refined",
            "family", "sensual", "playful",
        ):
            raise ValueError("Invalid menu mood")
        if "output_format" in changes and changes["output_format"] not in MENU_FORMATS:
            raise ValueError("Invalid menu output format")
        for field, value in changes.items():
            setattr(menu, field, value)
        await self._commit()
        return menu

    async def replace_menu_plan(
        self,
        *,
        menu_id: int,
        entries: list[tuple[str, str, ItemCategory]],
    ) -> None:
        """Replace the complete breakfast/lunch/dinner plan atomically."""
        menu = await self.get(menu_id)
        if menu is not None and kids_theme(menu):
            for _, title, category in entries:
                validate_kids_item(title, category)
        await self.session.execute(delete(MenuItem).where(MenuItem.menu_id == menu_id))
        self.session.add_all(
            MenuItem(
                menu_id=menu_id,
                meal_slot=meal_slot,
                category=category,
                position=position,
                title=title,
                generation_status=GenerationStatus.PENDING,
            )
            for position, (meal_slot, title, category) in enumerate(entries, start=1)
        )
        await self._commit()
        self.session.expire_all()

    async def set_photos(
        self, menu_id: int, *, cover: str | None = None, spread: str | None = None,
        cover_file_id: str | None = None, spread_file_id: str | None = None,
        recovery: bool = False,
    ) -> None:
        menu = await self.get(menu_id, for_update=True)
        if menu is None:
            raise LookupError(f"Menu {menu_id} not found")
        if kids_theme(menu):
            raise ValueError("Kids menus do not accept personal photos")
        if not recovery and (menu.status not in (MenuStatus.DRAFT, MenuStatus.FAILED) or menu.is_paid):
            raise ValueError("Photos cannot change once an order is queued or paid")
        if not recovery and (cover is None or spread is None):
            first = menu.managed_photo_first
            if (first == "spread" and not menu.spread_photo_path and cover is not None
                    or first == "cover" and not menu.cover_photo_path and spread is not None):
                raise ValueError("First photo must follow the order pinned to the draft")
        fingerprint_before = menu_photo_fingerprint(menu)
        if cover is not None:
            menu.cover_photo_path = cover
        if spread is not None:
            menu.spread_photo_path = spread
        if cover_file_id is not None:
            menu.cover_telegram_file_id = cover_file_id
        if spread_file_id is not None:
            menu.spread_telegram_file_id = spread_file_id
        if menu_photo_fingerprint(menu) != fingerprint_before:
            menu.portrait_ai_consent = None
        await self._commit()

    async def set_status(
            self, menu_id: int, status: MenuStatus, error_message: str | None = None
    ) -> None:
        menu = await self.get(menu_id)
        if menu is None:
            raise LookupError(f"Menu {menu_id} not found")
        # Only an explicitly approved new/retry attempt is recoverable.
        # Once a worker claims it, it is not replayed automatically.
        if status == MenuStatus.QUEUED and menu.status in (MenuStatus.DRAFT, MenuStatus.FAILED):
            menu.dispatch_pending = True
        elif status != MenuStatus.QUEUED:
            menu.dispatch_pending = False
        menu.status = status
        menu.error_message = error_message
        await self._commit()

    async def set_item_processing(self, item: MenuItem, prompt: str) -> None:
        item.image_prompt = prompt
        item.generation_status = GenerationStatus.PROCESSING
        item.generation_error = None
        await self._commit()

    async def set_item_done(self, item: MenuItem, path: str) -> None:
        item.image_path = path
        item.generation_status = GenerationStatus.DONE
        item.generation_error = None
        await self._commit()

    async def set_item_failed(self, item: MenuItem, error: str) -> None:
        item.generation_status = GenerationStatus.FAILED
        item.generation_error = error[:2000]
        await self._commit()

    async def save_recipe_details(self, item: MenuItem, details: dict) -> None:
        """Persist the cooking pack so it survives file cleanup and restarts."""
        item.ingredients = [str(value) for value in details.get("ingredients") or []]
        item.recipe = str(details.get("recipe") or "")
        item.prep_minutes = int(details.get("prep_minutes") or 0)
        item.cook_minutes = int(details.get("cook_minutes") or 0)
        item.servings = int(details.get("servings") or 2)
        item.difficulty = str(details.get("difficulty") or "medium")[:30]
        item.equipment = [str(value) for value in details.get("equipment") or []]
        item.allergens = [str(value) for value in details.get("allergens") or []]
        item.substitutions = [str(value) for value in details.get("substitutions") or []]
        item.shopping_items = [
            value for value in details.get("shopping_items") or [] if isinstance(value, dict)
        ]
        await self._commit()

    async def save_file(self, menu_id: int, kind: FileKind | str, path: str) -> GeneratedFile:
        """Безопасное сохранение файла с автоконвертацией типов."""
        if isinstance(kind, str):
            try:
                file_kind_enum = FileKind(kind.lower())
            except ValueError as exc:
                raise ValueError(f"Unsupported file kind: {kind}") from exc
        else:
            file_kind_enum = kind

        result = await self.session.execute(
            select(GeneratedFile).where(
                GeneratedFile.menu_id == menu_id, GeneratedFile.kind == file_kind_enum
            )
        )
        generated = result.scalar_one_or_none()
        if generated is None:
            generated = GeneratedFile(menu_id=menu_id, kind=file_kind_enum, path=path)
            self.session.add(generated)
        else:
            generated.path = path
        await self._commit()
        await self.session.refresh(generated)
        return generated

    async def recent_for_customer(self, customer_id: int, limit: int = 5) -> list[Menu]:
        result = await self.session.execute(
            select(Menu)
            .where(Menu.customer_id == customer_id)
            .order_by(Menu.created_at.desc())
            .limit(limit)
        )
        return list(result.scalars())

    async def resumable(self) -> list[Menu]:
        result = await self.session.execute(
            select(Menu).where(Menu.status.in_([MenuStatus.QUEUED, MenuStatus.IMAGES_READY]))
        )
        return list(result.scalars())

    async def set_waiting_for_payment(
        self,
        menu_id: int,
        amount: Decimal,
        stars_amount: int | None = None,
        *,
        payment_id: str | None = None,
        payment_system: str | None = None,
    ) -> None:
        menu = await self.get(menu_id)
        if menu is None:
            raise LookupError(f"Menu {menu_id} not found")
        menu.status = MenuStatus.WAITING_FOR_PAYMENT
        menu.price_amount = amount
        menu.stars_amount = stars_amount
        if payment_id is not None:
            menu.payment_id = payment_id
        if payment_system is not None:
            menu.payment_system = payment_system
        await self._commit()

    async def mark_as_paid(self, menu_id: int, payment_id: str, payment_system: str) -> bool:
        """Claim payment exactly once; reject conflicting receipts under a row lock."""
        menu = (await self.session.execute(
            select(Menu).where(Menu.id == menu_id).with_for_update()
        )).scalar_one_or_none()
        if menu is None:
            raise LookupError(f"Menu {menu_id} not found")
        if menu.is_paid:
            if menu.payment_id != payment_id or menu.payment_system != payment_system:
                await self.session.rollback()
                raise ValueError(f"Menu {menu_id} already paid with another receipt")
            await self.session.rollback()
            return False
        if menu.status != MenuStatus.WAITING_FOR_PAYMENT:
            await self.session.rollback()
            raise ValueError(f"Menu {menu_id} has no payable invoice")
        menu.is_paid = True
        menu.payment_id = payment_id
        menu.payment_system = payment_system
        menu.paid_at = menu.paid_at or datetime.now(UTC)
        menu.status = MenuStatus.PAID
        await self._commit()
        return True

    async def grant_vip_menu_access(self, menu_id: int, *, public_launch: bool = False) -> bool:
        """Grant an already-verified VIP order without a fake provider invoice.

        Call only after the caller has independently checked VIP eligibility.
        Ordinary payment receipts still require a verified checkout.
        """
        menu = (await self.session.execute(
            select(Menu).where(Menu.id == menu_id).with_for_update()
        )).scalar_one_or_none()
        if menu is None:
            raise LookupError(f"Menu {menu_id} not found")
        if menu.is_paid:
            if menu.payment_system not in {"vip_bypass", "free"}:
                return False
            return True
        if menu.status not in {MenuStatus.QUEUED, MenuStatus.IMAGES_READY}:
            raise ValueError(f"Menu {menu_id} cannot receive VIP bypass in {menu.status}")
        menu.is_paid = True
        menu.payment_id = f"{'FREE_PASS' if public_launch else 'VIP_PASS'}_{menu_id}"
        menu.payment_system = "free" if public_launch else "vip_bypass"
        if public_launch:
            menu.price_amount = Decimal("0")
            menu.stars_amount = 0
        menu.paid_at = menu.paid_at or datetime.now(UTC)
        menu.status = MenuStatus.PAID
        await self._commit()
        return True

    async def mark_sent_to_printshop(self, menu_id: int) -> None:
        menu = await self.get(menu_id)
        if menu is None:
            raise LookupError(f"Menu {menu_id} not found")
        menu.status = MenuStatus.SENT_TO_PRINTSHOP
        await self._commit()



class ImageCacheRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, cache_key: str) -> ImageCache | None:
        result = await self.session.execute(
            select(ImageCache).where(ImageCache.cache_key == cache_key)
        )
        return result.scalar_one_or_none()

    async def put(self, *, cache_key: str, model: str, prompt: str, path: str) -> ImageCache:
        existing = await self.get(cache_key)
        if existing is not None:
            existing.path = path
            await self.session.commit()
            return existing
        record = ImageCache(cache_key=cache_key, model=model, prompt=prompt, path=path)
        self.session.add(record)
        await self.session.commit()
        await self.session.refresh(record)
        return record


class WallpaperOrderRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create(self, *, telegram_user_id: int, amount: Decimal,
                     mobile_path: str, desktop_path: str,
                     stars_amount: int | None = None,
                     source_channel: str = "telegram",
                     goals: list[str] | None = None,
                     scene_prompts: list[str] | None = None,
                     scene_assignments: list[int] | None = None,
                     source_photo_paths: list[str] | None = None,
                     visual_style: str = "dark",
                     raw_mobile_path: str | None = None,
                     raw_desktop_path: str | None = None) -> WallpaperOrder:
        order = WallpaperOrder(
            telegram_user_id=telegram_user_id, amount=amount,
            mobile_path=mobile_path, desktop_path=desktop_path,
            stars_amount=stars_amount,
            source_channel=source_channel,
            goals=goals,
            scene_prompts=scene_prompts,
            scene_assignments=scene_assignments,
            source_photo_paths=source_photo_paths,
            visual_style=visual_style,
            original_mobile_path=mobile_path,
            original_desktop_path=desktop_path,
            raw_mobile_path=raw_mobile_path,
            raw_desktop_path=raw_desktop_path,
        )
        self.session.add(order)
        await self.session.commit()
        await self.session.refresh(order)
        return order

    async def get_for_user(self, order_id: int, telegram_user_id: int) -> WallpaperOrder | None:
        result = await self.session.execute(
            select(WallpaperOrder).where(
                WallpaperOrder.id == order_id,
                WallpaperOrder.telegram_user_id == telegram_user_id,
            )
        )
        return result.scalar_one_or_none()

    async def mark_paid(self, order: WallpaperOrder, payment_id: str,
                        payment_system: str = "portmone") -> bool:
        """Claim the wallpaper payment once, even across concurrent workers."""
        order_id = order.id
        locked = (await self.session.execute(
            select(WallpaperOrder).where(WallpaperOrder.id == order_id).with_for_update().execution_options(populate_existing=True)
        )).scalar_one_or_none()
        if locked is None:
            await self.session.rollback()
            raise LookupError(f"Wallpaper order {order_id} not found")
        if locked.paid:
            if locked.payment_id != payment_id or locked.payment_system != payment_system:
                await self.session.rollback()
                raise ValueError(f"Wallpaper order {order_id} already paid with another receipt")
            await self.session.rollback()
            return False
        locked.paid = True
        locked.payment_id = payment_id
        locked.payment_system = payment_system
        locked.paid_at = locked.paid_at or datetime.now(UTC)
        await self.session.commit()
        return True


class WallpaperStudioRepository:
    """Version and export persistence for the non-destructive scene studio."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def versions(
        self, order_id: int, scene_index: int | None = None
    ) -> list[WallpaperSceneVersion]:
        query = select(WallpaperSceneVersion).where(WallpaperSceneVersion.order_id == order_id)
        if scene_index is not None:
            query = query.where(WallpaperSceneVersion.scene_index == scene_index)
        result = await self.session.execute(
            query.order_by(WallpaperSceneVersion.scene_index, WallpaperSceneVersion.version_number)
        )
        return list(result.scalars().all())

    async def add_version(
        self, *, order_id: int, scene_index: int, scene_asset_path: str,
        edit_mode: str, instruction: str, ai_cost_usd: Decimal,
    ) -> WallpaperSceneVersion:
        latest = await self.session.scalar(
            select(func.max(WallpaperSceneVersion.version_number)).where(
                WallpaperSceneVersion.order_id == order_id,
                WallpaperSceneVersion.scene_index == scene_index,
            )
        )
        version = WallpaperSceneVersion(
            order_id=order_id,
            scene_index=scene_index,
            version_number=int(latest or 0) + 1,
            scene_asset_path=scene_asset_path,
            edit_mode=edit_mode,
            instruction=instruction,
            ai_cost_usd=ai_cost_usd,
        )
        self.session.add(version)
        await self.session.commit()
        await self.session.refresh(version)
        return version

    async def get_version(self, version_id: int, order_id: int) -> WallpaperSceneVersion | None:
        return await self.session.scalar(
            select(WallpaperSceneVersion).where(
                WallpaperSceneVersion.id == version_id,
                WallpaperSceneVersion.order_id == order_id,
            )
        )

    async def select_version(self, order: WallpaperOrder, version: WallpaperSceneVersion) -> None:
        selected = await self.versions(order.id, version.scene_index)
        for item in selected:
            item.is_selected = item.id == version.id
        await self.session.commit()

    async def save_export(
        self, *, order_id: int, kind: str, path: str, mime_type: str,
        source_revision: str, width: int | None = None, height: int | None = None,
        duration_seconds: Decimal | None = None,
    ) -> WallpaperExport:
        record = await self.session.scalar(
            select(WallpaperExport).where(
                WallpaperExport.order_id == order_id, WallpaperExport.kind == kind
            )
        )
        if record is None:
            record = WallpaperExport(
                order_id=order_id, kind=kind, path=path,
                mime_type=mime_type, source_revision=source_revision,
            )
            self.session.add(record)
        record.path = path
        record.mime_type = mime_type
        record.source_revision = source_revision
        record.width = width
        record.height = height
        record.duration_seconds = duration_seconds
        await self.session.commit()
        await self.session.refresh(record)
        return record

    async def exports(self, order_id: int) -> list[WallpaperExport]:
        result = await self.session.execute(
            select(WallpaperExport).where(WallpaperExport.order_id == order_id).order_by(
                WallpaperExport.kind
            )
        )
        return list(result.scalars().all())


class PortmoneSandboxPaymentRepository:
    """Persist isolated test payments without changing product payment status."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create(
        self,
        *,
        telegram_user_id: int,
        product: str,
        reference_id: str,
        amount: Decimal,
    ) -> PortmoneSandboxPayment:
        if product not in {"menu", "wallpaper"}:
            raise ValueError("Unsupported sandbox product")
        payment = PortmoneSandboxPayment(
            telegram_user_id=telegram_user_id,
            product=product,
            reference_id=reference_id,
            amount=amount,
        )
        self.session.add(payment)
        await self.session.commit()
        await self.session.refresh(payment)
        return payment

    async def get_for_user(
        self, payment_id: int, telegram_user_id: int
    ) -> PortmoneSandboxPayment | None:
        result = await self.session.execute(
            select(PortmoneSandboxPayment).where(
                PortmoneSandboxPayment.id == payment_id,
                PortmoneSandboxPayment.telegram_user_id == telegram_user_id,
            )
        )
        return result.scalar_one_or_none()

    async def mark_paid(self, payment: PortmoneSandboxPayment, provider_payment_id: str) -> None:
        payment.status = "paid"
        payment.payment_id = provider_payment_id
        payment.error_message = None
        await self.session.commit()

    async def mark_failed(self, payment: PortmoneSandboxPayment, reason: str) -> None:
        payment.status = "failed"
        payment.error_message = reason[:1000]
        await self.session.commit()


class WayForPayPaymentRepository:
    """Store checkout attempts separately from product entitlement records."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create(
        self,
        *,
        telegram_user_id: int,
        product: str,
        reference_id: str,
        order_reference: str,
        checkout_token: str,
        amount: Decimal,
        description: str,
        test_mode: bool,
        grants_entitlement: bool,
    ) -> WayForPayPayment:
        if product not in {"menu", "wallpaper", "video_story", "gift_purchase"}:
            raise ValueError("Unsupported WayForPay product")
        payment = WayForPayPayment(
            telegram_user_id=telegram_user_id,
            product=product,
            reference_id=str(reference_id),
            order_reference=order_reference,
            checkout_token=checkout_token,
            amount=amount,
            currency="UAH",
            description=description[:250],
            test_mode=test_mode,
            grants_entitlement=grants_entitlement,
        )
        self.session.add(payment)
        await self.session.commit()
        await self.session.refresh(payment)
        return payment

    async def by_checkout_token(self, token: str) -> WayForPayPayment | None:
        result = await self.session.execute(
            select(WayForPayPayment).where(WayForPayPayment.checkout_token == token)
        )
        return result.scalar_one_or_none()

    async def get_for_user(
        self, payment_id: int, telegram_user_id: int, *, lock: bool = False
    ) -> WayForPayPayment | None:
        query = select(WayForPayPayment).where(
            WayForPayPayment.id == payment_id,
            WayForPayPayment.telegram_user_id == telegram_user_id,
        )
        if lock:
            query = query.with_for_update().execution_options(populate_existing=True)
        return (await self.session.execute(query)).scalar_one_or_none()

    async def by_order_reference(
        self, order_reference: str, *, lock: bool = False
    ) -> WayForPayPayment | None:
        query = select(WayForPayPayment).where(
            WayForPayPayment.order_reference == order_reference
        )
        if lock:
            query = query.with_for_update()
        return (await self.session.execute(query)).scalar_one_or_none()

    async def latest_for_product(
        self, product: str, reference_id: str, telegram_user_id: int, *,
        test_mode: bool | None = None, grants_entitlement: bool | None = None,
    ) -> WayForPayPayment | None:
        query = select(WayForPayPayment).where(
            WayForPayPayment.product == product,
            WayForPayPayment.reference_id == str(reference_id),
            WayForPayPayment.telegram_user_id == telegram_user_id,
        )
        if test_mode is not None:
            query = query.where(WayForPayPayment.test_mode.is_(test_mode))
        if grants_entitlement is not None:
            query = query.where(WayForPayPayment.grants_entitlement.is_(grants_entitlement))
        result = await self.session.execute(query.order_by(WayForPayPayment.id.desc()).limit(1))
        return result.scalar_one_or_none()
