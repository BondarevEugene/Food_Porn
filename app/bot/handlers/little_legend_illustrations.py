"""Explicit, owner-scoped illustration launch after parental manuscript approval."""
from __future__ import annotations

import asyncio
import hashlib
import os
from datetime import UTC, datetime

from aiogram import F, Router
from aiogram.filters import Command, CommandObject
from aiogram.types import (
    BufferedInputFile,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)
from sqlalchemy import select, update
from sqlalchemy.exc import SQLAlchemyError

from app.bot.handlers.little_legend_context_help import (
    help_button,
    selected_language,
    stage_message,
)
from app.crm.little_legend_diagnostics import load_book_diagnostics
from app.database.session import async_session_maker
from app.little_legend.art_storage_config import configured_generated_art_store
from app.little_legend.consent import consent_status
from app.little_legend.generated_art_store import illustration_key
from app.little_legend.gift_package import approved_cover_preview_job, package_checkout_allowed
from app.little_legend.illustration_queue_store import (
    enqueue_illustration_jobs,
    list_owner_illustration_jobs,
)
from app.little_legend.image_ai_consent import (
    accept_image_ai_consent,
    configured_image_ai_disclosure,
    consent_allows_image_ai,
)
from app.little_legend.likeness_review import likeness_enabled
from app.little_legend.pilot_cover import PILOT_COVER_SCENE_ID, typeset_cover
from app.little_legend.pilot_navigation import linear_pilot, refresh_pilot_card
from app.little_legend.pilot_pdf import (
    approved_pilot_pdf_assets,
    assemble_pilot_pdf,
    pilot_pdf_labels,
)
from app.little_legend.pilot_pdf_client import request_pilot_pdf
from app.little_legend.pilot_pdf_delivery import dispatch_pilot_pdf, get_pilot_delivery
from app.little_legend.pilot_pdf_events import record_pdf_outcome
from app.little_legend.production_effect_ledger import EffectStatus
from app.little_legend.production_readiness import ProductionStage, assess_production
from app.little_legend.router import StoryDraft, stories
from app.little_legend.writer_queue import JobStatus

router = Router(name="little_legend_illustration_launch")


def approved_scene_ids(draft: StoryDraft) -> list[str]:
    """Return the exact planned scene set only for a fully approved manuscript."""
    if draft.graph is None or not draft.graph.nodes or draft.manuscript is None:
        return []
    manuscript = draft.manuscript
    expected = [node.id for node in sorted(draft.graph.nodes, key=lambda n: n.order)]
    chapters = {chapter.scene_id: chapter for chapter in manuscript.chapters}
    if (
        len(set(expected)) != len(expected)
        or len(chapters) != len(manuscript.chapters)
        or set(chapters) != set(expected)
        or not manuscript.parent_approved
        or manuscript.hero_name != draft.hero
        or any(not chapter.approved for chapter in chapters.values())
    ):
        return []
    return expected


def _pilot_cover_enabled(story_id: int) -> bool:
    return (
        os.getenv("APP_ENV") == "pilot"
        and os.getenv("LL_PILOT_COVER_STORY_ID") == str(story_id)
    )


def _pilot_pdf_enabled(story_id: int) -> bool:
    return _pilot_cover_enabled(story_id) and os.getenv("LL_PILOT_PDF_ENABLED") == "true"


_pdf_in_progress: set[tuple[int, int]] = set()


def _parse_id(callback: CallbackQuery) -> int | None:
    try:
        story_id = int((callback.data or "").split(":", 1)[1])
        return story_id if story_id > 0 else None
    except (ValueError, IndexError):
        return None


async def _load_owned(story_id: int, owner_id: int) -> StoryDraft | None:
    async with async_session_maker() as session:
        raw = (await session.execute(select(stories.c.data).where(
            stories.c.id == story_id,
            stories.c.owner_id == owner_id,
        ))).scalar_one_or_none()
    return StoryDraft.model_validate_json(raw) if raw is not None else None


def _navigation(story_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(
            text="📊 Производство книги",
            callback_data=f"ll_checkpoint:{story_id}",
        ),
    ]])


