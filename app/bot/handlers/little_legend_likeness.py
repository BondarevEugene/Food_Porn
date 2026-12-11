"""Private Telegram review UI; explicit actions never call an image provider."""
from __future__ import annotations

import logging
from decimal import Decimal

from aiogram import F, Router
from aiogram.types import (
    BufferedInputFile,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
)

from app.little_legend.illustration_queue_store import list_owner_illustration_jobs
from app.little_legend.likeness_flow import (
    decide_likeness_cover,
    decision_token,
    get_likeness_cover,
    live_photo_references,
    queue_likeness_preview,
    read_likeness_cover,
    server_likeness_pricing,
)
from app.little_legend.likeness_review import art_digest, likeness_enabled
from app.little_legend.premium_job_context import restore_premium_job_context
from app.little_legend.premium_photo_consent import configured_premium_photo_disclosure
from app.little_legend.writer_queue import JobStatus

router = Router(name="little_legend_likeness")
logger = logging.getLogger(__name__)


def _buttons(*pairs: tuple[str, str]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=text, callback_data=data)] for text, data in pairs
    ])


def _price_tag(unit: str, budget: str) -> str:
    return art_digest(f"{unit}:{budget}".encode())[:16]


@router.callback_query(F.data.regexp(r"^lh_(show|start|yes|no|pdf):"))
async def likeness_screen(callback: CallbackQuery) -> None:
    msg = callback.message
    owner = callback.from_user.id
    if not likeness_enabled() or msg is None or msg.chat.type != "private" or msg.chat.id != owner:
        await callback.answer("Доступно только в личном чате владельца книги.", show_alert=True)
        return
    try:
        action, raw_id, *args = (callback.data or "").split(":")
        story = int(raw_id)
        if story <= 0:
            raise ValueError("Invalid story")
        jobs = await list_owner_illustration_jobs(story_id=story, owner_id=owner)
        cover = await get_likeness_cover(story_id=story, owner_id=owner, jobs=jobs)
        refresh = ("Проверить статус", f"lh_show:{story}")
        root = ("К книге", f"ll_book:{story}")
        if action == "lh_start":
            unit, budget = server_likeness_pricing()
            if args != [_price_tag(unit, budget)]:
                raise PermissionError("Preview price has changed")
            await queue_likeness_preview(story_id=story, owner_id=owner)
            await msg.answer("Пробная обложка в очереди. Главы пока не запускаются.", reply_markup=_buttons(refresh))
        elif action in {"lh_yes", "lh_no"}:
            if not cover or len(args) != 1:
                raise PermissionError("Preview expired")
            reject = action == "lh_no"
            await decide_likeness_cover(cover=cover, version=args[0], reject=reject)
            if reject:
                await msg.answer(
                    "Отклонил только пробную обложку. Остальные рисунки не запущены.",
                    reply_markup=_buttons(("Подготовить новую пробу", f"lh_show:{story}"),
                                          ("Заменить фото", f"ll_photo_notice:{story}")),
                )
            else:
                await msg.answer(
                    "Образ утверждён. Главы поставлены в очередь с этой обложкой как образцом.",
                    reply_markup=_buttons(refresh),
                )
        elif action == "lh_pdf":
            if not cover or not cover.likeness_digest or not await live_photo_references(
                story_id=story, owner_id=owner,
            ):
                raise PermissionError("Photo agreement was withdrawn")
            from app.little_legend.router import send_premium_book_to_telegram

            await send_premium_book_to_telegram(story, owner)
            await msg.answer("Запрос на получение книги обработан.")
        elif cover is None:
            if jobs:
                raise PermissionError("A different series already exists")
            if not configured_premium_photo_disclosure().ready:
                raise PermissionError("Photo processing is not configured")
            refs = await live_photo_references(story_id=story, owner_id=owner)
            if not refs:
                await msg.answer(
                    "Сначала отправьте фото человека, который станет героем.",
                    reply_markup=_buttons(("Добавить фото", f"ll_photo_notice:{story}"), root),
                )
            else:
                unit, budget = server_likeness_pricing()
                await msg.answer(
                    f"Сначала рисуем только пробную обложку. Расчётный расход AI: ${Decimal(unit):f}.",
                    reply_markup=_buttons(
                        ("Создать пробную обложку", f"lh_start:{story}:{_price_tag(unit, budget)}"), root,
                    ),
                )
        elif cover.likeness_digest:
            context = restore_premium_job_context(cover)
            ready = len(jobs) == len(context.manifest.requests) and all(
                job.status == JobStatus.COMPLETED for job in jobs
            )
            if ready:
                await msg.answer(
                    "Обложка и главы готовы.", reply_markup=_buttons(("Получить книгу", f"lh_pdf:{story}"), root),
                )
            else:
                count = sum(job.status == JobStatus.COMPLETED for job in jobs)
                await msg.answer(
                    f"Иллюстрации готовы: {count} из {len(context.manifest.requests)} (включая обложку).",
                    reply_markup=_buttons(refresh),
                )
        elif cover.status != JobStatus.COMPLETED:
            await msg.answer(
                "Пробная обложка не готова. Повторный запуск не нужен.", reply_markup=_buttons(refresh),
            )
        else:
            image = await read_likeness_cover(cover)
            version = decision_token(cover, image)
            context = restore_premium_job_context(cover)
            remaining = Decimal(
                context.manifest.total_estimated_micro_usd
                - context.manifest.requests[0].estimated_micro_usd
            ) / 1_000_000
            await msg.answer_photo(
                BufferedInputFile(image, filename="hero-preview.jpg"),
                caption=f"Узнаёте героя? При утверждении запустятся главы. Расчётный расход AI: ${remaining:f}.",
                protect_content=True,
                reply_markup=_buttons(
                    ("Похоже, запустить главы", f"lh_yes:{story}:{version}"),
                    ("Не похоже", f"lh_no:{story}:{version}"),
                ),
            )
    except (PermissionError, ValueError):
        await callback.answer("Шаг недоступен. Откройте текущий этап книги заново.", show_alert=True)
        return
    except Exception:
        logger.warning("Little Legend likeness action could not be completed")
        await callback.answer("Не удалось проверить статус. Повторно оплачивать ничего не нужно.", show_alert=True)
        return
    await callback.answer()
