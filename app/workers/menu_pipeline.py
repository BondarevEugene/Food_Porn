"""
==========================================================
FOOD_PORN

Module: Menu Processing Pipeline
Layer: Worker / Background Task

Responsibilities:
    - Execute background generation of images, recipes, and shopping lists
    - Manage async booklet rendering via BookletRenderer
    - Deliver preview artwork and payment invoices or VIP clean files via Telegram
==========================================================
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import time
from decimal import Decimal
from pathlib import Path

from aiogram.exceptions import TelegramBadRequest
from aiogram.types import FSInputFile, InlineKeyboardButton, InlineKeyboardMarkup
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.bot.keyboards import add_wayforpay_option, get_payment_keyboard
from app.bot.menu_customer_ui import completed_order_keyboard, completed_order_text
from app.bot.portrait_review_ui import appearance_keyboard, gallery_keyboard, look_text
from app.config import Settings
from app.database.models import (
    Customer,
    FileKind,
    GeneratedFile,
    GenerationStatus,
    ItemCategory,
    Menu,
    MenuStatus,
)
from app.database.repositories import MenuRepository
from app.render.booklet import BookletRenderer, menu_render_snapshot
from app.render.recipes import render_recipe_sheet
from app.services.critical_operations import ai_failure_reason, report_terminal_ai
from app.services.evening_plan import build_evening_plan, save_evening_plan
from app.services.free_access import has_free_generation_access
from app.services.gift_purchases import db_price
from app.services.image_generation import (
    ImageGenerationService,
    PortraitInputRejected,
    QuotaExhaustedError,
    RetryableImageGenerationError,
)
from app.services.kids_menu import (
    kids_photo_fields_empty,
    kids_recipe_allowed,
    kids_theme,
    theme_art,
    validate_kids_items,
)
from app.services.menu_editorial import TREATMENTS, editorial_plan
from app.services.menu_living_scene import plan_living_scene
from app.services.menu_photo_recovery import restore_missing_menu_photos
from app.services.menu_portrait_guard import (
    ROLES,
    MenuPortraitInputRejected,
    MenuPortraitUnavailable,
    apply_menu_scene_images,
    menu_scene_enabled,
    portrait_waiting_text,
    rejected_portrait_copy,
    rejected_portrait_role,
    require_menu_scene,
    require_menu_scene_consent,
    validate_scene_file,
)
from app.services.menu_premium import portrait_prompt
from app.services.menu_premium import progress_text as menu_progress_text
from app.services.menu_processing_lease import MenuProcessingLease
from app.services.menu_quality import (
    validate_customer_photos,
    validate_menu_artwork,
    validate_menu_files,
)
from app.services.menu_recipe_cache import split_recipe_work
from app.services.menu_reprint import editorial_scene_path
from app.services.payment import PaymentService
from app.services.portmone_sandbox import send_portmone_sandbox_offer
from app.services.portrait_appearance import automatic_appearance, build_appearance_prompt
from app.services.portrait_review_store import PortraitReviewStore
from app.services.prompt_builder import PromptBuilder
from app.services.recipe_generator import MenuRecipesUnavailable, RecipeGeneratorService
from app.services.settings_service import get_setting
from app.services.shopping import aggregate_shopping_list, aggregate_shopping_sections
from app.services.stars import OrderRef, create_invoice
from app.services.wayforpay import WayForPayService

logger = logging.getLogger(__name__)



class MenuPipeline:
    def __init__(self, bot, settings: Settings, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self.bot = bot
        self.settings = settings
        self.session_factory = session_factory
        self.queue: asyncio.Queue[tuple[int, bool]] = asyncio.Queue()
        self._tasks: list[asyncio.Task] = []
        self._recovery_task: asyncio.Task | None = None
        self._queued_menu_ids: set[int] = set()
        self._active_menu_ids: set[int] = set()
        self._progress_messages: dict[int, int] = {}

        self.image_service = ImageGenerationService(settings)
        self.prompt_builder = PromptBuilder()
        self.recipe_service = RecipeGeneratorService(settings)

    def diagnostics(self) -> dict[str, int]:
        """External diagnostics get counts only, never queued order IDs."""
        return {
            "waiting": self.queue.qsize(),
            "active": len(self._active_menu_ids),
            "workers_running": sum(not task.done() for task in self._tasks),
            "workers_configured": self.settings.image_concurrency,
        }

    async def start(self) -> None:
        """Запускает фоновые воркеры обработки меню."""
        logger.info("Menu pipeline worker pool starting...")
        for _ in range(self.settings.image_concurrency):
            task = asyncio.create_task(self._worker())
            self._tasks.append(task)
        self._recovery_task = asyncio.create_task(self._recover_dispatches(), name="menu-dispatch-recovery")

    async def recover_pending_once(self, limit: int = 100) -> int:
        """Restore only confirmed dispatches never claimed by any worker.

        Old or interrupted provider work has dispatch_pending=False and remains
        in the operator's reconciliation path. No billing or status changes here.
        """
        async with self.session_factory() as session:
            result = await session.execute(
                select(Menu.id).where(
                    Menu.status == MenuStatus.QUEUED,
                    Menu.dispatch_pending.is_(True),
                    or_(Menu.processing_lease_until.is_(None), Menu.processing_lease_until < func.now()),
                ).order_by(Menu.id).limit(limit),
            )
            ids = list(result.scalars())
        restored = 0
        for menu_id in ids:
            if self._enqueue(menu_id, recovery_only=True):
                restored += 1
        return restored

    async def _recover_dispatches(self) -> None:
        while True:
            try:
                async with asyncio.timeout(5):
                    restored = await self.recover_pending_once()
                if restored:
                    logger.info("Recovered %s approved pending menu dispatches", restored)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("Menu dispatch recovery deferred (%s)", type(exc).__name__)
            await asyncio.sleep(30)

    async def stop(self) -> None:
        """Корректно останавливает фоновые воркеры."""
        if self._recovery_task is not None:
            self._recovery_task.cancel()
            await asyncio.gather(self._recovery_task, return_exceptions=True)
            self._recovery_task = None
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        await self.image_service.close()
        logger.info("Menu pipeline worker pool stopped.")

    async def submit(self, menu_id: int, telegram_user_id: int, *, pending_only: bool = False) -> bool:
        """Ставит сет в очередь на обработку."""
        self._enqueue(menu_id, recovery_only=pending_only)
        return True

    def _enqueue(self, menu_id: int, *, recovery_only: bool = False) -> bool:
        if menu_id in self._queued_menu_ids or menu_id in self._active_menu_ids:
            return False
        self._queued_menu_ids.add(menu_id)
        self.queue.put_nowait((menu_id, recovery_only))
        return True

    async def retry(self, menu_id: int, telegram_user_id: int, *, pending_only: bool = False) -> bool:
        return await self.submit(menu_id, telegram_user_id, pending_only=pending_only)

    async def _worker(self) -> None:
        while True:
            try:
                menu_id, recovery_only = await self.queue.get()
                self._queued_menu_ids.discard(menu_id)
                try:
                    await self._process(menu_id, recovery_only=recovery_only)
                finally:
                    self.queue.task_done()
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.error(f"Critical worker failure: {exc}", exc_info=True)

    async def _process(self, menu_id: int, *, recovery_only: bool = False) -> None:
        """Deduplicate simultaneous attempts within this worker process."""
        if menu_id in self._active_menu_ids:
            logger.info("Menu %s already processing in this process; skipping duplicate", menu_id)
            return
        self._active_menu_ids.add(menu_id)
        try:
            lease = MenuProcessingLease(self.session_factory, menu_id)
            if recovery_only:
                lease.require_pending = True
            async with lease as acquired:
                if not acquired:
                    logger.info("Menu %s already leased or finalized; skipping", menu_id)
                    return
                await self._process_unlocked(menu_id, lease=lease)
        finally:
            self._active_menu_ids.discard(menu_id)
            self._progress_messages.pop(menu_id, None)

    async def _notify_menu_progress(
        self, chat_id: int, menu_id: int, text: str, *, reply_markup=None,
    ) -> None:
        """Best-effort progress notice that never blocks paid generation."""
        try:
            message_id = self._progress_messages.get(menu_id)
            options = {"reply_markup": reply_markup} if reply_markup is not None else {}
            if message_id is not None:
                try:
                    await asyncio.wait_for(
                        self.bot.edit_message_text(
                            chat_id=chat_id, message_id=message_id, text=text, **options,
                        ),
                        timeout=8,
                    )
                    return
                except TelegramBadRequest as exc:
                    reason = str(exc).lower()
                    if "message is not modified" in reason:
                        return
                    if "message to edit not found" not in reason and "message can't be edited" not in reason:
                        raise
            message = await asyncio.wait_for(
                self.bot.send_message(chat_id=chat_id, text=text, **options),
                timeout=8,
            )
            self._progress_messages[menu_id] = message.message_id
        except Exception:
            logger.info(
                "Menu progress notice unavailable: menu=%s", menu_id,
                exc_info=True,
            )

    async def _prepare_menu_inputs(self, menu: Menu, repo: MenuRepository) -> str | None:
        """Validate the selected product inputs before any billable image work."""
        if self.settings.use_mock_images:
            raise RuntimeError("USE_MOCK_IMAGES=true: настоящие фотографии отключены. Установите false в .env")
        if theme := kids_theme(menu):
            if not kids_photo_fields_empty(menu):
                raise ValueError("Kids menus do not accept personal photos")
            theme_art(theme)
            validate_kids_items(getattr(menu, "items", ()))
            return theme
        require_menu_scene(self.settings, menu)
        require_menu_scene_consent(menu)
        if role := rejected_portrait_role(menu):
            raise MenuPortraitInputRejected(menu, role)
        await restore_missing_menu_photos(menu, self.bot, self.settings, repo)
        validate_customer_photos(menu)
        return None

    async def _process_unlocked(self, menu_id: int, *, lease: MenuProcessingLease) -> None:
        logger.info(f"Pipeline execution started for Menu ID:{menu_id}")
        async with self.session_factory() as session:
            repo = MenuRepository(session, processing_token=lease.token, processing_menu_id=menu_id)
            menu = await repo.get(menu_id, full=True)

            if not menu:
                logger.error(f"Menu ID:{menu_id} not found in database.")
                return

            language = menu.customer.language
            image_ai_failure = None
            try:
                theme = await self._prepare_menu_inputs(menu, repo)
                description = f"{'Kids Menu' if theme else 'Food Porn digital menu'} #{menu.id}"
                customer_telegram_id = menu.customer.telegram_user_id
                is_telegram = menu.source_channel == "telegram"
                language = getattr(menu.customer, "language", "uk") or "uk"
                if is_telegram and customer_telegram_id:
                    await self._notify_menu_progress(
                        customer_telegram_id, menu_id, menu_progress_text(language, "concept"),
                    )
                username = None
                if is_telegram and customer_telegram_id not in (
                    *self.settings.admin_telegram_ids, *self.settings.free_generation_telegram_ids,
                ):
                    try:
                        chat = await self.bot.get_chat(customer_telegram_id)
                        username = getattr(chat, "username", None)
                    except Exception:
                        logger.warning("Could not look up username for menu customer %s", customer_telegram_id)
                is_vip = await has_free_generation_access(
                    customer_telegram_id, username, self.settings, self.session_factory)
                placeholder = self.settings.demo_dir / "placeholder.jpg"
                mock_hash = hashlib.sha256(placeholder.read_bytes()).digest() if placeholder.is_file() else None
                # One reproducible art direction for dishes and print layout.
                # Legacy full-day orders retain their existing rendering contract.
                scene = None
                editorial = None
                treatment = menu.visual_style if menu.visual_style in TREATMENTS else None
                if treatment:
                    dishes = sorted(menu.items, key=lambda item: (item.position, item.id))
                    editorial = editorial_plan(
                        menu.id, treatment, [item.title for item in dishes if item.category != ItemCategory.DRINK],
                    )
                if not theme and menu.meal_period in ("breakfast", "lunch", "dinner"):
                    scene = plan_living_scene(
                        meal=menu.meal_period,
                        mood=menu.menu_mood if menu.menu_mood in ("family", "romantic", "sensual", "festive", "playful") else "romantic",
                        order_seed=getattr(menu, "design_seed", None) or menu.id,
                        treatment=treatment,
                    )
                portrait_mode = None
                initial_appearance, initial_notes, saved_portraits = {}, {}, {}
                if not theme and is_telegram and menu_scene_enabled(self.settings, menu) and getattr(self.settings, "menu_personal_look_enabled", False):
                    async with self.session_factory() as review_session:
                        store = PortraitReviewStore(review_session, username=username or "")
                        portrait_mode = await store.mode(menu_id, menu.customer_id)
                        if portrait_mode == "manual":
                            setup, initial_appearance, initial_notes, saved_portraits = await store.initial_setup(menu_id, menu.customer_id)
                        else:
                            setup = None
                        await review_session.commit()
                    if setup == "editing":
                        await self._notify_menu_progress(
                            customer_telegram_id, menu_id, menu_progress_text(language, "personal_look"),
                        )
                        await self.bot.send_message(
                            customer_telegram_id,
                            look_text(language, "Продолжите настройку образа", "Продовжте налаштування образу", "Continue customizing your look"),
                            reply_markup=appearance_keyboard(menu_id, "cover", initial_appearance.get("cover", {}), language, initial=True),
                        )
                        return
                    if portrait_mode is None:
                        await self._notify_menu_progress(
                            customer_telegram_id, menu_id, menu_progress_text(language, "personal_look"),
                        )
                        await self.bot.send_message(
                            customer_telegram_id,
                            look_text(language, "Как оформим ваш образ?", "Як оформимо ваш образ?", "How shall we style your look?"),
                            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                                [InlineKeyboardButton(text=look_text(language, "🪄 Автоматически", "🪄 Автоматично", "🪄 Automatic"), callback_data=f"pl:{menu_id}:cover:mode:auto")],
                                [InlineKeyboardButton(text=look_text(language, "🎨 Вручную", "🎨 Вручну", "🎨 Manual"), callback_data=f"pl:{menu_id}:cover:mode:manual")],
                            ]),
                        )
                        return
                portrait_paths = {}
                if not theme and menu_scene_enabled(self.settings, menu):
                    for role in ROLES:
                        await lease.assert_owned()
                        if portrait_mode == "manual" and role in saved_portraits:
                            saved = Path(saved_portraits[role])
                            if not saved.is_file():
                                raise MenuPortraitUnavailable("Saved portrait unavailable")
                            portrait_paths[role] = saved
                            continue
                        source = Path(getattr(menu, f"{role}_photo_path"))
                        prompt = editorial.prompt(
                            role=role, wardrobe=scene.wardrobe if scene else "",
                        ) if editorial else portrait_prompt(
                            menu.meal_period or "dinner", menu.menu_mood or "romantic", cover=role == "cover",
                        )
                        if portrait_mode == "auto":
                            choices = automatic_appearance(menu.meal_period, menu.menu_mood, role)
                            prompt += "\n" + build_appearance_prompt(choices)
                        if portrait_mode == "manual" and setup == "ready":
                            prompt += "\n" + build_appearance_prompt(initial_appearance.get(role, {}), initial_notes.get(role, ""))
                        folder = self.settings.uploads_dir / str(menu.id)
                        destination = (editorial_scene_path(source, prompt, folder, role)
                                       if editorial or portrait_mode in ("auto", "manual") else folder / f"portrait_studio_{role}.jpg")
                        try:
                            output = await self.image_service.edit_portrait(
                                source, prompt, destination,
                                customer_id=customer_telegram_id, order_id=menu.id, role=role,
                            )
                            if editorial:
                                validate_scene_file(Path(output), source, destination=destination)
                        except PortraitInputRejected:
                            raise MenuPortraitInputRejected(menu, role) from None
                        except Exception as exc:
                            if editorial:
                                raise MenuPortraitUnavailable("Portrait Studio could not prepare a scene") from exc
                            raise
                        portrait_paths[role] = Path(output)
                        await lease.assert_owned()
                        if portrait_mode == "manual":
                            async with self.session_factory() as review_session:
                                await PortraitReviewStore(review_session).initialize(menu_id, menu.customer_id, {role: str(output)})
                                await review_session.commit()
                    logger.info("Menu portrait scenes ready: menu=%s roles=%s", menu_id, ",".join(portrait_paths))
                if portrait_paths and portrait_mode == "manual":
                    async with self.session_factory() as review_session:
                        review = await PortraitReviewStore(review_session).initialize(
                            menu_id, menu.customer_id,
                            {role: str(path) for role, path in portrait_paths.items()},
                        )
                        await review_session.commit()
                    if not review.approved:
                        await self.bot.send_photo(
                            customer_telegram_id, FSInputFile(review.selected["cover"]),
                            caption=look_text(language, "Выберите и утвердите оба портрета", "Оберіть і затвердьте обидва портрети", "Select and approve both portraits"),
                            reply_markup=gallery_keyboard(
                                menu_id, "cover", review,
                                review.variants["cover"].index(review.selected["cover"]), language,
                            ),
                        )
                        return
                    portrait_paths = {role: Path(path) for role, path in review.selected.items()}
                    if not all(path.is_file() for path in portrait_paths.values()):
                        raise MenuPortraitUnavailable("Approved portrait unavailable")
                # Шаг 1: Генерация изображений блюд с защитой от дублирования
                dishes_total = sum(1 for item in menu.items if item.title != "—")
                dishes_done = 0
                if is_telegram and customer_telegram_id:
                    await self._notify_menu_progress(
                        customer_telegram_id, menu_id,
                        menu_progress_text(language, "artwork", 0, dishes_total),
                    )
                for item in menu.items:
                    if item.title == "—":
                        continue
                    ready = item.generation_status == GenerationStatus.DONE and item.image_path and Path(item.image_path).is_file()
                    if ready and mock_hash is not None:
                        ready = hashlib.sha256(Path(item.image_path).read_bytes()).digest() != mock_hash
                    if ready:
                        dishes_done += 1
                        continue

                    await lease.assert_owned()
                    prompt = (self.prompt_builder.build_kids(item, theme=theme) if theme
                              else self.prompt_builder.build(item, scene=scene))
                    await repo.set_item_processing(item, prompt)

                    destination = self.settings.uploads_dir / str(menu.id) / f"item_{item.id}{'.png' if theme else '.jpg'}"
                    try:
                        image_started = time.perf_counter()
                        path = await self.image_service.generate(
                            prompt,
                            destination,
                            customer_id=customer_telegram_id,
                            product_type="menu",
                            order_id=menu.id,
                        )
                        await lease.assert_owned()
                        await repo.set_item_done(item, str(path))
                        logger.info(
                            "Menu image rendered menu=%s item=%s elapsed=%.2fs",
                            menu_id, item.id, time.perf_counter() - image_started,
                        )
                        dishes_done += 1
                        if (
                            is_telegram and customer_telegram_id
                            and dishes_done % 4 == 0
                            and dishes_done < dishes_total
                        ):
                            await self._notify_menu_progress(
                                customer_telegram_id, menu_id,
                                menu_progress_text(language, "artwork", dishes_done, dishes_total),
                            )
                    except Exception as img_exc:
                        logger.error(f"Image generation failed for item {item.id}: {img_exc}")
                        reason = ai_failure_reason(img_exc)
                        if isinstance(img_exc, QuotaExhaustedError):
                            reason = "quota"
                        elif reason is None and isinstance(img_exc, RetryableImageGenerationError):
                            reason = "unavailable"
                        if reason and (image_ai_failure is None or reason == "quota"):
                            image_ai_failure = reason
                        await lease.assert_owned()
                        await repo.set_item_failed(item, str(img_exc))

                failed_titles = [item.title for item in menu.items if item.title != "—" and
                                 (item.generation_status != GenerationStatus.DONE or not item.image_path
                                  or not Path(item.image_path).is_file())]
                if not failed_titles:
                    image_ai_failure = None
                if failed_titles:
                    raise RuntimeError(f"Menu images are incomplete: {', '.join(failed_titles[:3])}")
                validate_menu_artwork(menu, placeholder)
                if is_telegram and customer_telegram_id:
                    await self._notify_menu_progress(
                        customer_telegram_id, menu_id,
                        menu_progress_text(language, "recipes"),
                    )

                # Шаг 2: Генерация рецептов через LLM или локальный фоллбэк
                cached_details, missing_titles = split_recipe_work(menu.items)
                if theme:
                    rejected = [title for title, details in cached_details.items() if not kids_recipe_allowed(details)]
                    missing_titles = list(dict.fromkeys([*missing_titles, *rejected]))
                    cached_details = {title: details for title, details in cached_details.items()
                                      if title not in rejected}
                menu_details = dict(cached_details)
                if missing_titles:
                    await lease.assert_owned()
                    # One bounded recovery pass, only for recipes that are still missing.
                    # Never retry the images, renderer, invoices or delivery here.
                    for attempt in range(2):
                        failure = None
                        try:
                            generated_details = await self.recipe_service.generate_menu_details(
                                missing_titles, language, user_id=customer_telegram_id, order_id=menu.id,
                                **({"kids": True} if theme else {}),
                            )
                        except MenuRecipesUnavailable as exc:
                            generated_details, failure = exc.partial, exc
                        await lease.assert_owned()
                        for item in menu.items:
                            if item.title in generated_details:
                                await repo.save_recipe_details(item, generated_details[item.title])
                        menu_details.update(generated_details)
                        if failure is None:
                            break
                        missing_titles = [title for title in missing_titles if title not in generated_details]
                        if attempt == 1 or not generated_details or not missing_titles:
                            raise failure
                        logger.info("Recovering missing recipes: menu=%s remaining=%s", menu_id, len(missing_titles))
                        await lease.assert_owned()

                # Шаг 3: Агрегация списка покупок
                shopping_list = aggregate_shopping_list(menu_details)
                shopping_sections = aggregate_shopping_sections(menu_details)

                # Рецепты и список продуктов выдаются вместе с оплаченным PDF.
                # Resolve every ORM attribute on the event loop before the
                # CPU-bound Pillow/ReportLab renderer enters its worker thread.
                render_input = menu_render_snapshot(menu)
                apply_menu_scene_images(render_input, portrait_paths, editorial)
                if scene is not None:
                    render_input.visual_style = scene.visual_theme
                    render_input.design_preset = scene.art_direction
                if is_telegram and customer_telegram_id:
                    await self._notify_menu_progress(
                        customer_telegram_id, menu_id, menu_progress_text(language, "print"),
                    )
                rendered_artifacts = await asyncio.to_thread(
                    BookletRenderer(self.settings.generated_dir).render, render_input
                )
                preview_image_path = rendered_artifacts.outside_preview
                production_pdf_path = rendered_artifacts.print_pdf
                recipe_path = await asyncio.to_thread(
                    render_recipe_sheet,
                    self.settings.generated_dir / str(menu.id) / f"food_porn_recipe_sheet_{menu.id}.pdf",
                    menu_details,
                    shopping_list,
                    str(language),
                    shopping_sections=shopping_sections,
                    meal_plan=[
                        (item.meal_slot or "other", item.title)
                        for item in menu.items
                        if item.title != "—"
                    ],
                    dish_images={
                        item.title: str(item.image_path)
                        for item in menu.items
                        if item.title != "—" and item.image_path
                    },
                )
                if is_telegram and customer_telegram_id:
                    await self._notify_menu_progress(
                        customer_telegram_id, menu_id, menu_progress_text(language, "check"),
                    )
                validate_menu_files(menu, (production_pdf_path, recipe_path,
                                           rendered_artifacts.inside_preview,
                                           rendered_artifacts.outside_preview), menu_details)
                plan = build_evening_plan(
                    menu.items,
                    menu_details,
                    shopping_list,
                    str(language),
                    shopping_sections=shopping_sections,
                )
                save_evening_plan(self.settings.generated_dir / str(menu.id) / "evening_plan.json", plan)
                await lease.assert_owned()
                for kind, path in rendered_artifacts.as_mapping().items():
                    await repo.save_file(menu.id, kind, str(path))
                await repo.save_file(menu.id, FileKind.RECIPE_SHEET, str(recipe_path))

                logger.info(f"Render artifacts created successfully -> Outside preview: {preview_image_path}")

                # Получение chat_id и идентификации пользователя
                chat_id = menu.customer.telegram_user_id if is_telegram else None

                is_uk = str(language).lower() in ("uk", "ukrainian")

                await lease.assert_owned()
                if is_vip or menu.is_paid:
                    # ВИП-режим: сразу отмечаем как оплаченное и выдаем чистые файлы без эквайринга
                    if not menu.is_paid:
                        granted = await repo.grant_vip_menu_access(menu_id)
                        if not granted:
                            raise RuntimeError("VIP bypass refused for a commercially paid menu")

                    if preview_image_path and Path(preview_image_path).exists() and chat_id:
                        vip_msg = (
                            "👑 <b>Адміністраторський доступ активовано!</b>\n\n"
                            "Оплата для цього акаунта пропущена автоматично. Завантажуємо чистий буклет..."
                            if is_uk else
                            "👑 <b>Администраторский доступ активирован!</b>\n\n"
                            "Оплата для вашего акаунта пропущена автоматически. Загружаем чистый буклет..."
                        )
                        if not is_vip:
                            vip_msg = "Ваш оновлений буклет готовий 💛" if is_uk else "Ваш обновлённый буклет готов 💛"
                        await self.bot.send_message(chat_id=chat_id, text=vip_msg, parse_mode="HTML")

                        # Отправляем чистый PDF без водяных знаков
                        if production_pdf_path and Path(production_pdf_path).exists():
                            caption_prod = "🎉 <b>Ваш офіційний гастрономічний сет (VIP чиста версія):</b>" if is_uk else "🎉 <b>Ваш официальный гастрономический сет (VIP чистая версия):</b>"
                            await self.bot.send_document(
                                chat_id=chat_id,
                                document=FSInputFile(str(production_pdf_path)),
                                caption=caption_prod,
                                parse_mode="HTML",
                                request_timeout=180,
                            )
                        await self.bot.send_document(
                            chat_id=chat_id,
                            document=FSInputFile(str(recipe_path)),
                            request_timeout=180,
                        )

                        if is_vip and self.settings.portmone_test_mode:
                            await send_portmone_sandbox_offer(
                                bot=self.bot,
                                settings=self.settings,
                                session_factory=self.session_factory,
                                telegram_user_id=chat_id,
                                product="menu",
                                reference_id=str(menu.id),
                                language=str(language),
                            )
                        wayforpay = WayForPayService(self.settings)
                        if is_vip and wayforpay.ready:
                            try:
                                attempt, checkout_url = await wayforpay.create_checkout(
                                    session,
                                    telegram_user_id=chat_id,
                                    product="menu",
                                    reference_id=menu.id,
                                    description=description,
                                    grants_entitlement=False,
                                )
                                await self.bot.send_message(
                                    chat_id=chat_id,
                                    text=(
                                        "🧪 Тестова оплата WayForPay для VIP. Файли вже відкриті."
                                        if is_uk
                                        else "🧪 Тестовая оплата WayForPay для VIP. Файлы уже открыты."
                                    ),
                                    reply_markup=add_wayforpay_option(
                                        None,
                                        product="menu",
                                        reference_id=menu.id,
                                        payment_id=attempt.id,
                                        checkout_url=checkout_url,
                                        amount=f"{attempt.amount:.2f}",
                                        language=str(language),
                                        test_mode=attempt.test_mode,
                                    ),
                                )
                            except Exception:
                                logger.exception("Could not create VIP WayForPay menu checkout %s", menu.id)

                    await repo.set_status(menu_id, MenuStatus.COMPLETED)
                    if chat_id:
                        try:
                            await self._notify_menu_progress(
                                chat_id, menu_id, completed_order_text(menu_id, dishes_total, language),
                                reply_markup=completed_order_keyboard(menu_id, language, kids=bool(theme)),
                            )
                        except Exception:
                            logger.warning("Completed order card unavailable: menu=%s", menu_id)
                    logger.info(f"VIP Pipeline successfully finished for Menu ID:{menu_id}")
                    return

                # Стандартный коммерческий режим для остальных пользователей
                configured_price = await get_setting(session, "menu_price_uah", "")
                previous_price = getattr(menu, "price_amount", None) if getattr(menu, "payment_system", None) else None
                price = Decimal(previous_price or configured_price or self.settings.menu_price).quantize(Decimal("0.01"))
                if price <= 0:
                    raise ValueError("Menu price must be positive")
                pay_keyboard = None
                payment = PaymentService(self.settings)
                wayforpay = WayForPayService(self.settings)
                if is_telegram and payment.mono_ready:
                    try:
                        invoice = await payment.create_mono_invoice(
                            menu.id,
                            price,
                            description,
                        )
                        await repo.set_waiting_for_payment(
                            menu.id,
                            price,
                            payment_id=invoice.invoice_id,
                            payment_system="mono",
                        )
                        pay_keyboard = get_payment_keyboard(
                            menu.id,
                            invoice.page_url,
                            language,
                            provider="mono",
                            amount=str(price),
                        )
                    except Exception as exc:
                        logger.error("Monobank checkout unavailable for menu %s: %s", menu.id, exc)
                prior_stars = (
                    getattr(menu, "stars_amount", None)
                    if getattr(menu, "payment_system", None) == "telegram_stars" else None
                )
                stars_price = Decimal(prior_stars) if prior_stars else await db_price(
                    session, "menu_price_stars", Decimal(self.settings.menu_price_stars),
                )
                if (is_telegram and pay_keyboard is None and stars_price is not None
                        and stars_price == stars_price.to_integral_value()):
                    try:
                        stars = int(stars_price)
                        await repo.set_waiting_for_payment(
                            menu.id,
                            price,
                            stars,
                            payment_system="telegram_stars",
                        )
                        invoice_url = await create_invoice(
                            self.bot,
                            OrderRef("menu", menu.id, customer_telegram_id, stars),
                        )
                        pay_keyboard = get_payment_keyboard(menu.id, invoice_url, language)
                    except Exception as exc:
                        logger.error("Stars checkout unavailable for menu %s: %s", menu.id, exc)
                if is_telegram and pay_keyboard is None and payment.portmone_ready:
                    try:
                        invoice_url = await payment.create_portmone_invoice(
                            menu.id,
                            price,
                            description,
                        )
                        await repo.set_waiting_for_payment(
                            menu.id,
                            price,
                            payment_system="portmone",
                        )
                        pay_keyboard = get_payment_keyboard(
                            menu.id,
                            invoice_url,
                            language,
                            provider="portmone",
                            amount=str(price),
                        )
                    except Exception as exc:
                        logger.error("Portmone checkout unavailable for menu %s: %s", menu.id, exc)
                if is_telegram and wayforpay.ready:
                    try:
                        attempt, checkout_url = await wayforpay.create_checkout(
                            session,
                            telegram_user_id=customer_telegram_id,
                            product="menu",
                            reference_id=menu.id,
                            description=description,
                            amount_override=(
                                price if configured_price and not self.settings.wayforpay_test_mode else None
                            ),
                        )
                        if pay_keyboard is None:
                            price = attempt.amount
                            await repo.set_waiting_for_payment(
                                menu.id,
                                attempt.amount,
                                payment_system="wayforpay",
                            )
                        pay_keyboard = add_wayforpay_option(
                            pay_keyboard,
                            product="menu",
                            reference_id=menu.id,
                            payment_id=attempt.id,
                            checkout_url=checkout_url,
                            amount=f"{attempt.amount:.2f}",
                            language=str(language),
                            test_mode=attempt.test_mode,
                        )
                    except Exception as exc:
                        logger.error("WayForPay checkout unavailable for menu %s: %s", menu.id, exc)
                if not is_telegram and (payment.mono_ready or payment.portmone_ready or wayforpay.ready):
                    await repo.set_waiting_for_payment(
                        menu.id,
                        wayforpay.price_for("menu") if wayforpay.ready else price,
                        payment_system=(
                            "mono" if payment.mono_ready
                            else "portmone" if payment.portmone_ready
                            else "wayforpay"
                        ),
                    )
                elif pay_keyboard is None:
                    await repo.set_status(menu.id, MenuStatus.IMAGES_READY)

                if preview_image_path and Path(preview_image_path).exists() and chat_id:
                    caption = (
                        f"✨ <b>Ваш превью-гастрономічний сет #{menu.id} готовий!</b>\n\n"
                        f"🔒 <i>На превью нанесені захисні водяні знаки.</i>\n"
                        f"💳 <b>Повний комплект:</b> {price} UAH\n\n"
                        f"Після підтвердження оплати ви отримаєте чистий буклет та рецепти."
                        if is_uk else
                        f"✨ <b>Ваш превью-гастрономический сет #{menu.id} готов!</b>\n\n"
                        f"🔒 <i>На превью нанесены защитные водяные знаки.</i>\n"
                        f"💳 <b>Полный комплект:</b> {price} UAH\n\n"
                        f"После подтверждения оплаты вы получите чистый буклет и рецепты."
                    )
                    if pay_keyboard is None:
                        caption += (
                            "\n\nОплата тимчасово недоступна. Ми вже зберегли ваше замовлення."
                            if is_uk
                            else "\n\nОплата временно недоступна. Мы уже сохранили ваш заказ."
                        )

                    await self.bot.send_photo(
                        chat_id=chat_id,
                        photo=FSInputFile(str(preview_image_path)),
                        caption=caption,
                        parse_mode="HTML",
                        reply_markup=pay_keyboard
                    )

                if chat_id:
                    await self._notify_menu_progress(
                        chat_id, menu_id,
                        menu_progress_text(language, "ready" if pay_keyboard else "checkout_unavailable"),
                    )
                logger.info(f"Pipeline successfully finished for Menu ID:{menu_id}")

            except Exception as proc_exc:
                # A failed transaction expires its ORM instances. Never read
                # menu.files/menu.customer/menu.is_paid after a rollback:
                # implicit async ORM I/O raises MissingGreenlet and hides the
                # original error (this happened to menu #98).
                if isinstance(proc_exc, MenuPortraitInputRejected):
                    logger.warning("Menu portrait input rejected: menu=%s role=%s", menu_id, proc_exc.role)
                else:
                    logger.exception("Pipeline processing failed for Menu ID:%s", menu_id)
                try:
                    await lease.assert_owned()
                except RuntimeError:
                    logger.warning(
                        "Menu %s lease lost; refusing stale failure status update", menu_id
                    )
                    return

                try:
                    async with self.session_factory() as recovery_session:
                        record = (await recovery_session.execute(
                            select(
                                Menu.is_paid, Menu.source_channel,
                                Customer.telegram_user_id,
                            )
                            .join(Customer, Menu.customer_id == Customer.id)
                            .where(Menu.id == menu_id)
                        )).one_or_none()
                        paths = (await recovery_session.scalars(
                            select(GeneratedFile.path).where(
                                GeneratedFile.menu_id == menu_id
                            )
                        )).all()
                        if record is None:
                            logger.error("Menu %s vanished during recovery", menu_id)
                            return
                        is_paid, source_channel, telegram_user_id = record
                        has_ready_files = any(
                            path and Path(path).is_file() for path in paths
                        )
                        failure_status = (
                            MenuStatus.PARTIAL_SUCCESS
                            if is_paid and has_ready_files else MenuStatus.FAILED
                        )
                        recovery_repo = MenuRepository(
                            recovery_session,
                            processing_token=lease.token,
                            processing_menu_id=menu_id,
                        )
                        await recovery_repo.set_status(
                            menu_id, failure_status, error_message=str(proc_exc)[:2000]
                        )
                except Exception:
                    logger.exception(
                        "Menu %s error recovery failed; original cause retained above",
                        menu_id,
                    )
                    return

                provider_failure = ai_failure_reason(proc_exc) or image_ai_failure
                if provider_failure is None and isinstance(proc_exc, MenuRecipesUnavailable):
                    provider_failure = "empty"
                await report_terminal_ai("menu", provider_failure)

                if source_channel == "telegram":
                    await self._notify_menu_progress(
                        telegram_user_id, menu_id, menu_progress_text(language, "failed"),
                    )
                    try:
                        if isinstance(proc_exc, MenuPortraitInputRejected) and failure_status != MenuStatus.PARTIAL_SUCCESS:
                            note, label = rejected_portrait_copy(language, proc_exc.role)
                            await self.bot.send_message(
                                telegram_user_id, note,
                                reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(
                                    text=label, callback_data=f"menu:req_{proc_exc.role}:{menu_id}:",
                                )]]),
                            )
                            return
                        if isinstance(proc_exc, MenuRecipesUnavailable) and failure_status == MenuStatus.FAILED:
                            lang = str(getattr(language, "value", language))
                            note, label = {
                                "ru": ("Фото готовы. Не хватило части рецептов. Продолжи этот заказ без новой оплаты.",
                                       "🔁 Продолжить заказ"),
                                "uk": ("Фото готові. Бракує частини рецептів. Продовж це замовлення без нової оплати.",
                                       "🔁 Продовжити замовлення"),
                                "en": ("Your photos are ready. Some recipes are missing. Resume this order without paying again.",
                                       "🔁 Resume order"),
                            }.get(lang, ("Your photos are ready. Resume this order to finish the recipes.", "🔁 Resume order"))
                            await self.bot.send_message(
                                telegram_user_id, note,
                                reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(
                                    text=label, callback_data=f"menu:generate:{menu_id}:",
                                )]]),
                            )
                            return
                        await self.bot.send_message(
                            telegram_user_id,
                            (
                                "Комплект подготовлен, но доставка не завершилась. "
                                "Ваш оплаченный заказ сохранён; повторная оплата не требуется."
                                if failure_status == MenuStatus.PARTIAL_SUCCESS
                                else portrait_waiting_text(language)
                                if isinstance(proc_exc, MenuPortraitUnavailable)
                                else "Не удалось подготовить полный комплект. "
                                     "Если оплата уже прошла, не оплачивайте повторно; "
                                     "обратитесь в поддержку."
                            ),
                        )
                    except Exception:
                        logger.exception(
                            "Could not notify customer about failed menu %s", menu_id
                        )