@router.callback_query(F.data.startswith(("ll_art_ready:", "ll_art_status:")))
async def show_art_readiness(callback: CallbackQuery) -> None:
    story_id = _parse_id(callback)
    if story_id is None or callback.message is None:
        await callback.answer("Неверная книга", show_alert=True)
        return
    if callback.message.chat.type != "private" or callback.message.chat.id != callback.from_user.id:
        await callback.answer("Только в личном чате", show_alert=True)
        return
    refresh = (callback.data or "").startswith("ll_art_status:")
    if refresh and not linear_pilot(story_id):
        await callback.answer("Откройте карточку книги.", show_alert=True)
        return
    draft = await _load_owned(story_id, callback.from_user.id)
    if draft is None:
        await callback.answer("Книга не найдена", show_alert=True)
        return
    scenes = approved_scene_ids(draft)
    disclosure = configured_image_ai_disclosure()
    rows = []
    if not scenes:
        text = "⏳ Сначала утвердите каждую главу и всю рукопись."
        if linear_pilot(story_id):
            rows.append([InlineKeyboardButton(
                text="📖 К главам", callback_data=f"ll_manuscript_review:{story_id}",
            )])
    else:
        jobs = await list_owner_illustration_jobs(
            story_id=story_id, owner_id=callback.from_user.id,
        )
        if likeness_enabled() and any(job.likeness_review for job in jobs):
            from app.bot.handlers.little_legend_likeness import likeness_screen

            await likeness_screen(callback.model_copy(update={"data": f"lh_show:{story_id}"}))
            return
        completed = sum(
            job.status == JobStatus.COMPLETED and job.premium_manifest_fingerprint is None
            for job in jobs
        )
        if jobs and linear_pilot(story_id):
            decision = draft.editorial_decision
            reviewed = all((
                decision.hero_fidelity_reviewed, decision.age_appropriateness_reviewed,
                decision.narrative_continuity_reviewed, decision.parent_final_approval,
            ))
            report = assess_production(
                graph=draft.graph, manuscript=draft.manuscript, jobs=jobs, editorial_approved=reviewed,
            )
            text = f"🎨 Актуальных иллюстраций: {report.completed_scenes} из {report.total_scenes}."
            art_ready = not any(issue.stage == ProductionStage.ILLUSTRATIONS for issue in report.issues)
            if report.ready_for_export:
                rows.append([InlineKeyboardButton(text="📘 Собрать PDF", callback_data=f"ll_prepare:{story_id}")])
            elif art_ready:
                rows.append([InlineKeyboardButton(
                    text="▶ Финальная проверка", callback_data=f"ll_editorial:{story_id}",
                )])
            elif any(job.status == JobStatus.RUNNING for job in jobs):
                text += "\nИллюстрации создаются. Книга сохранена."
            elif any(job.status == JobStatus.RETRY_WAIT for job in jobs):
                text += "\nЧасть картинок ещё обрабатывается. Повторный запуск не нужен."
            elif any(job.status in (JobStatus.FAILED, JobStatus.CANCELLED) for job in jobs):
                text += "\nРабота остановилась. Книга сохранена; нужна проверка оператора."
            elif any(job.status == JobStatus.QUEUED for job in jobs):
                text += "\nКартинки в очереди. От тебя пока ничего не нужно."
            else:
                text += "\nНе все изображения готовы. Нужна проверка на стороне пилота."
            if not art_ready:
                rows.append([InlineKeyboardButton(
                    text="Обновить статус", callback_data=f"ll_art_status:{story_id}",
                )])
            if report.completed_scenes:
                rows.append([InlineKeyboardButton(
                    text="Посмотреть иллюстрации", callback_data=f"ll_art_view:{story_id}",
                )])
        elif jobs:
            text = f"🎨 Готово иллюстраций: {completed} из {len(jobs)}."
            if completed:
                rows.append([InlineKeyboardButton(
                    text="🎨 Посмотреть иллюстрации", callback_data=f"ll_art_view:{story_id}",
                )])
            if _pilot_pdf_enabled(story_id):
                try:
                    approved_pilot_pdf_assets(
                        draft, story_id=story_id, owner_id=callback.from_user.id, jobs=jobs,
                    )
                except (PermissionError, ValueError):
                    pass
                else:
                    rows.insert(0, [InlineKeyboardButton(
                        text="📘 Скачать PDF книги", callback_data=f"ll_pilot_pdf:{story_id}",
                    )])
        elif not disclosure.ready:
            text = "✅ Рукопись утверждена. Генерация иллюстраций пока не настроена."
        elif not consent_allows_image_ai(draft.image_ai_consent, disclosure):
            text = "✅ Рукопись утверждена. Нужно отдельное согласие на AI-изображения."
            rows.append([InlineKeyboardButton(
                text="▶ Согласие на AI-изображения", callback_data=f"ll_art_notice:{story_id}",
            )])
        else:
            if likeness_enabled():
                rows.append([InlineKeyboardButton(
                    text="📷 Сделать по фото", callback_data=f"lh_show:{story_id}",
                )])
            scope = (
                f"Обложка и {len(scenes)} иллюстрации к главам."
                if _pilot_cover_enabled(story_id)
                else f"Иллюстраций для подготовки: {len(scenes)}."
            )
            text = (
                f"🎨 Рукопись утверждена. {scope} "
                "Подтвердите постановку в очередь."
            )
            if linear_pilot(story_id):
                text += " На пилоте работу запускает оператор; возможны расходы на AI."

            rows.append([InlineKeyboardButton(
                text=("Продолжить без фото" if likeness_enabled() else "🎨 Подтвердить генерацию иллюстраций"),
                callback_data=f"ll_art_confirm:{story_id}",
            )])
    if not scenes and not linear_pilot(story_id):
        lang = await selected_language(callback.from_user)
        rows.append([help_button(lang, "art", story_id)])
        text += "\n\n" + stage_message(lang, "art")
    if linear_pilot(story_id):
        rows.append([InlineKeyboardButton(text="📚 Мои книги", callback_data="ll_books")])
    else:
        rows.extend(_navigation(story_id).inline_keyboard)
    keyboard = InlineKeyboardMarkup(inline_keyboard=rows)
    if refresh:
        await refresh_pilot_card(callback, text, keyboard, parse_mode="HTML")
        return
    await callback.message.answer(text, parse_mode="HTML", reply_markup=keyboard)
    await callback.answer()


def _notice_tag(notice: str) -> str:
    return hashlib.sha256(notice.encode()).hexdigest()[:16]


@router.callback_query(F.data.startswith("ll_art_notice:"))
async def show_art_notice(callback: CallbackQuery) -> None:
    story_id = _parse_id(callback)
    if story_id is None or callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Откройте книгу в личном чате", show_alert=True)
        return
    draft = await _load_owned(story_id, callback.from_user.id)
    disclosure = configured_image_ai_disclosure()
    if draft is None or not disclosure.ready or not approved_scene_ids(draft):
        await callback.answer("Согласие на иллюстрации недоступно", show_alert=True)
        return
    if not consent_status(draft.consent)["terms_accepted"]:
        await callback.answer("Сначала примите условия книги", show_alert=True)
        return
    notice = disclosure.notice()
    await callback.message.answer(
        notice, parse_mode=None,
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(
                text="✅ Согласен(на) на AI-изображения",
                callback_data=f"ll_art_accept:{story_id}:{_notice_tag(notice)}",
            )],
            [InlineKeyboardButton(
                text="⬅️ Не соглашаться", callback_data=f"ll_book:{story_id}",
            )],
        ]),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("ll_art_accept:"))
async def accept_art_notice(callback: CallbackQuery) -> None:
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Только в личном чате", show_alert=True)
        return
    try:
        _, raw_id, tag = (callback.data or "").split(":")
        story_id = int(raw_id)
        if story_id <= 0:
            raise ValueError
    except ValueError:
        await callback.answer("Неверная книга", show_alert=True)
        return
    disclosure = configured_image_ai_disclosure()
    if not disclosure.ready or tag != _notice_tag(disclosure.notice()):
        await callback.answer("Условия изменились. Откройте их заново.", show_alert=True)
        return
    owner = callback.from_user.id
    statement = stories.c.id == story_id, stories.c.owner_id == owner
    async with async_session_maker() as session:
        raw = (await session.execute(
            select(stories.c.data).where(*statement).with_for_update()
        )).scalar_one_or_none()
        if raw is None:
            await callback.answer("Книга не найдена", show_alert=True)
            return
        draft = StoryDraft.model_validate_json(raw)
        try:
            draft.image_ai_consent = accept_image_ai_consent(
                provider=disclosure.provider, notice=disclosure.notice(),
                terms_accepted=bool(consent_status(draft.consent)["terms_accepted"]),
                disclosure=disclosure,
            )
        except (PermissionError, ValueError):
            await callback.answer("Сначала примите условия книги", show_alert=True)
            return
        await session.execute(update(stories).where(*statement).values(
            data=draft.model_dump_json(), updated_at=datetime.now(UTC),
        ))
        await session.commit()
    await callback.message.answer(
        "✅ Согласие на AI-изображения сохранено. Генерация не запущена.",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(
                text="▶ К иллюстрациям", callback_data=f"ll_art_ready:{story_id}",
            ),
        ]]),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("ll_art_view:"))
async def show_saved_art(callback: CallbackQuery) -> None:
    story_id = _parse_id(callback)
    if story_id is None or callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Откройте книгу в личном чате", show_alert=True)
        return
    owner = callback.from_user.id
    draft = await _load_owned(story_id, owner)
    if draft is None or draft.graph is None:
        await callback.answer("Книга не найдена", show_alert=True)
        return
    jobs = await list_owner_illustration_jobs(story_id=story_id, owner_id=owner)
    completed = {job.scene_id: job for job in jobs if job.status == JobStatus.COMPLETED
                 and job.premium_manifest_fingerprint is None}
    if not completed:
        await callback.answer("Готовых иллюстраций пока нет", show_alert=True)
        return
    rows = [
        [InlineKeyboardButton(
            text=f"🎨 Глава {node.order}",
            callback_data=f"ll_art_photo:{story_id}:{node.order}",
        )]
        for node in sorted(draft.graph.nodes, key=lambda item: item.order)
        if node.id in completed
    ]
    cover = approved_cover_preview_job(draft, jobs, story_id=story_id, owner_id=owner)
    if cover is not None or PILOT_COVER_SCENE_ID in completed:
        rows.insert(0, [InlineKeyboardButton(
            text="📕 Обложка", callback_data=f"ll_art_photo:{story_id}:0",
        )])
    rows.append([InlineKeyboardButton(
        text="⬅️ К иллюстрациям", callback_data=f"ll_art_ready:{story_id}",
    )])
    await callback.message.answer(
        "Выберите иллюстрацию.", reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("ll_art_photo:"))
async def read_saved_art(callback: CallbackQuery) -> None:
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Только в личном чате", show_alert=True)
        return
    try:
        _, raw_id, raw_order = (callback.data or "").split(":")
        story_id, order = int(raw_id), int(raw_order)
        if story_id <= 0 or order < 0:
            raise ValueError
    except ValueError:
        await callback.answer("Неверная иллюстрация", show_alert=True)
        return
    owner = callback.from_user.id
    draft = await _load_owned(story_id, owner)
    if draft is None or draft.graph is None:
        await callback.answer("Книга не найдена", show_alert=True)
        return
    scene = next((node for node in draft.graph.nodes if node.order == order), None)
    jobs = await list_owner_illustration_jobs(story_id=story_id, owner_id=owner)
    cover = approved_cover_preview_job(draft, jobs, story_id=story_id, owner_id=owner) if order == 0 else None
    scene_id = PILOT_COVER_SCENE_ID if order == 0 else (scene.id if scene is not None else None)
    # Existing dedicated pilot covers remain readable even if no new quote is offered.
    job = cover if cover is not None else next((job for job in jobs if job.scene_id == scene_id
                and job.status == JobStatus.COMPLETED
                and job.premium_manifest_fingerprint is None), None)
    if job is None:
        await callback.answer("Иллюстрация не готова", show_alert=True)
        return
    await callback.answer()
    try:
        store = configured_generated_art_store()
        key = illustration_key(owner_id=owner, story_id=story_id, job_id=job.job_id)
        data = await asyncio.to_thread(store.get, key=key)
        if order == 0:
            if job.scene_id == PILOT_COVER_SCENE_ID:
                title, _ = pilot_pdf_labels(draft, story_id=story_id)
                data = await asyncio.to_thread(typeset_cover, data, title)
            else:
                from app.little_legend.gift_cover_preview import preview_regular_cover

                data = await asyncio.to_thread(preview_regular_cover, draft, data)
    except Exception:
        await callback.message.answer("Не удалось прочитать сохранённую иллюстрацию.")
        return
    options = {}
    if cover is not None and package_checkout_allowed(story_id):
        from app.bot.handlers.little_legend import little_legend_language
        from app.bot.handlers.little_legend_gift import cover_package_keyboard

        lang = await little_legend_language(callback.from_user)
        options["reply_markup"] = cover_package_keyboard(story_id, lang)
    filename = f"chapter-{order}.jpg"
    if order == 0:
        filename = "cover.jpg" if job.scene_id == PILOT_COVER_SCENE_ID else "cover-preview.pdf"
    await callback.message.answer_document(
        BufferedInputFile(data, filename=filename),
        caption="Обложка" if order == 0 else f"Иллюстрация к главе {order}",
        **options,
    )


@router.callback_query(F.data.startswith("ll_art_confirm:"))
async def confirm_art_launch(callback: CallbackQuery) -> None:
    story_id = _parse_id(callback)
    if story_id is None or callback.message is None:
        await callback.answer("Неверная книга", show_alert=True)
        return
    if callback.message.chat.type != "private":
        await callback.answer("Только в личном чате", show_alert=True)
        return
    draft = await _load_owned(story_id, callback.from_user.id)
    if draft is None:
        await callback.answer("Книга не найдена", show_alert=True)
        return
    scenes = approved_scene_ids(draft)
    if not scenes:
        await callback.answer("Сначала утвердите рукопись", show_alert=True)
        return
    disclosure = configured_image_ai_disclosure()
    if not disclosure.ready:
        await callback.answer("Генерация иллюстраций пока не настроена", show_alert=True)
        return
    if not consent_allows_image_ai(draft.image_ai_consent, disclosure):
        await callback.answer("Сначала подтвердите согласие на AI-изображения", show_alert=True)
        return
    try:
        job_ids = await enqueue_illustration_jobs(
            story_id=story_id,
            owner_id=callback.from_user.id,
            scene_ids=scenes,
            estimated_cost_usd=0.12 if os.getenv("APP_ENV") == "pilot" else 0.05,
            include_pilot_cover=_pilot_cover_enabled(story_id),
        )
    except (PermissionError, ValueError):
        await callback.answer(
            "Запуск недоступен: проверьте согласия, профиль и статус заказа",
            show_alert=True,
        )
        return
    if linear_pilot(story_id):
        await callback.message.answer(
            f"🎨 Иллюстрации в очереди: {len(job_ids)}. От тебя пока ничего не нужно.",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="Обновить статус", callback_data=f"ll_art_status:{story_id}"),
            ]]),
        )
        await callback.answer()
        return
    await callback.message.answer(
        f"🎨 В очередь поставлено изображений: {len(job_ids)}. "
        "Повторная постановка защищена на уровне базы данных.",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(
                text="🎨 Проверить иллюстрации", callback_data=f"ll_art_ready:{story_id}",
            ),
        ]]),
    )
    await callback.answer()



async def _reply_delivery_status(message, status: EffectStatus) -> None:
    if status == EffectStatus.CONFIRMED:
        await message.answer("PDF этой версии уже отправлен в этот чат.")
    else:
        await message.answer("Подтверждения доставки пока нет. Проверьте чат: повторной отправки не будет.")


@router.callback_query(F.data.startswith("ll_pilot_pdf:"))
async def send_pilot_pdf(callback: CallbackQuery) -> None:
    story_id = _parse_id(callback)
    if (
        story_id is None or callback.message is None
        or callback.message.chat.type != "private"
        or not _pilot_pdf_enabled(story_id)
    ):
        await callback.answer("PDF недоступен здесь", show_alert=True)
        return
    owner = callback.from_user.id
    draft = await _load_owned(story_id, owner)
    if draft is None:
        await callback.answer("Книга не найдена", show_alert=True)
        return
    identity = owner, story_id
    if identity in _pdf_in_progress:
        await callback.answer("Книга уже собирается")
        return
    _pdf_in_progress.add(identity)
    try:
        await callback.answer("Проверяю PDF")
        try:
            previous = await get_pilot_delivery(story_id=story_id, owner_id=owner)
        except Exception:
            await callback.message.answer("Журнал доставки недоступен. PDF не отправлен.")
            return
        if previous and previous.status != EffectStatus.RESERVED:
            await _reply_delivery_status(callback.message, previous.status)
            if previous.status == EffectStatus.CONFIRMED:
                from app.bot.handlers.little_legend_hero_video import offer_after_pdf

                await offer_after_pdf(callback.message, owner_id=owner, story_id=story_id)
            return
        try:
            if os.getenv("LL_PILOT_PDF_WORKER_URL"):
                data = await request_pilot_pdf(story_id=story_id, owner_id=owner)
            else:
                jobs = await list_owner_illustration_jobs(story_id=story_id, owner_id=owner)
                data = await asyncio.to_thread(
                    assemble_pilot_pdf, draft, owner_id=owner, story_id=story_id, jobs=jobs,
                    store=configured_generated_art_store(),
                )
        except PermissionError:
            await record_pdf_outcome(story_id, "not_ready")
            await callback.message.answer("Нужны утверждённые главы, обложка и четыре готовые картинки.")
            return
        except Exception:
            await record_pdf_outcome(story_id, "pdf_error")
            await callback.message.answer("Не удалось собрать PDF. Материалы книги сохранены.")
            return
        async def send() -> int:
            delivered = await callback.message.answer_document(
                BufferedInputFile(data, filename=f"Little-Legend-{story_id}-v2.pdf"),
                caption="Готовая книга: обложка и четыре иллюстрированные главы.",
            )
            return delivered.message_id

        try:
            delivery = await dispatch_pilot_pdf(story_id=story_id, owner_id=owner, send=send)
        except Exception:
            await callback.message.answer("Не удалось проверить журнал доставки. Сверьте чат перед повтором.")
            return
        if delivery != EffectStatus.CONFIRMED:
            await _reply_delivery_status(callback.message, delivery)
        else:
            from app.bot.handlers.little_legend_hero_video import offer_after_pdf

            await offer_after_pdf(callback.message, owner_id=owner, story_id=story_id)
    finally:
        _pdf_in_progress.discard(identity)


_BOOK_STATUS_ICONS = {"done": "✅", "error": "❌", "check": "⚠️", "active": "▶️", "waiting": "⏳"}


@router.message(Command("bookcheck"), F.chat.type == "private")
async def check_book_status(message: Message, command: CommandObject) -> None:
    """Pilot owner lookup, without opening a public CRM or starting any jobs."""
    if os.getenv("APP_ENV") != "pilot" or message.chat.type != "private" or message.from_user is None:
        return
    number = (command.args or "").strip()
    if not 1 <= len(number) <= 10 or not number.isascii() or not number.isdecimal():
        await message.answer("Напишите /bookcheck и номер вашей книги. Например: /bookcheck 2")
        return
    story_id = int(number)
    if not 0 < story_id <= 2_147_483_647:
        await message.answer("Книга не найдена.")
        return
    try:
        async with async_session_maker() as session:
            data = await load_book_diagnostics(
                session, story_id, owner_id=message.from_user.id,
                pilot=os.getenv("LL_PILOT_COVER_STORY_ID") == str(story_id),
            )
    except (ValueError, SQLAlchemyError):
        await message.answer("Сейчас не удалось прочитать статусы. Задания не запускались.")
        return
    if data is None:
        await message.answer("Книга не найдена.")
        return
    header = (
        f"Первый незавершённый этап: {data['first_blocker']}"
        if data["first_blocker"] else "Все этапы подтверждены."
    )
    lines = [
        f"{_BOOK_STATUS_ICONS.get(stage.status, '•')} {stage.name}: {stage.detail}"
        for stage in data["stages"]
    ]
    await message.answer("\n".join([f"Книга №{story_id}", header, "", *lines]), parse_mode=None)
