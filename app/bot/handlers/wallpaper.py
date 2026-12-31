"""Create a thoughtful visual gift from one to seven uploaded photographs."""
from __future__ import annotations

import asyncio
import html
import logging
import os
import re
import shutil
import uuid
from decimal import Decimal
from functools import wraps
from io import BytesIO
from pathlib import Path

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import (
    CallbackQuery,
    FSInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    ReplyKeyboardRemove,
    WebAppInfo,
)
from PIL import Image, ImageDraw, ImageFont, ImageOps, UnidentifiedImageError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.bot.keyboards import add_wayforpay_option
from app.bot.states.wallpaper import WallpaperStates
from app.config import Settings, get_settings
from app.crm.ad_drafts import attribute_collage_for_payment
from app.crm.models import GiftPaymentReceipt, GiftPurchase
from app.database.repositories import WallpaperOrderRepository, WayForPayPaymentRepository
from app.services.critical_operations import ai_failure_reason, report_terminal_ai
from app.services.free_access import has_free_customer_access
from app.services.gift_delivery import deliver_paid_gift
from app.services.gift_drafts import delete_gift_draft, load_gift_draft, store_gift_draft
from app.services.gift_fulfillment import GiftFulfillmentBusy, process_paid_gift_purchase
from app.services.gift_pricing import checkout_price_uah
from app.services.gift_purchases import (
    GiftPriceUnavailable,
    create_gift_quote,
    selected_gift_amounts,
)
from app.services.gift_storage import GiftStorageUnavailable, require_gift_storage
from app.services.goal_story import GoalScenePlanner
from app.services.payment import PaymentService
from app.services.portmone_sandbox import send_portmone_sandbox_offer
from app.services.print_bundle import create_print_bundle
from app.services.replicate_vision_board import ImageSafetyError, ReplicateVisionBoardRenderer
from app.services.stars import OrderRef, create_invoice
from app.services.video_story_plans import VideoTier
from app.services.wallpaper_studio import archive_source_photos
from app.services.wayforpay import WayForPayService, apply_verified_payment

router = Router(name="wallpaper")
logger = logging.getLogger(__name__)

# Безопасный кеш блокировок пользователей с ограничением/очисткой при необходимости
_locks_cache: dict[int, asyncio.Lock] = {}


def get_user_lock(user_id: int) -> asyncio.Lock:
    if user_id not in _locks_cache:
        _locks_cache[user_id] = asyncio.Lock()
    return _locks_cache[user_id]


def serialized_gift_step(handler):
    """Serialize draft mutations with photo upload and generation for one user."""
    @wraps(handler)
    async def guarded(event, state, *args, **kwargs):
        lock = get_user_lock(event.from_user.id)
        if lock.locked():
            if hasattr(event, "data"):
                await event.answer("⏳ Зачекайте / Подождите / Please wait")
                return
            # Text/photo updates may be queued behind an album upload.
        async with lock:
            return await handler(event, state, *args, **kwargs)
    return guarded


async def _remember_step_message(state, response):
    message_id = getattr(response, "message_id", None)
    if type(message_id) is int and message_id > 0:
        await state.update_data(gift_step_message_id=message_id)


async def _current_step_button(callback, state):
    marker = (await state.get_data()).get("gift_step_message_id")
    message_id = getattr(callback.message, "message_id", None)
    if type(marker) is int and type(message_id) is int and marker != message_id:
        await callback.answer("Кнопка застаріла / Используйте последние кнопки / Use the latest buttons", show_alert=True)
        return False
    return True


MAX_GIFT_PHOTOS = 7


def text_for(lang: str, uk: str, ru: str, en: str) -> str:
    return {"ru": ru, "en": en}.get(lang, uk)


def gift_step_header(lang: str, step: int) -> str:
    titles = (
        ("Фото", "Фото", "Photos"),
        ("Формат", "Формат", "Format"),
        ("Цілі та стиль", "Цели и стиль", "Wishes & style"),
        ("Створення", "Создание", "Creation"),
    )
    prefix = text_for(lang, "Крок", "Шаг", "Step")
    return f"{'▰' * step}{'▱' * (4 - step)}  {prefix} {step}/4 · {text_for(lang, *titles[step - 1])}\n\n"


def gift_keyboard(lang: str, selected: str = "dark") -> InlineKeyboardMarkup:
    styles = (
        ("dark", "🌙 Темна", "🌙 Тёмная", "🌙 Dark"),
        ("light", "☀️ Світла", "☀️ Светлая", "☀️ Light"),
        ("color", "🌈 Кольорова", "🌈 Цветная", "🌈 Color"),
    )
    # This keyboard is used only after the photo and product stages.
    # Never offer to restart photo upload from the style selection step.
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text=("✓ " if key == selected else "") + text_for(lang, uk, ru, en),
            callback_data=f"gift_style:{key}",
        )] for key, uk, ru, en in styles
    ] + [

        [InlineKeyboardButton(
            text=text_for(lang, "⬅️ Обрати формат", "⬅️ Выбрать формат", "⬅️ Choose format"),
            callback_data="gift_back_to_product",
        )],
        [InlineKeyboardButton(
            text=text_for(lang, "🏠 Головна", "🏠 Главная", "🏠 Home"),
            callback_data="back_to_products",
        )],
    ])


def gift_review_text(
    lang: str, quote: GiftPurchase, *, photo_count: int,
) -> str:
    """Readable, escaped, localized order summary before any charge."""
    product = {
        "collage": ("🖼 Колаж", "🖼 Коллаж", "🖼 Collage"),
        "video": ("🎬 Відеоісторія", "🎬 Видеоистория", "🎬 Video story"),
        "both": ("✨ Колаж + відео", "✨ Коллаж + видео", "✨ Collage + video"),
    }[quote.product_choice]
    style = {
        "dark": ("🌙 Темний", "🌙 Тёмный", "🌙 Dark"),
        "light": ("☀️ Світлий", "☀️ Светлый", "☀️ Light"),
        "color": ("🌈 Кольоровий", "🌈 Цветной", "🌈 Colorful"),
    }[quote.visual_style]
    goals = "\n".join(
        f"{index}. {html.escape(str(goal))}"
        for index, goal in enumerate(quote.goals, 1)
    )
    return (
        text_for(
            lang,
            "▰▰▰▰ ✅ <b>Крок 4/4 · Перевірте замовлення</b>",
            "▰▰▰▰ ✅ <b>Шаг 4/4 · Проверьте заказ</b>",
            "▰▰▰▰ ✅ <b>Step 4/4 · Review your order</b>",
        )
        + "\n\n"
        + text_for(lang, *product)
        + "\n"
        + text_for(lang, "📷 Фото", "📷 Фото", "📷 Photos")
        + f": {photo_count}\n"
        + text_for(lang, "🎨 Стиль", "🎨 Стиль", "🎨 Style")
        + ": " + text_for(lang, *style) + "\n\n"
        + text_for(lang, "🎯 <b>Ваші цілі</b>", "🎯 <b>Ваши цели</b>",
                   "🎯 <b>Your goals</b>")
        + "\n" + goals + "\n\n"
        + text_for(lang, "💳 <b>Вартість</b>", "💳 <b>Стоимость</b>",
                   "💳 <b>Price</b>")
        + "\n"
        + text_for(lang, "Колаж", "Коллаж", "Collage")
        + f": {quote.collage_amount:.2f} UAH\n"
        + text_for(lang, "Відео", "Видео", "Video")
        + f": {quote.video_amount:.2f} UAH\n"
        + text_for(lang, "<b>Разом", "<b>Итого", "<b>Total")
        + f": {quote.total_amount:.2f} UAH</b>\n\n"
        + text_for(
            lang, "Все правильно? Підтвердіть замовлення.",
            "Всё правильно? Подтвердите заказ.",
            "Everything correct? Confirm your order.",
        )
    )


def gift_review_keyboard(lang: str) -> InlineKeyboardMarkup:
    """Customer confirms the exact quote before a checkout is created."""
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text=text_for(lang, "✅ Підтвердити замовлення", "✅ Подтвердить заказ", "✅ Confirm order"),
            callback_data="gift_review_confirm",
        )],
        [InlineKeyboardButton(
            text=text_for(lang, "✏️ Змінити цілі або стиль", "✏️ Изменить цели или стиль",
                          "✏️ Edit goals or style"),
            callback_data="gift_review_edit",
        )],
        [InlineKeyboardButton(
            text=text_for(lang, "🎁 Змінити формат", "🎁 Изменить формат", "🎁 Change format"),
            callback_data="gift_review_change_product",
        )],
        [InlineKeyboardButton(
            text=text_for(lang, "🏠 Головна", "🏠 Главная", "🏠 Home"),
            callback_data="back_to_products",
        )],
    ])


def gift_photo_start_keyboard(lang: str) -> InlineKeyboardMarkup:
    """Photo stage: no style or checkout actions."""
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text=text_for(lang, "📷 Додати фото", "📷 Добавить фото", "📷 Add photos"),
            callback_data="gift_five_photos",
        )],
        [InlineKeyboardButton(
            text=text_for(lang, "🏠 Головна", "🏠 Главная", "🏠 Home"),
            callback_data="back_to_products",
        )],
    ])


def safety_recovery_keyboard(lang: str, photo_count: int) -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(
        text=text_for(lang, "📷 Інше фото", "📷 Другое фото", "📷 Another photo"),
        callback_data="gift_safety_one_photo",
    )]]
    if photo_count > 1:
        rows.append([InlineKeyboardButton(
            text=text_for(lang, "🖼 Замінити фото", "🖼 Заменить фото", "🖼 Replace photos"),
            callback_data="gift_safety_five_photos",
        )])
    rows.append([InlineKeyboardButton(
        text=text_for(lang, "✍️ Змінити цілі", "✍️ Изменить цели", "✍️ Revise goals"),
        callback_data="gift_safety_goals",
    )])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def finish_photos_keyboard(lang: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text=text_for(lang, "➡️ Далі · Обрати формат", "➡️ Далее · Выбрать формат", "➡️ Next · Choose format"),
            callback_data="gift_photos_done",
        )],
        [InlineKeyboardButton(
            text=text_for(lang, "🏠 Головна", "🏠 Главная", "🏠 Home"),
            callback_data="back_to_products",
        )],
    ])


def photo_upload_status(lang: str, count: int, limit: int = MAX_GIFT_PHOTOS) -> str:
    """Short per-photo progress text in the user's chosen language."""
    return gift_step_header(lang, 1) + text_for(
        lang,
        f"📷 <b>Фото · {count}/{limit}</b>\n"
        + ("Усі фото збережено. Натисніть «Далі»." if count >= limit else "Додайте ще фото або перейдіть далі."),
        f"📷 <b>Фото · {count}/{limit}</b>\n"
        + ("Все фото сохранены. Нажмите «Далее»." if count >= limit else "Добавьте ещё фото или переходите дальше."),
        f"📷 <b>Photos · {count}/{limit}</b>\n"
        + ("All photos saved. Tap Next." if count >= limit else "Add another photo or tap Next."),
    )


def gift_product_keyboard(lang: str, selected: str | None = None, *, video_ready: bool = True) -> InlineKeyboardMarkup:
    """Select the requested deliverables once, after photo upload."""
    choices = (
        ("collage", "🖼️ Лише колаж", "🖼️ Только коллаж", "🖼️ Collage only"),
        ("video", "🎬 Лише відеоісторія", "🎬 Только видеоистория", "🎬 Video only"),
        ("both", "✨ Колаж + відео", "✨ Коллаж + видео", "✨ Collage + video"),
    )
    rows = [
        [InlineKeyboardButton(
            text=("✓ " if key == selected else "") + text_for(lang, uk, ru, en)
            + (text_for(lang, " · недоступно", " · недоступно", " · unavailable")
               if key in {"video", "both"} and not video_ready else ""),
            callback_data=f"gift_product:{key}"
        )]
        for key, uk, ru, en in choices if video_ready or key == "collage"
    ]
    rows.extend([
        [InlineKeyboardButton(
            text=text_for(lang, "⬅️ До фото", "⬅️ К фото", "⬅️ Photos"),
            callback_data="gift_back_to_photos",
        )],
        [InlineKeyboardButton(
            text=text_for(lang, "🏠 Головна", "🏠 Главная", "🏠 Home"),
            callback_data="back_to_products",
        )],
    ])
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def _video_format_available(settings, factory, user_id, username) -> bool:
    if settings.public_free_generation_enabled:
        return False
    try:
        from app.services.settings_service import product_available

        if not await product_available("video", user_id, username):
            return False
        await selected_gift_amounts(factory, settings, "video")
        return True
    except Exception:
        return False


def gift_format_prompt(lang, video_ready):
    message = gift_step_header(lang, 2) + text_for(
        lang, "Оберіть результат. Колаж — два готові зображення для телефону й комп’ютера.",
        "Выберите результат. Коллаж — два готовых изображения для телефона и компьютера.",
        "Choose the result. A collage includes two ready-to-use images for phone and desktop.",
    )
    if not video_ready:
        message += "\n\n" + text_for(lang, "🎬 Відеоісторії поки недоступні.",
                                      "🎬 Видеоистории пока недоступны.", "🎬 Video stories are not yet available.")
    return message


def gift_format_label(lang: str, product: str | None) -> str:
    labels = {
        "collage": ("🖼️ Формат: лише колаж", "🖼️ Формат: только коллаж", "🖼️ Format: collage only"),
        "video": ("🎬 Формат: відеоісторія", "🎬 Формат: видеоистория", "🎬 Format: video story"),
        "both": ("✨ Формат: колаж + відео", "✨ Формат: коллаж + видео", "✨ Format: collage + video"),
    }
    return text_for(lang, *labels[product]) + "\n\n" if product in labels else ""


def video_story_entry_keyboard(settings: Settings, lang: str) -> InlineKeyboardMarkup | None:
    """Use the paid Scene Studio flow; Telegram has no standalone video checkout."""
    if not settings.miniapp_url:
        return None
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(
            text=text_for(lang, "🎬 Відкрити Scene Studio", "🎬 Открыть Scene Studio",
                          "🎬 Open Scene Studio"),
            web_app=WebAppInfo(url=settings.miniapp_url),
        ),
    ]])


async def send_video_story_entry(callback: CallbackQuery, state: FSMContext,
                                 settings: Settings) -> None:
    """Previously uploaded photos are archived with the collage, not kept in uploads."""
    data = await state.get_data()
    lang = data.get("ui_lang") or data.get("lang") or language_for(callback.from_user)
    if settings.public_free_generation_enabled:
        await callback.answer(_free_launch_video_message(lang), show_alert=True)
        return
    if not settings.miniapp_url:
        await callback.answer(text_for(
            lang, "Майстерня тимчасово недоступна. Спробуйте пізніше.",
            "Мастерская временно недоступна. Попробуйте позже.",
            "Scene Studio is temporarily unavailable. Please try later.",
        ), show_alert=True)
        return
    await callback.message.answer(
        text_for(
            lang,
            "🎬 Ваші готові колажі та збережені фото доступні в Scene Studio. "
            "Відкрийте оплачений колаж, оберіть відеоісторію та її окрему оплату. "
            "Повторно завантажувати фото не потрібно.",
            "🎬 Ваши готовые коллажи и сохранённые фото доступны в Scene Studio. "
            "Откройте оплаченный коллаж и выберите видеоисторию с отдельной оплатой. "
            "Повторно загружать фото не нужно.",
            "🎬 Your completed collages and saved photos are in Scene Studio. "
            "Open your paid collage and select the separately paid video story. "
            "No need to upload photos again.",
        ),
        reply_markup=video_story_entry_keyboard(settings, lang),
    )
    await callback.answer()


@router.callback_query(F.data == "gift_video_plans")
async def show_gift_video_plans(callback: CallbackQuery, state: FSMContext,
                                settings: Settings) -> None:
    await send_video_story_entry(callback, state, settings)


@router.callback_query(F.data.startswith("gift_video_tier:"))
async def choose_gift_video_tier(callback: CallbackQuery, state: FSMContext,
                                 settings: Settings) -> None:
    """Support old inline tariff buttons without promising unavailable 30/60s renders."""
    try:
        VideoTier((callback.data or "").removeprefix("gift_video_tier:"))
    except ValueError:
        await callback.answer("Невідомий тариф / Неизвестный тариф", show_alert=True)
        return
    await send_video_story_entry(callback, state, settings)


@router.callback_query(F.data.in_({"gift_safety_one_photo", "gift_safety_five_photos", "gift_safety_goals"}))
@serialized_gift_step
async def recover_blocked_gift(callback: CallbackQuery, state: FSMContext, settings: Settings,
                               session_factory: async_sessionmaker[AsyncSession] | None = None) -> None:
    data = await state.get_data()
    if not data.get("blocked_input") or await state.get_state() != WallpaperStates.waiting_for_goals.state:
        await callback.answer("Почніть новий подарунок через /start 💛")
        return
    lang = data.get("lang", "uk")
    if callback.data == "gift_safety_goals":
        await state.set_state(WallpaperStates.waiting_for_goals)
        await callback.message.answer(text_for(lang,
                                               "Фото збережені 💛 Напишіть від 5 до 9 оновлених цілей, кожну з нового рядка.",
                                               "Фото сохранены 💛 Напишите от 5 до 9 уточнённых целей, каждую с новой строки.",
                                               "Your photos are saved 💛 Send 5 to 9 revised goals, one per line."))
    else:
        if callback.data == "gift_safety_five_photos" and len(upload_paths(settings, callback.from_user.id)) <= 1:
            await callback.answer("Цей варіант доступний для замовлення з кількома фото.")
            return
        folder = settings.uploads_dir / "wallpapers" / str(callback.from_user.id)
        if folder.exists():
            await asyncio.to_thread(shutil.rmtree, folder)
        await state.update_data(render_job=None, blocked_input=False, gift_quote_id=None, gift_step_message_id=None,
                                gift_product=None, gift_upload_status_message_id=None)
        await _save_gift_progress(session_factory, settings, callback.from_user.id, await state.get_data(), "photos")
        five = callback.data == "gift_safety_five_photos"
        await state.set_state(WallpaperStates.waiting_for_five_photos if five else
                              WallpaperStates.waiting_for_photo)
        await callback.message.answer(gift_step_header(lang, 1) + text_for(lang,
                                               "Цілі й стиль збережені 💛 Надішліть від 1 до 7 нових фото й натисніть «Готово»." if five else
                                               "Цілі й стиль збережені 💛 Надішліть інше фото.",
                                               "Цели и стиль сохранены 💛 Пришлите от 1 до 7 новых фото и нажмите «Готово»." if five else
                                               "Цели и стиль сохранены 💛 Пришлите другое фото.",
                                               "Your goals and style are saved 💛 Send 1 to 7 new photos and tap Done." if five else
                                               "Your goals and style are saved 💛 Send another photo."))
    await callback.answer()


def language_for(user: object) -> str:
    code = (getattr(user, "language_code", "") or "").lower()
    return "ru" if code.startswith("ru") else "en" if code.startswith("en") else "uk"


def upload_paths(settings: Settings, user_id: int) -> list[Path]:
    folder = settings.uploads_dir / "wallpapers" / str(user_id)
    portrait = folder / "portrait.jpg"
    album = [
        path for path in folder.glob("photo_*.jpg")
        if path.is_file() and re.fullmatch(r"photo_[0-9]+", path.stem)
    ]
    album.sort(key=lambda path: int(path.stem.removeprefix("photo_")))
    return [path.absolute() for path in (([portrait] if portrait.is_file() else []) + album)]


def parse_five_goals(text: str) -> list[str]:
    """Require five to nine customer goals and keep their original wording."""
    goals = [re.sub(r"^\s*[1-9][.)]\s*", "", line).strip()
             for line in text.splitlines() if line.strip()]
    if not 5 <= len(goals) <= 9 or any(not goal for goal in goals):
        raise ValueError("Send five to nine non-empty goals, one per line")
    return goals


def save_photo(payload: bytes, destination: Path) -> None:
    with Image.open(BytesIO(payload)) as image:
        image.verify()
    with Image.open(BytesIO(payload)) as opened:
        image = ImageOps.exif_transpose(opened).convert("RGB")
        image.thumbnail((3000, 3000), Image.Resampling.LANCZOS)
        if min(image.size) < 300:
            raise ValueError("Image too small")
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = destination.with_name(f".{uuid.uuid4().hex}.jpg")
        try:
            image.save(temporary, "JPEG", quality=93, optimize=True)
            os.replace(temporary, destination)
        finally:
            temporary.unlink(missing_ok=True)


def make_preview(image_path: Path) -> Path:
    preview = image_path.with_name(f"preview_{image_path.stem}.jpg")
    with Image.open(image_path) as source:
        image = source.convert("RGBA")
    overlay = Image.new("RGBA", image.size)
    draw = ImageDraw.Draw(overlay)
    font_path = Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")
    if not font_path.exists():
        font_path = Path("C:/Windows/Fonts/arial.ttf")
    font = (ImageFont.truetype(str(font_path), max(17, image.width // 44))
            if font_path.exists() else ImageFont.load_default())
    label = "PREVIEW"
    bbox = draw.textbbox((0, 0), label, font=font)
    margin = max(22, image.width // 28)
    x = image.width - (bbox[2] - bbox[0]) - margin
    y = image.height - (bbox[3] - bbox[1]) - margin
    draw.text((x, y), label, font=font, fill=(255, 255, 255, 115),
              stroke_width=1, stroke_fill=(20, 15, 10, 125))
    Image.alpha_composite(image, overlay).convert("RGB").save(
        preview, "JPEG", quality=92, subsampling=0, optimize=True)
    return preview


def _photo_batch_version(photos: list[Path]) -> list[list[str | int]]:
    version = []
    for photo in photos:
        try:
            stat = photo.stat()
        except FileNotFoundError:
            continue
        version.append([photo.name, stat.st_mtime_ns, stat.st_size])
    return version


async def start_wallpaper_from_start(message: Message, state: FSMContext,
                                     settings: Settings | None = None, user_id: int | None = None,
                                     lang: str | None = None) -> None:
    settings = settings or get_settings()
    user_id = user_id or message.from_user.id
    lang = lang or language_for(message.from_user)
    if await state.get_state() == WallpaperStates.generating.state:
        await message.answer(text_for(
            lang, "Подарунок ще створюється.", "Подарок ещё создаётся.", "Your gift is still being created.",
        ))
        return
    photos = upload_paths(settings, user_id)
    if photos:
        token = uuid.uuid4().hex[:16]
        await state.update_data(
            gift_restart_token=token, gift_restart_photos=_photo_batch_version(photos),
            gift_restart_step=await state.get_state(),
        )
        await message.answer(
            text_for(
                lang,
                f"У чернетці вже є фото: {len(photos)}. Можна продовжити або видалити чернетку й почати заново.",
                f"В черновике уже есть фото: {len(photos)}. Можно продолжить или удалить черновик и начать заново.",
                f"Your draft has {len(photos)} saved photos. Resume it or discard it and start over.",
            ),
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(
                    text=text_for(lang, "➡️ Продовжити чернетку", "➡️ Продолжить черновик", "➡️ Resume draft"),
                    callback_data="gift_resume",
                )],
                [InlineKeyboardButton(
                    text=text_for(lang, "🗑️ Видалити чернетку й почати заново", "🗑️ Удалить черновик и начать заново",
                                  "🗑️ Discard draft and start over"),
                    callback_data=f"gift_restart:{token}",
                )],
            ]),
        )
        return
    await _begin_empty_gift(message, state, lang)


async def _begin_empty_gift(message: Message, state: FSMContext, lang: str) -> None:
    selected = (await state.get_data()).get("lang_selected", False)
    await state.clear()
    await state.update_data(ui_lang=lang, lang=lang, lang_selected=selected, style="dark")
    await state.set_state(WallpaperStates.waiting_for_photo)
    await message.answer(
        gift_step_header(lang, 1) + text_for(
            lang,
            "Надішліть 1–7 фото — по одному або альбомом. Коли всі фото завантажено, натисніть «Далі».",
            "Пришлите 1–7 фото, по одному или альбомом. Когда все фото загружены, нажмите «Далее».",
            "Send 1–7 photos separately or as an album. Once uploaded, tap Next.",
        ), reply_markup=gift_photo_start_keyboard(lang),
    )


def _saved_goals_keyboard(lang: str, style: str, product: str | None = None) -> InlineKeyboardMarkup:
    keyboard = gift_keyboard(lang, style)
    title = (text_for(lang, "➡️ Далі · Створити колаж", "➡️ Далее · Создать коллаж",
                      "➡️ Next · Create collage")
             if product in {"collage", None} else
             text_for(lang, "➡️ Далі · Перевірити замовлення", "➡️ Далее · Проверить заказ",
                      "➡️ Next · Review order"))
    # Put the primary next action below the style choices, before navigation.
    keyboard.inline_keyboard.insert(-2, [InlineKeyboardButton(text=title, callback_data="gift_continue_goals")])
    return keyboard


async def _restore_gift(message: Message, user, state: FSMContext, settings: Settings, session_factory) -> None:
    data = await state.get_data()
    candidate = data.get("ui_lang")
    lang = candidate if candidate in {"uk", "ru", "en"} else language_for(user)
    if await state.get_state() == WallpaperStates.generating.state:
        await message.answer(text_for(
            lang, "Подарунок ще створюється.", "Подарок ещё создаётся.", "Your gift is still being created.",
        ))
        return
    photos = upload_paths(settings, user.id)
    draft = None
    if session_factory:
        try:
            draft = await load_gift_draft(session_factory, user.id)
        except Exception:
            logger.warning("Could not read gift draft metadata")
    if not 1 <= len(photos) <= MAX_GIFT_PHOTOS:
        if not photos and draft and draft.stage == "photos" and not draft.photo_paths:
            saved_lang = draft.language if draft.language in {"uk", "ru", "en"} else lang
            await state.clear()
            await state.update_data(lang=saved_lang, ui_lang=saved_lang, lang_selected=True,
                                    style=draft.style, goals=list(draft.goals or []), gift_product=None)
            await state.set_state(WallpaperStates.waiting_for_photo)
            await message.answer(gift_step_header(saved_lang, 1) + text_for(
                saved_lang, "Цілі й стиль збережено. Надішліть нові фото.",
                "Цели и стиль сохранены. Пришлите новые фото.",
                "Your wishes and style are saved. Send new photos.",
            ), reply_markup=gift_photo_start_keyboard(saved_lang))
            return
        await message.answer(text_for(
            lang, "Збережених фото немає. Почніть новий подарунок через /start 💛",
            "Не нашёл сохранённый комплект фото. Начните новый подарок через /start 💛",
            "No saved photos found. Start a new gift with /start 💛",
        ))
        return
    if draft and set(draft.photo_paths or []) != {str(photo) for photo in photos}:
        draft = None  # Never apply another batch's wishes to these photos.
    if draft and candidate not in {"uk", "ru", "en"} and draft.language in {"uk", "ru", "en"}:
        lang = draft.language
    active_step = await state.get_state()
    live_draft = draft is None and active_step in {
        WallpaperStates.waiting_for_product.state, WallpaperStates.waiting_for_goals.state,
    }
    if live_draft:
        style = data.get("style") if data.get("style") in {"dark", "light", "color"} else "dark"
        choice = data.get("gift_product") if data.get("gift_product") in {"collage", "video", "both"} else None
        goals = list(data.get("goals") or [])
        stage = "goals" if active_step == WallpaperStates.waiting_for_goals.state and choice else "product"
    else:
        style = draft.style if draft and draft.style in {"dark", "light", "color"} else "dark"
        choice = draft.product_choice if draft and draft.product_choice in {"collage", "video", "both"} else None
        goals = list(draft.goals or []) if draft else []
        stage = draft.stage if draft else "product"
    video_ready = await _video_format_available(settings, session_factory, user.id, getattr(user, "username", None))
    if choice in {"video", "both"}:
        from app.services.settings_service import product_available

        try:
            if settings.public_free_generation_enabled:
                raise GiftPriceUnavailable("video")
            if not await product_available("video", user.id, getattr(user, "username", None)):
                raise GiftPriceUnavailable("video")
            await selected_gift_amounts(session_factory, settings, choice)
        except GiftPriceUnavailable as exc:
            video_ready = exc.product != "video"
            choice, stage = None, "product"
        except Exception:
            logger.warning("Could not verify gift prices when resuming")
            choice, stage = None, "product"
    same_active_inputs = (
        (draft is not None or live_draft) and stage in {"goals", "ready"}
        and data.get("goals") == goals and data.get("style") == style and data.get("gift_product") == choice
    )
    await state.clear()
    await state.update_data(
        ui_lang=lang, lang=lang, lang_selected=bool(draft or data.get("lang_selected")),
        style=style, gift_product=choice, goals=goals,
        render_job=data.get("render_job") if same_active_inputs else None,
        blocked_input=bool(same_active_inputs and data.get("blocked_input")),
    )
    if stage == "photos":
        await state.set_state(WallpaperStates.waiting_for_five_photos)
        await message.answer(gift_step_header(lang, 1) + text_for(
            lang, f"У чернетці {len(photos)} фото. Можете додати ще або продовжити.",
            f"В черновике {len(photos)} фото. Можно добавить ещё или продолжить.",
            f"There are {len(photos)} saved photos. Add more or continue.",
        ), reply_markup=finish_photos_keyboard(lang))
    elif choice and stage in {"goals", "ready"}:
        await state.set_state(WallpaperStates.waiting_for_goals)
        ready = 5 <= len(goals) <= 9
        response = await message.answer(
            gift_step_header(lang, 3) + gift_format_label(lang, choice) + (text_for(
                lang, "Фото, формат і стиль відновлено. Продовжуйте або надішліть новий текст.",
                "Фото, формат и стиль восстановлены. Продолжите или пришлите новый текст.",
                "Photos, format and style are restored. Continue or send replacement wishes.",
            ) if ready else text_for(
                lang, "Фото, формат і стиль відновлено. Надішліть 5–9 цілей.",
                "Фото, формат и стиль восстановлены. Пришлите 5–9 целей.",
                "Photos, format and style are restored. Send 5–9 wishes.",
            )),
            reply_markup=_saved_goals_keyboard(lang, style, choice) if ready else gift_keyboard(lang, style),
        )
        await _remember_step_message(state, response)
    else:
        await state.set_state(WallpaperStates.waiting_for_product)
        response = await message.answer(
            gift_format_prompt(lang, video_ready) + "\n\n" + text_for(
                lang, f"📷 Збережено {len(photos)} фото.", f"📷 Сохранено {len(photos)} фото.",
                f"📷 Saved {len(photos)} photos.",
            ), reply_markup=gift_product_keyboard(lang, choice, video_ready=video_ready))
        await _remember_step_message(state, response)


@router.message(F.chat.type == "private", Command("resume"))
@serialized_gift_step
async def resume_saved_photos(message: Message, state: FSMContext, settings: Settings,
                              session_factory: async_sessionmaker[AsyncSession] | None = None) -> None:
    """Recover only the current user's unsubmitted gift data."""
    from app.services.settings_service import product_available

    user = message.from_user
    if user and await product_available("gift", user.id, getattr(user, "username", None)):
        await _restore_gift(message, user, state, settings, session_factory)


@router.callback_query(F.message.chat.type == "private", F.data == "gift_resume")
async def resume_gift_button(callback: CallbackQuery, state: FSMContext, settings: Settings,
                             session_factory: async_sessionmaker[AsyncSession]) -> None:
    from app.services.settings_service import product_available

    user = callback.from_user
    if not await product_available("gift", user.id, getattr(user, "username", None)):
        await callback.answer("Недоступно / Unavailable", show_alert=True)
        return
    await callback.answer()
    async with get_user_lock(user.id):
        await _restore_gift(callback.message, user, state, settings, session_factory)


@router.callback_query(F.message.chat.type == "private", F.data.regexp(r"^gift_restart:[0-9a-f]{16}$"))
async def restart_gift_button(callback: CallbackQuery, state: FSMContext, settings: Settings,
                              session_factory: async_sessionmaker[AsyncSession]) -> None:
    from app.services.settings_service import product_available

    user = callback.from_user
    if not await product_available("gift", user.id, getattr(user, "username", None)):
        await callback.answer("Недоступно / Unavailable", show_alert=True)
        return
    async with get_user_lock(user.id):
        data = await state.get_data()
        step = await state.get_state()
        if (
            data.get("gift_restart_token") != callback.data.split(":")[1]
            or step == WallpaperStates.generating.state or data.get("gift_restart_step") != step
            or data.get("gift_restart_photos") != _photo_batch_version(upload_paths(settings, user.id))
        ):
            await callback.answer("Кнопка застаріла / Please reopen the gift", show_alert=True)
            return
        try:
            await delete_gift_draft(session_factory, user.id)
        except Exception:
            logger.warning("Could not discard gift draft")
            await callback.answer("Не удалось удалить черновик. Попробуйте ещё раз.", show_alert=True)
            return
        folder = settings.uploads_dir / "wallpapers" / str(user.id)
        if folder.exists():
            shutil.rmtree(folder)
        await callback.answer()
        await _begin_empty_gift(callback.message, state, data.get("ui_lang") or language_for(user))


async def _save_gift_progress(factory, settings: Settings, user_id: int, data: dict, stage: str) -> None:
    if factory is None:
        return
    try:
        await store_gift_draft(
            factory, user_id=user_id, product_choice=data.get("gift_product"), goals=data.get("goals"),
            photo_paths=upload_paths(settings, user_id), style=data.get("style", "dark"),
            language=data.get("lang", "uk"), stage=stage,
        )
    except Exception:
        logger.warning("Could not persist gift progress")


@router.callback_query(F.data.startswith("gift_style:"))
@serialized_gift_step
async def select_gift_style(
    callback: CallbackQuery, state: FSMContext, session_factory: async_sessionmaker[AsyncSession] | None = None,
) -> None:
    style = (callback.data or "").removeprefix("gift_style:")
    current = await state.get_state()
    # Old Telegram buttons can survive a new step or a Railway restart.
    # Style is a decision only at the goals/style stage.
    allowed = {WallpaperStates.waiting_for_goals.state}
    if style not in {"dark", "light", "color"} or current not in allowed:
        await callback.answer("Почніть новий подарунок через /start 💛")
        return
    if not await _current_step_button(callback, state):
        return
    data = await state.get_data()
    if data.get("style") != style:
        await state.update_data(style=style, render_job=None, gift_quote_id=None)
        await _save_gift_progress(
            session_factory, get_settings(), callback.from_user.id, {**data, "style": style}, "ready" if 5 <= len(data.get("goals") or []) <= 9 else "goals",
        )
    label = {
        "dark": ("темну", "тёмную", "dark"),
        "light": ("світлу", "светлую", "light"),
        "color": ("кольорову", "цветную", "colorful"),
    }[style]
    lang = data.get("lang", "uk")
    if callback.message:
        try:
            await callback.message.edit_reply_markup(reply_markup=(
                _saved_goals_keyboard(lang, style, data.get("gift_product")) if 5 <= len(data.get("goals") or []) <= 9 else gift_keyboard(lang, style)
            ))
        except Exception:
            logger.debug("Could not update gift style buttons for user %s", callback.from_user.id)
    await callback.answer(text_for(lang,
                                   f"Обрав {label[0]} атмосферу 💛",
                                   f"Выбрал {label[1]} атмосферу 💛",
                                   f"Selected the {label[2]} atmosphere 💛"))


@router.callback_query(F.data == "start_wallpaper_flow")
@serialized_gift_step
async def start_wallpaper(callback: CallbackQuery, state: FSMContext, settings: Settings) -> None:
    from app.services.settings_service import product_available

    if not await product_available("gift", callback.from_user.id, getattr(callback.from_user, "username", None)):
        await callback.answer("Недоступно / Unavailable", show_alert=True)
        return
    if callback.message:
        await start_wallpaper_from_start(
            callback.message, state, settings,
            user_id=callback.from_user.id, lang=language_for(callback.from_user),
        )
    await callback.answer()


@router.callback_query(F.data == "gift_five_photos", WallpaperStates.waiting_for_photo)
@serialized_gift_step
async def start_five_photo_gift(callback: CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    await state.set_state(WallpaperStates.waiting_for_five_photos)
    await state.update_data(gift_upload_status_message_id=None)
    await callback.message.answer(text_for(
        data.get("lang", "uk"),
        "📷 <b>Крок 1/4 · Додайте фото</b>\nДо 7 фото — альбомом або по черзі. "
        "Після завантаження натисніть «Продовжити».",
        "📷 <b>Шаг 1/4 · Добавьте фото</b>\nДо 7 фото — альбомом или по одному. "
        "После загрузки нажмите «Продолжить».",
        "📷 <b>Step 1/4 · Add photos</b>\nUp to 7 photos in an album or separately. "
        "Tap Continue when ready.",
    ), reply_markup=finish_photos_keyboard(data.get("lang", "uk")))
    await callback.answer()


@router.callback_query(F.data == "gift_photos_done", WallpaperStates.waiting_for_five_photos)
async def finish_gift_photos(callback: CallbackQuery, state: FSMContext, settings: Settings,
                             session_factory: async_sessionmaker[AsyncSession]) -> None:
    user_id = callback.from_user.id
    async with get_user_lock(user_id):
        if await state.get_state() != WallpaperStates.waiting_for_five_photos.state:
            await callback.answer("Цей крок вже завершено / Этот шаг уже завершён.", show_alert=True)
            return
        count = len(upload_paths(settings, user_id))
        if not 1 <= count <= MAX_GIFT_PHOTOS:
            await callback.answer("Надішліть від 1 до 7 фото 💛")
            return
        data = await state.get_data()
        await state.update_data(gift_product=None, gift_upload_status_message_id=None)
        await state.set_state(WallpaperStates.waiting_for_product)
        if session_factory is not None:
            try:
                await store_gift_draft(
                    session_factory, user_id=user_id, product_choice=None,
                    goals=data.get("goals"), photo_paths=upload_paths(settings, user_id),
                    style=data.get("style", "dark"), language=data.get("lang", "uk"),
                    stage="product",
                )
            except Exception:
                logger.exception("Could not persist gift draft for %s", user_id)
        lang = data.get("lang", "uk")
        video_ready = await _video_format_available(settings, session_factory, user_id,
                                                    getattr(callback.from_user, "username", None))
        await callback.answer()
        response = await callback.message.answer(gift_format_prompt(lang, video_ready),
                                                 reply_markup=gift_product_keyboard(lang, video_ready=video_ready))
        await _remember_step_message(state, response)


@router.callback_query(F.data == "gift_back_to_photos")
@serialized_gift_step
async def gift_back_to_photos(
    callback: CallbackQuery, state: FSMContext, settings: Settings,
    session_factory: async_sessionmaker[AsyncSession] | None = None,
) -> None:
    if await state.get_state() != WallpaperStates.waiting_for_product.state:
        await callback.answer("Цей крок вже завершено. Скористайтеся /resume.", show_alert=True)
        return
    if not await _current_step_button(callback, state):
        return
    count = len(upload_paths(settings, callback.from_user.id))
    if not 1 <= count <= MAX_GIFT_PHOTOS:
        await callback.answer("Фото не знайдені. Почніть з /start.", show_alert=True)
        return
    await state.update_data(gift_step_message_id=None, gift_upload_status_message_id=None)
    await state.set_state(WallpaperStates.waiting_for_five_photos)
    data = await state.get_data()
    lang = data.get("lang", "uk")
    await _save_gift_progress(session_factory, settings, callback.from_user.id, data, "photos")
    await callback.answer()
    await callback.message.answer(
        gift_step_header(lang, 1) + text_for(
            lang,
            f"📷 Фото ({count}/7). Додайте фото або продовжуйте.",
            f"📷 Фото ({count}/7). Добавьте фото или нажмите «Далее».",
            f"📷 Photos ({count}/7). Add photos or tap Next.",
        ),
        reply_markup=finish_photos_keyboard(lang),
    )


@router.callback_query(F.data == "gift_back_to_product")
@serialized_gift_step
async def gift_back_to_product(
    callback: CallbackQuery, state: FSMContext,
    session_factory: async_sessionmaker[AsyncSession] | None = None,
    settings: Settings | None = None,
) -> None:
    settings = settings or get_settings()
    if await state.get_state() != WallpaperStates.waiting_for_goals.state:
        await callback.answer("Цей крок вже завершено. Скористайтеся /resume.", show_alert=True)
        return
    if not await _current_step_button(callback, state):
        return
    await state.update_data(gift_step_message_id=None, gift_quote_id=None)
    data = await state.get_data()
    lang = data.get("lang", "uk")
    await _save_gift_progress(session_factory, settings, callback.from_user.id, data, "product")
    await state.set_state(WallpaperStates.waiting_for_product)
    await callback.answer()
    video_ready = await _video_format_available(settings, session_factory, callback.from_user.id,
                                                getattr(callback.from_user, "username", None))
    response = await callback.message.answer(gift_format_prompt(lang, video_ready),
                                             reply_markup=gift_product_keyboard(lang, video_ready=video_ready))
    await _remember_step_message(state, response)


async def _gift_format_blocked(message, state, settings, factory, user_id, data, *, reason, video_ready):
    """Return to format selection without discarding photos, goals or style."""
    lang = data.get("lang", "uk")
    await state.update_data(gift_product=None, gift_quote_id=None, gift_step_message_id=None)
    await state.set_state(WallpaperStates.waiting_for_product)
    await _save_gift_progress(factory, settings, user_id, {**data, "gift_product": None}, "product")
    response = await message.answer(
        gift_step_header(lang, 2) + reason + "\n\n" + text_for(
            lang,
            "Фото, цілі та стиль збережено. Оберіть доступний формат. Оплату не запитуємо.",
            "Фото, цели и стиль сохранены. Выберите доступный формат. Оплату не запрашиваем.",
            "Your photos, wishes and style are saved. Choose an available format. No payment requested.",
        ), reply_markup=gift_product_keyboard(lang, video_ready=video_ready),
    )
    await _remember_step_message(state, response)


def _free_launch_video_message(lang):
    return text_for(lang, "🎬 Відеоісторії поки недоступні в безкоштовному запуску.",
                    "🎬 Видеоистории пока недоступны в бесплатном запуске.",
                    "🎬 Video stories are not yet available during the free launch.")


def _gift_price_message(lang, product):
    if product == "video":
        return text_for(lang, "🎬 Відеоісторія тимчасово недоступна: тариф не налаштовано.",
                        "🎬 Видеоистория временно недоступна: тариф не настроен.",
                        "🎬 Video story is temporarily unavailable: pricing is not configured.")
    return text_for(lang, "🖼️ Тариф колажу тимчасово не налаштовано.",
                    "🖼️ Тариф коллажа временно не настроен.",
                    "🖼️ Collage pricing is temporarily unavailable.")


@router.callback_query(F.data.startswith("gift_product:"))
@serialized_gift_step
async def select_gift_product(callback: CallbackQuery, state: FSMContext,
                              session_factory: async_sessionmaker[AsyncSession] | None = None,
                              settings: Settings | None = None) -> None:
    from app.services.settings_service import product_available

    product = (callback.data or "").removeprefix("gift_product:")
    if product not in {"collage", "video", "both"} or (
        await state.get_state()
    ) != WallpaperStates.waiting_for_product.state:
        await callback.answer("Почніть новий подарунок через /start 💛", show_alert=True)
        return
    if not await _current_step_button(callback, state):
        return
    data = await state.get_data()
    settings = settings or get_settings()
    lang = data.get("lang", "uk")
    if product in {"video", "both"}:
        if settings.public_free_generation_enabled:
            await callback.answer()
            await _gift_format_blocked(callback.message, state, settings, session_factory,
                                       callback.from_user.id, data,
                                       reason=_free_launch_video_message(lang), video_ready=False)
            return
        if not await product_available("video", callback.from_user.id, getattr(callback.from_user, "username", None)):
            await callback.answer()
            await _gift_format_blocked(callback.message, state, settings, session_factory,
                                       callback.from_user.id, data,
                                       reason=_gift_price_message(lang, "video"), video_ready=False)
            return
        try:
            await selected_gift_amounts(session_factory, settings, product)
        except GiftPriceUnavailable as exc:
            await callback.answer()
            await _gift_format_blocked(callback.message, state, settings, session_factory,
                                       callback.from_user.id, data,
                                       reason=_gift_price_message(lang, exc.product),
                                       video_ready=exc.product != "video")
            return
        except Exception:
            logger.warning("Could not check selected gift prices")
            await callback.answer(text_for(lang, "Не вдалося перевірити тариф. Спробуйте пізніше.",
                                           "Не удалось проверить тариф. Попробуйте позже.",
                                           "Could not verify pricing. Try again later."), show_alert=True)
            return
    await state.update_data(gift_quote_id=None, gift_step_message_id=None)
    await state.update_data(gift_product=product)
    await state.set_state(WallpaperStates.waiting_for_goals)
    if session_factory is not None:
        try:
            await store_gift_draft(
                session_factory, user_id=callback.from_user.id, product_choice=product,
                goals=data.get("goals"), photo_paths=upload_paths(settings, callback.from_user.id),
                style=data.get("style", "dark"), language=data.get("lang", "uk"),
                stage="goals",
            )
        except Exception:
            logger.exception("Could not persist selected gift product for %s", callback.from_user.id)
    await callback.answer()
    goals_saved = isinstance(data.get("goals"), list) and 5 <= len(data["goals"]) <= 9
    if goals_saved:
        response = await callback.message.answer(gift_step_header(lang, 3) + gift_format_label(lang, product) + text_for(
            data.get("lang", "uk"),
            "Цілі збережено. Оберіть стиль і натисніть «Далі». Або надішліть нові цілі.",
            "Цели сохранены. Выберите стиль и нажмите «Далее». Или пришлите новые цели.",
            "Wishes saved. Choose a style and tap Next, or send new wishes.",
        ), reply_markup=_saved_goals_keyboard(data.get("lang", "uk"), data.get("style", "dark"), product))
    else:
        response = await callback.message.answer(gift_step_header(lang, 3) + gift_format_label(lang, product) + text_for(
            data.get("lang", "uk"),
            "Надішліть 5–9 бажань одним повідомленням, кожне з нового рядка. Наприклад: подорож, будинок, здоров’я. Потім оберіть стиль.",
            "Пришлите 5–9 желаний одним сообщением, каждое с новой строки. Например: путешествие, дом, здоровье. Затем выберите стиль.",
            "Send 5–9 wishes in one message, one per line. For example: travel, a home, health. Then pick a style.",
        ), reply_markup=gift_keyboard(data.get("lang", "uk"), data.get("style", "dark")))
    await _remember_step_message(state, response)


@router.callback_query(F.data == "gift_photos_done")
async def finish_gift_photos_outside_upload(callback: CallbackQuery, state: FSMContext,
                                            settings: Settings) -> None:
    """Old inline buttons may outlive FSM state or a Railway restart."""
    count = len(upload_paths(settings, callback.from_user.id))
    lang = (await state.get_data()).get("lang") or language_for(callback.from_user)
    if count:
        await callback.message.answer(text_for(
            lang,
            f"Знайдено {count} фото. Для продовження після перезапуску надішліть /resume.",
            f"Найдено {count} фото. Продолжите сохранённый черновик.",
            f"Found {count} photos. Continue the saved draft.",
        ), reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(
            text=text_for(lang, "➡️ Продовжити чернетку", "➡️ Продолжить черновик", "➡️ Resume draft"),
            callback_data="gift_resume")]]))
    else:
        await callback.message.answer(text_for(
            lang,
            "Фото не знайдені. Почніть нову карту бажань через /start.",
            "Фотографии не найдены. Начните новую карту желаний через /start.",
            "No photos found. Start a new wish collage with /start.",
        ))
    await callback.answer()


@router.message(WallpaperStates.waiting_for_photo, F.photo | F.document)
async def collect_photo(message: Message, state: FSMContext, settings: Settings,
                        session_factory: async_sessionmaker[AsyncSession]) -> None:
    """One photo and an album share the same explicit completion button."""
    current = await state.get_state()
    if current == WallpaperStates.waiting_for_photo.state:
        await state.set_state(WallpaperStates.waiting_for_five_photos)
    elif current != WallpaperStates.waiting_for_five_photos.state:
        return
    await collect_five_photos(message, state, settings, session_factory)


@router.message(WallpaperStates.waiting_for_five_photos, F.photo | F.document)
async def collect_five_photos(message: Message, state: FSMContext, settings: Settings,
                              session_factory: async_sessionmaker[AsyncSession]) -> None:
    user_id = message.from_user.id
    async with get_user_lock(user_id):
        if await state.get_state() != WallpaperStates.waiting_for_five_photos.state:
            return
        data = await state.get_data()
        lang = data.get("lang", "uk")
        count = len(upload_paths(settings, user_id))
        if count >= MAX_GIFT_PHOTOS:
            return
        if message.document and not (message.document.mime_type or "").startswith("image/"):
            await message.answer(
                text_for(lang, "Надішліть зображення, будь ласка.", "Пришлите изображение, пожалуйста.",
                         "Please send an image."))
            return
        name = f"photo_{message.message_id}.jpg"
        destination = settings.uploads_dir / "wallpapers" / str(user_id) / name
        if destination.is_file():
            return
        photo = message.photo[-1] if message.photo else message.document
        if photo.file_size and photo.file_size > settings.max_upload_mb * 1024 * 1024:
            await message.answer(text_for(lang, "Фото завелике.", "Фото слишком большое.", "The photo is too large."))
            return
        source = await message.bot.get_file(photo.file_id)
        payload = BytesIO()
        await message.bot.download(source, destination=payload)
        if payload.tell() > settings.max_upload_mb * 1024 * 1024:
            await message.answer(text_for(lang, "Фото завелике.", "Фото слишком большое.", "The photo is too large."))
            return
        try:
            await asyncio.to_thread(save_photo, payload.getvalue(), destination)
        except (OSError, ValueError, UnidentifiedImageError, Image.DecompressionBombError):
            await message.answer(
                text_for(lang, "Фото не читається. Спробуйте інше.", "Фото не читается. Попробуйте другое.",
                         "I can't read that photo. Please try another."))
            return
        await state.update_data(render_job=None, blocked_input=False)
        if message.caption and not data.get("goals"):
            try:
                await state.update_data(goals=parse_five_goals(message.caption))
            except ValueError:
                pass
        await _save_gift_progress(session_factory, settings, user_id, await state.get_data(), "photos")
        status = photo_upload_status(lang, count + 1)
        previous_id = data.get("gift_upload_status_message_id")
        if type(previous_id) is int:
            try:
                await message.bot.edit_message_text(
                    chat_id=message.chat.id,
                    message_id=previous_id,
                    text=status,
                    reply_markup=finish_photos_keyboard(lang),
                )
                return
            except Exception:
                logger.info("Photo progress message could not be updated; sending a new one")
        response = await message.answer(
            status, reply_markup=finish_photos_keyboard(lang),
        )
        response_id = getattr(response, "message_id", None)
        if type(response_id) is int:
            await state.update_data(gift_upload_status_message_id=response_id)


@router.message(WallpaperStates.waiting_for_product)
async def waiting_for_product_notice(message: Message, state: FSMContext, settings: Settings,
                                     session_factory: async_sessionmaker[AsyncSession]) -> None:
    lang = (await state.get_data()).get("lang", "uk")
    video_ready = await _video_format_available(settings, session_factory, message.from_user.id,
                                                getattr(message.from_user, "username", None))
    response = await message.answer(gift_format_prompt(lang, video_ready),
                                    reply_markup=gift_product_keyboard(lang, video_ready=video_ready))
    await _remember_step_message(state, response)


@router.message(WallpaperStates.waiting_for_five_photos)
async def waiting_for_five_notice(message: Message, state: FSMContext, settings: Settings) -> None:
    lang = (await state.get_data()).get("lang", "uk")
    count = len(upload_paths(settings, message.from_user.id))
    await message.answer(photo_upload_status(lang, count), reply_markup=finish_photos_keyboard(lang)
                         if count else gift_photo_start_keyboard(lang))


@router.message(WallpaperStates.waiting_for_photo, F.text)
async def goals_before_photo(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    try:
        goals = parse_five_goals(message.text or "")
    except ValueError:
        await message.answer(text_for(data.get("lang", "uk"),
                                      "Напишіть від 5 до 9 цілей, кожну з нового рядка, або спочатку надішліть фото 💛",
                                      "Напишите от 5 до 9 целей, каждую с новой строки, либо сначала пришлите фото 💛",
                                      "Send 5 to 9 goals, one per line, or send the photo first 💛"))
        return
    if data.get("goals") != goals:
        await state.update_data(render_job=None, blocked_input=False)
    await state.update_data(goals=goals)
    await message.answer(text_for(
        data.get("lang", "uk"), "Дякую, усі від 5 до 9 цілей зберіг 💛 Тепер надішліть фото.",
        "Спасибо, все от 5 до 9 целей сохранил 💛 Теперь пришлите фото.",
        "I have your 5 to 9 goals 💛 Now send the photo.",
    ))


@router.message(WallpaperStates.waiting_for_goals, F.text)
@serialized_gift_step
async def collect_goals(message: Message, state: FSMContext, settings: Settings,
                        session_factory: async_sessionmaker[AsyncSession]) -> None:
    if await state.get_state() != WallpaperStates.waiting_for_goals.state:
        return
    data = await state.get_data()
    try:
        goals = parse_five_goals(message.text or "")
    except ValueError:
        response = await message.answer(text_for(data.get("lang", "uk"),
                                      "Потрібні саме від 5 до 9 цілей: кожна з нового рядка. Спробуйте ще раз 💛",
                                      "Нужны именно от 5 до 9 целей: каждая с новой строки. Попробуйте ещё раз 💛",
                                      "Please send exactly 5 to 9 goals, one per line 💛"),
                             reply_markup=(_saved_goals_keyboard(data.get("lang", "uk"), data.get("style", "dark"),
                                                               data.get("gift_product"))
                                           if 5 <= len(data.get("goals") or []) <= 9 else
                                           gift_keyboard(data.get("lang", "uk"), data.get("style", "dark"))))
        await _remember_step_message(state, response)
        return
    lang = data.get("lang", "uk")
    if data.get("blocked_input") and data.get("goals") == goals:
        await message.answer(text_for(
            lang, "Ці фото й цілі вже не пройшли перевірку. Оберіть інше фото або уточніть цілі 💛",
            "Эти фото и цели уже не прошли проверку. Выберите другое фото или уточните цели 💛",
            "These photos and goals were already declined. Choose another photo or revise the goals 💛",
        ), reply_markup=safety_recovery_keyboard(lang, len(upload_paths(settings, message.from_user.id))))
        return
    if data.get("goals") != goals:
        await state.update_data(render_job=None, blocked_input=False, gift_quote_id=None)
    await state.update_data(goals=goals)
    updated = {**data, "goals": goals}
    await _save_gift_progress(session_factory, settings, message.from_user.id, updated, "ready")
    response = await message.answer(
        gift_step_header(lang, 3) + gift_format_label(lang, data.get("gift_product")) + text_for(
            lang,
            f"✅ Збережено цілей: {len(goals)}. Оберіть стиль та натисніть «Далі».",
            f"✅ Сохранено целей: {len(goals)}. Выберите стиль и нажмите «Далее».",
            f"✅ Saved {len(goals)} wishes. Select a style and tap Next.",
        ), reply_markup=_saved_goals_keyboard(lang, data.get("style", "dark"), data.get("gift_product")),
    )
    await _remember_step_message(state, response)


@router.callback_query(F.message.chat.type == "private", F.data == "gift_continue_goals")
async def continue_gift_goals(callback: CallbackQuery, state: FSMContext, settings: Settings,
                              session_factory: async_sessionmaker[AsyncSession]) -> None:
    from app.services.settings_service import product_available

    user = callback.from_user
    if not await product_available("gift", user.id, getattr(user, "username", None)):
        await callback.answer("Недоступно / Unavailable", show_alert=True)
        return
    if get_user_lock(user.id).locked():
        await callback.answer("Подарок уже в работе.")
        return
    async with get_user_lock(user.id):
        data = await state.get_data()
        goals = data.get("goals") or []
        if (
            await state.get_state() != WallpaperStates.waiting_for_goals.state
            or not 5 <= len(goals) <= 9 or not upload_paths(settings, user.id)
        ):
            await callback.answer("Скористайтеся /resume / Open /resume", show_alert=True)
            return
        if data.get("gift_product") in {"video", "both"} and not await product_available(
            "video", user.id, getattr(user, "username", None),
        ):
            await callback.answer()
            await _gift_format_blocked(callback.message, state, settings, session_factory, user.id, data,
                                       reason=_gift_price_message(data.get("lang", "uk"), "video"),
                                       video_ready=False)
            return
        if not await _current_step_button(callback, state):
            return
        await callback.answer()
        await state.update_data(gift_step_message_id=None)
        # The message with the button belongs to the bot; the callback user
        # owns the draft and is the identity used by the existing order flow.
        message = callback.message.model_copy(update={"from_user": user})
        await _accept_gift_goals(message, state, settings, session_factory, data, goals)


async def _accept_gift_goals(message, state, settings, session_factory, data, goals) -> None:
    if data.get("blocked_input") and data.get("goals") == goals:
        await message.answer(text_for(data.get("lang", "uk"),
                                      "Ці фото й цілі вже не пройшли перевірку. Оберіть інше фото або уточніть цілі 💛",
                                      "Эти фото и цели уже не прошли проверку. Выберите другое фото или уточните цели 💛",
                                      "These photos and goals were already declined. Choose another photo or revise the goals 💛"),
                             reply_markup=safety_recovery_keyboard(data.get("lang", "uk"),
                                                                   len(upload_paths(settings, message.from_user.id))))
        return
    if data.get("goals") != goals:
        await state.update_data(render_job=None, blocked_input=False)
    await state.update_data(goals=goals)
    if session_factory is not None and data.get("gift_product") in {"collage", "video", "both"}:
        try:
            await store_gift_draft(
                session_factory, user_id=message.from_user.id,
                product_choice=data["gift_product"], goals=goals,
                photo_paths=upload_paths(settings, message.from_user.id),
                style=data.get("style", "dark"), language=data.get("lang", "uk"),
                stage="ready",
            )
        except Exception:
            logger.exception("Could not persist gift goals for %s", message.from_user.id)
    free_launch = settings.public_free_generation_enabled
    if free_launch and data.get("gift_product") in {"video", "both"}:
        await _gift_format_blocked(message, state, settings, session_factory, message.from_user.id,
                                   {**data, "goals": goals}, reason=_free_launch_video_message(data.get("lang", "uk")),
                                   video_ready=False)
        return
    if data.get("gift_product") in {"video", "both"} or (
        not free_launch and settings.gift_unified_checkout_enabled and data.get("gift_product") == "collage"
    ):
        lang = data.get("lang", "uk")
        if data.get("gift_product") in {"video", "both"}:
            from app.services.settings_service import product_available

            if not await product_available("video", message.from_user.id, getattr(message.from_user, "username", None)):
                await _gift_format_blocked(message, state, settings, session_factory, message.from_user.id,
                                           {**data, "goals": goals}, reason=_gift_price_message(lang, "video"),
                                           video_ready=False)
                return
        if session_factory is None:
            await message.answer(text_for(
                lang,
                "Замовлення не вдалося зберегти. Спробуйте пізніше.",
                "Не удалось сохранить заказ. Попробуйте позже.",
                "Could not save the order. Please try again later.",
            ), reply_markup=_saved_goals_keyboard(lang, data.get("style", "dark"), data.get("gift_product")))
            return
        try:
            quote = await create_gift_quote(
                session_factory, settings=settings, user_id=message.from_user.id,
                choice=data["gift_product"], goals=goals,
                photo_paths=upload_paths(settings, message.from_user.id),
                style=data.get("style", "dark"),
            )
        except GiftPriceUnavailable as exc:
            await _gift_format_blocked(message, state, settings, session_factory, message.from_user.id,
                                       {**data, "goals": goals}, reason=_gift_price_message(lang, exc.product),
                                       video_ready=exc.product != "video")
            return
        except ValueError:
            await message.answer(text_for(
                lang,
                "Не вдалося перевірити дані замовлення. Фото й цілі збережені, оплату не запитуємо.",
                "Не удалось проверить данные заказа. Фото и цели сохранены, оплату не запрашиваем.",
                "Could not validate the order. Photos and wishes are saved; no payment requested.",
            ), reply_markup=_saved_goals_keyboard(lang, data.get("style", "dark"), data.get("gift_product")))
            return
        except Exception:
            logger.exception("Could not quote gift purchase for %s", message.from_user.id)
            await message.answer(text_for(
                lang,
                "Не вдалося зберегти розрахунок замовлення. Оплату не запитуємо.",
                "Не удалось сохранить расчёт заказа. Оплату не запрашиваем.",
                "Could not save the order quote. No payment will be requested.",
            ), reply_markup=_saved_goals_keyboard(lang, data.get("style", "dark"), data.get("gift_product")))
            return
        await state.update_data(gift_quote_id=quote.id)
        summary = (
            f"Коллаж: {quote.collage_amount:.2f} UAH; "
            f"Видео: {quote.video_amount:.2f} UAH; "
            f"Итого: {quote.total_amount:.2f} UAH."
        )
        if settings.gift_unified_checkout_enabled:
            await state.set_state(WallpaperStates.waiting_for_confirmation)
            await message.answer(
                gift_review_text(
                    lang, quote,
                    photo_count=len(upload_paths(settings, message.from_user.id)),
                ),
                parse_mode="HTML",
                reply_markup=gift_review_keyboard(lang),
            )
            return
        await message.answer(text_for(
            lang,
            f"🎬 Розрахунок № {quote.id[:8]} збережено. {summary} "
            "Оплата зараз недоступна. Кошти не списані.",
            f"🎬 Расчёт № {quote.id[:8]} сохранён. {summary} "
            "Оплата сейчас недоступна. Деньги не списаны.",
            f"🎬 Quote #{quote.id[:8]} saved. {summary} "
            "Payment is not currently available. No charge has been made.",
        ))
        return
    await state.set_state(WallpaperStates.generating)
    await generate_wallpapers(message, state, settings, session_factory)


@router.callback_query(F.data == "gift_review_change_product")
@serialized_gift_step
async def change_gift_product_from_review(callback: CallbackQuery, state: FSMContext) -> None:
    """Requote on the next review; never reuse a quote for a different product."""
    if await state.get_state() != WallpaperStates.waiting_for_confirmation.state:
        await callback.answer("Цей крок застарів. Скористайтеся /resume.", show_alert=True)
        return
    data = await state.get_data()
    lang = data.get("lang", "uk")
    await state.update_data(gift_quote_id=None)
    await state.set_state(WallpaperStates.waiting_for_product)
    await callback.answer()
    await callback.message.answer(
        text_for(
            lang,
            "🎁 <b>Крок 2/4 · Формат</b>\nЗмініть результат. Фото та цілі збережено. Вартість буде перераховано.",
            "🎁 <b>Шаг 2/4 · Формат</b>\nИзмените результат. Фото и цели сохранены. Стоимость будет пересчитана.",
            "🎁 <b>Step 2/4 · Format</b>\nChange your deliverable. Photos and goals are saved. Price will be recalculated.",
        ),
        reply_markup=gift_product_keyboard(lang, data.get("gift_product")),
    )


@router.callback_query(F.data == "gift_review_edit")
@serialized_gift_step
async def edit_gift_review(callback: CallbackQuery, state: FSMContext) -> None:
    if await state.get_state() != WallpaperStates.waiting_for_confirmation.state:
        await callback.answer("Цей крок застарів. Скористайтеся /resume.", show_alert=True)
        return
    data = await state.get_data()
    lang = data.get("lang", "uk")
    await state.update_data(gift_quote_id=None)
    await state.set_state(WallpaperStates.waiting_for_goals)
    await callback.answer()
    ready = 5 <= len(data.get("goals") or []) <= 9
    response = await callback.message.answer(
        gift_format_label(lang, data.get("gift_product")) + text_for(
            lang, "✍️ Крок 3/4 · Цілі та стиль. Змініть стиль або надішліть нові цілі.",
            "✍️ Шаг 3/4 · Цели и стиль. Измените стиль или пришлите новые цели.",
            "✍️ Step 3/4 · Goals and style. Change style or send new wishes.",
        ), reply_markup=(_saved_goals_keyboard(lang, data.get("style", "dark"), data.get("gift_product"))
                         if ready else gift_keyboard(lang, data.get("style", "dark"))))
    await _remember_step_message(state, response)


@router.callback_query(F.data == "gift_review_confirm")
@serialized_gift_step
async def confirm_gift_review(
    callback: CallbackQuery,
    state: FSMContext,
    settings: Settings,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    if (
        await state.get_state() != WallpaperStates.waiting_for_confirmation.state
        or not settings.gift_unified_checkout_enabled
        or settings.public_free_generation_enabled
    ):
        await callback.answer("Цей крок вже неактивний.", show_alert=True)
        return
    data = await state.get_data()
    lang = data.get("lang", "uk")
    purchase_id = data.get("gift_quote_id")
    if not purchase_id:
        await callback.answer("Замовлення не знайдено. Надішліть цілі повторно.", show_alert=True)
        return
    try:
        require_gift_storage(
            settings.storage_root,
            operator_verified=settings.gift_persistent_storage_verified,
        )
    except GiftStorageUnavailable:
        logger.exception("Gift checkout blocked: persistent storage preflight failed")
        await callback.answer(
            "Оплата тимчасово недоступна: сховище файлів не підтверджено.",
            show_alert=True,
        )
        return
    service = WayForPayService(settings)
    if not service.ready:
        await callback.answer("Оплата тимчасово недоступна.", show_alert=True)
        return
    try:
        async with session_factory() as session:
            quote = await session.get(GiftPurchase, purchase_id)
            if (
                quote is None or quote.telegram_user_id != callback.from_user.id
                or quote.status != "quoted"
                or quote.product_choice != data.get("gift_product")
                or quote.visual_style != data.get("style", "dark")
                or quote.goals != data.get("goals")
            ):
                await callback.answer("Дані змінилися. Повторіть крок замовлення.", show_alert=True)
                return
            _, checkout_url = await service.create_checkout(
                session, telegram_user_id=callback.from_user.id,
                product="gift_purchase", reference_id=quote.id,
                description=f"Food Porn gift {quote.product_choice} #{quote.id[:8]}",
                amount_override=quote.total_amount,
            )
    except Exception:
        logger.exception("Could not create checkout for reviewed gift %s", purchase_id)
        await callback.answer("Оплата тимчасово недоступна.", show_alert=True)
        return
    await callback.answer()
    await callback.message.answer(text_for(
        lang,
        f"💳 <b>Оплата замовлення № {quote.id[:8]}</b>\n"
        f"До сплати: {quote.total_amount:.2f} UAH. Оплачуйте лише один раз.",
        f"💳 <b>Оплата заказа № {quote.id[:8]}</b>\n"
        f"К оплате: {quote.total_amount:.2f} UAH. Оплачивайте только один раз.",
        f"💳 <b>Pay for order #{quote.id[:8]}</b>\n"
        f"Total: {quote.total_amount:.2f} UAH. Pay only once.",
    ), reply_markup=InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text=text_for(lang, "💳 Перейти до оплати", "💳 Перейти к оплате", "💳 Open checkout"),
            url=checkout_url,
        )],
        [InlineKeyboardButton(
            text=text_for(lang, "🔄 Перевірити оплату", "🔄 Проверить оплату", "🔄 Check payment"),
            callback_data=f"gift_purchase_status:{quote.id}",
        )],
    ]))


@router.callback_query(F.data.startswith("gift_purchase_status:"))
async def verify_gift_purchase_callback(
    callback: CallbackQuery,
    settings: Settings,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    purchase_id = (callback.data or "").removeprefix("gift_purchase_status:")
    if not re.fullmatch(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}", purchase_id):
        await callback.answer("Некоректний номер замовлення.", show_alert=True)
        return
    async with session_factory() as session:
        purchase = await session.get(GiftPurchase, purchase_id)
        if purchase is None or purchase.telegram_user_id != callback.from_user.id:
            await callback.answer("Замовлення не знайдено.", show_alert=True)
            return
        paid = await session.get(GiftPaymentReceipt, purchase_id) is not None
        attempt = await WayForPayPaymentRepository(session).latest_for_product(
            "gift_purchase", purchase_id, callback.from_user.id,
        )
        if attempt is not None and attempt.test_mode:
            await callback.answer(
                "Тестову оплату збережено. Платний рендер вимкнено.",
                show_alert=True,
            )
            return
        if not paid:
            if attempt is None:
                await callback.answer("Оплату ще не знайдено.", show_alert=True)
                return
            service = WayForPayService(settings)
            try:
                verified_payload = await service.check_status(attempt)
                paid = await apply_verified_payment(session, attempt, verified_payload)
            except Exception:
                logger.exception("Could not verify gift purchase %s", purchase_id)
                await callback.answer("Платіж ще не підтверджено.", show_alert=True)
                return
    if not paid:
        await callback.answer("Платіж ще не підтверджено.", show_alert=True)
        return
    await callback.answer("Оплату підтверджено 💛")
    try:
        await process_paid_gift_purchase(session_factory, settings, purchase_id)
        await deliver_paid_gift(session_factory, callback.bot, purchase_id)
    except GiftFulfillmentBusy:
        await callback.message.answer(
            "✨ Відео або колаж вже створюється. Перевірте статус трохи пізніше."
        )
    except Exception:
        logger.exception("Could not resume paid gift %s", purchase_id)
        await callback.message.answer(
            "Оплату отримано, але видача затримується. "
            "Скористайтеся /paysupport та вкажіть номер замовлення."
        )


@router.message(WallpaperStates.waiting_for_goals)
async def waiting_for_goals_notice(message: Message, state: FSMContext) -> None:
    await message.answer(text_for((await state.get_data()).get("lang", "uk"),
                                  "Фото вже є 💛 Надішліть від 5 до 9 цілей текстом.",
                                  "Фото уже есть 💛 Пришлите от 5 до 9 целей текстом.",
                                  "I have your photos 💛 Please send the 5 to 9 goals as text."))


@router.message(WallpaperStates.generating)
async def processing_notice(message: Message) -> None:
    await message.answer("✨ Я вже працюю над подарунком. Зачекайте трохи, будь ласка.")


def prepare_share_photo(mobile: Path) -> Path:
    """Telegram-ready copy that recipients can view in chat without opening a file."""
    shared = mobile.with_name("share.jpg")
    with Image.open(mobile) as original:
        original.convert("RGB").save(shared, "JPEG", quality=90, optimize=True)
    return shared


async def _send_full(message: Message, mobile: Path, desktop: Path, lang: str = "uk") -> None:
    shared = await asyncio.to_thread(prepare_share_photo, mobile)
    await message.answer_photo(FSInputFile(str(shared)), caption=text_for(
        lang, "Готово 💛 Перешліть це фото близькій людині — нехай усміхнеться.",
        "Готово 💛 Перешлите это фото близкому человеку — пусть улыбнётся.",
        "All set 💛 Forward this picture to make someone smile.",
    ))
    await message.answer_document(FSInputFile(str(mobile)), caption=text_for(
        lang, "Подарунок для телефону · 1080×1920 💛",
        "Подарок для телефона · 1080×1920 💛", "Gift for a phone · 1080×1920 💛",
    ))
    await message.answer_document(FSInputFile(str(desktop)), caption=text_for(
        lang, "Подарунок для комп’ютера · 1920×1080 💛",
        "Подарок для компьютера · 1920×1080 💛", "Gift for a computer · 1920×1080 💛",
    ))


async def generate_wallpapers(message: Message, state: FSMContext, settings: Settings,
                              session_factory: async_sessionmaker[AsyncSession]) -> None:
    data = await state.get_data()
    if data.get("gift_product") in {"video", "both"}:
        raise RuntimeError("Video or bundle selection cannot use collage-only checkout")
    selected = data.get("lang_selected", False)
    photos = upload_paths(settings, message.from_user.id)
    goals = data.get("goals")
    if not 1 <= len(photos) <= MAX_GIFT_PHOTOS:
        await state.set_state(WallpaperStates.waiting_for_photo)
        await message.answer("Не знайшов фотографію. Надішліть її ще раз, будь ласка.")
        return
    if not goals or not 5 <= len(goals) <= 9:
        await state.set_state(WallpaperStates.waiting_for_goals)
        await message.answer(text_for(data.get("lang", "uk"),
                                      "Ще потрібно від 5 до 9 ваших цілей, по одній на рядок 💛",
                                      "Ещё нужны от 5 до 9 ваших целей, по одной на строку 💛",
                                      "I still need your 5 to 9 goals, one per line 💛"))
        return
    lang = data.get("lang", "uk")
    free_access = await has_free_customer_access(
        message.from_user.id, getattr(message.from_user, "username", None), settings, session_factory)
    if not free_access and settings.gift_price_stars < 1:
        await state.set_state(WallpaperStates.waiting_for_goals)
        await message.answer(text_for(lang,
                                      "Оплата недоступна, а для цього акаунта безкоштовний доступ не налаштовано. Фото й цілі збережено 💛",
                                      "Оплата недоступна, а для этого аккаунта бесплатный доступ не настроен. Фото и цели сохранены 💛",
                                      "Payment is unavailable and this account has no free access. Your photos and goals are saved 💛"))
        return
    notice = await message.answer(gift_step_header(lang, 4) + text_for(
        lang, "✨ Створюю колаж за вашими бажаннями. Це займе кілька хвилин. Повторно натискати кнопки не потрібно.",
        "✨ Создаю коллаж по вашим желаниям. Это займёт несколько минут. Повторно нажимать кнопки не нужно.",
        "✨ Creating your collage. This may take a few minutes. No need to tap again.",
    ), reply_markup=ReplyKeyboardRemove())
    try:
        job = data.get("render_job")
        style = data.get("style", "dark")
        if style not in {"dark", "light", "color"}:
            style = "dark"
        if not isinstance(job, dict) or job.get("goals") != goals or job.get("style") != style or not re.fullmatch(
                r"[0-9a-f]{32}", str(job.get("id", ""))):
            job_id = uuid.uuid4().hex
            planner = GoalScenePlanner(settings)
            if hasattr(planner, "set_tracking_context"):
                planner.set_tracking_context(user_id=message.from_user.id, order_id=job_id)
            plan = await planner.plan(photos=photos, goals=goals, lang=lang)
            job = {
                "id": job_id, "goals": list(goals), "style": style,
                "assignments": list(plan.assignments), "scenes": list(plan.scenes),
                "plan_cost_usd": str(plan.ai_cost_usd),
            }
            await state.update_data(render_job=job)
        ai_concept_cost = Decimal(job["plan_cost_usd"])
        render_dir = settings.generated_dir / "wallpapers" / str(message.from_user.id) / job["id"]
        archived_sources = await asyncio.to_thread(archive_source_photos, photos, render_dir)
        renderer = ReplicateVisionBoardRenderer(
            output_dir=render_dir, model=settings.wallpaper_image_model,
            quality=settings.wallpaper_image_quality)
        if hasattr(renderer, "set_tracking_context"):
            renderer.set_tracking_context(user_id=message.from_user.id, order_id=job["id"])
        formats = await renderer.generate_goal_story(
            user_id=message.from_user.id, photo_paths=photos, goals=goals,
            assignments=job["assignments"], scenes=job["scenes"], style=style,
        )
        mobile, desktop = formats["mobile"], formats["desktop"]
        raw_mobile = formats.get("raw_mobile", mobile)
        raw_desktop = formats.get("raw_desktop", desktop)
        preview = await asyncio.to_thread(make_preview, mobile)
        for photo in photos:
            try:
                photo.unlink(missing_ok=True)
            except OSError:
                logger.warning("Could not remove uploaded photo for user %s", message.from_user.id)
    except ImageSafetyError as exc:
        logger.warning("Image check blocked stage %s at %s for user %s; categories=%s request_id=%s",
                       exc.scene_number, exc.stage, message.from_user.id,
                       getattr(exc, "categories", ()), getattr(exc, "request_id", None))
        await state.set_state(WallpaperStates.waiting_for_goals)
        if exc.stage == "output":
            await message.answer(text_for(lang,
                                          "Один із сюжетів не пройшов перевірку зображення. Готові сцени збережені; натисніть «Далі», щоб продовжити, або почніть з /start з іншими фото 💛",
                                          "Один из сюжетов не прошёл проверку изображения. Готовые сцены сохранены; нажмите «Далее», чтобы продолжить, или начните с /start с другими фото 💛",
                                          "One scene did not pass the image check. Finished scenes are saved. Tap Next to retry, or use /start with different photos 💛"),
                reply_markup=_saved_goals_keyboard(lang, style, data.get("gift_product")))
        else:
            await state.update_data(blocked_input=True)
            await message.answer(text_for(lang,
                                          "Сервіс відхилив вхідне фото або формулювання. Ваші цілі й стиль збережено. Оберіть інше фото чи уточніть цілі 💛",
                                          "Сервис отклонил входное фото или формулировку. Ваши цели и стиль сохранены. Выберите другое фото или уточните цели 💛",
                                          "The service declined an input photo or wording. Your 5 to 9 goals and style are saved. Choose another photo or revise the goals 💛"),
                                 reply_markup=safety_recovery_keyboard(lang, len(photos)))
        return
    except Exception as exc:
        logger.exception("Wallpaper rendering failed for user %s", message.from_user.id)
        await report_terminal_ai("gift", ai_failure_reason(exc))
        await state.set_state(WallpaperStates.waiting_for_goals)
        await message.answer(text_for(lang,
                                      "Вибачте, не вдалося завершити візуалізацію. Фото й цілі збережено; натисніть «Далі» трохи пізніше або /start, щоб почати заново.",
                                      "Простите, не удалось закончить визуализацию. Фото и цели сохранены; нажмите «Далее» немного позже или /start, чтобы начать заново.",
                                      "Sorry, I couldn't finish it. Your photos and wishes are saved; tap Next to retry, or use /start to begin again.",
                                      ), reply_markup=_saved_goals_keyboard(lang, data.get("style", "dark"), data.get("gift_product")))
        return
    finally:
        try:
            await notice.delete()
        except Exception:
            logger.debug("Progress message could not be deleted for user %s", message.from_user.id)

    if not settings.public_free_generation_enabled:
        await message.answer_photo(FSInputFile(str(preview)), caption=text_for(
            lang, "Ваш подарунок готовий 💛 Можна зберегти заставку без напису PREVIEW.",
            "Ваш подарок готов 💛 Можно сохранить заставку без надписи PREVIEW.",
            "Your gift is ready 💛 You can save the artwork without the PREVIEW mark.",
        ))
    if free_access:
        order = None
        if session_factory is not None:
            async with session_factory() as session:
                repository = WallpaperOrderRepository(session)
                order = await repository.create(
                    telegram_user_id=message.from_user.id,
                    amount=Decimal("0"),
                    mobile_path=str(mobile),
                    desktop_path=str(desktop),
                    stars_amount=0,
                    goals=list(goals),
                    scene_prompts=list(job["scenes"]),
                    scene_assignments=list(job["assignments"]),
                    source_photo_paths=archived_sources,
                    visual_style=style,
                    raw_mobile_path=str(raw_mobile),
                    raw_desktop_path=str(raw_desktop),
                )
                provider = "free" if settings.public_free_generation_enabled else "vip_bypass"
                prefix = "FREE_JOB" if settings.public_free_generation_enabled else "VIP_JOB"
                await repository.mark_paid(order, f"{prefix}_{job['id']}", provider)
        await _send_full(message, mobile, desktop, lang)
        if not settings.public_free_generation_enabled:
            await message.answer(
                text_for(
                    lang,
                    "🎬 Хочете оживити цей колаж? Створіть окрему відеоісторію у Scene Studio.",
                    "🎬 Хотите оживить этот коллаж? Создайте отдельную видеоисторию в Scene Studio.",
                    "🎬 Bring this collage to life with a separate video story in Scene Studio.",
                ),
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                    InlineKeyboardButton(
                        text=text_for(lang, "🎬 Створити відеоісторію", "🎬 Создать видеоисторию",
                                      "🎬 Create video story"),
                        callback_data="gift_video_plans",
                    )
                ]]),
            )
            if settings.portmone_test_mode:
                await send_portmone_sandbox_offer(
                    bot=message.bot,
                    settings=settings,
                    session_factory=session_factory,
                    telegram_user_id=message.from_user.id,
                    product="wallpaper",
                    reference_id=str(order.id if order else job["id"]),
                    language=lang,
                )
            wayforpay = WayForPayService(settings)
            if wayforpay.ready:
                try:
                    async with session_factory() as session:
                        attempt, checkout_url = await wayforpay.create_checkout(
                            session,
                            telegram_user_id=message.from_user.id,
                            product="wallpaper",
                            reference_id=str(order.id if order else job["id"]),
                            description=f"Food Porn digital gift #{job['id']}",
                            grants_entitlement=False,
                        )
                    await message.answer(
                        text_for(
                            lang,
                            "🧪 Тестова оплата WayForPay для VIP. Подарунок вже відкритий.",
                            "🧪 Тестовая оплата WayForPay для VIP. Подарок уже открыт.",
                            "🧪 VIP WayForPay test. Your gift is already unlocked.",
                        ),
                        reply_markup=add_wayforpay_option(
                            None,
                            product="wallpaper",
                            reference_id=int(attempt.reference_id) if attempt.reference_id.isdigit() else attempt.id,
                            payment_id=attempt.id,
                            checkout_url=checkout_url,
                            amount=f"{attempt.amount:.2f}",
                            language=lang,
                            test_mode=attempt.test_mode,
                        ),
                    )
                except Exception:
                    logger.exception("Could not create VIP WayForPay gift checkout")
        await state.clear()
        await state.update_data(ui_lang=lang, lang_selected=selected)
        return

    try:
        ai_cost = ai_concept_cost + renderer.total_cost_usd
        price = checkout_price_uah(ai_cost, settings.usd_exchange_rate)
    except ValueError:
        logger.exception("Cannot determine actual API cost for gift")
        await message.answer("Не вдалося розрахувати вартість за фактичними токенами. Оплату не запитуємо.")
        await state.clear()
        await state.update_data(ui_lang=lang, lang_selected=selected)
        return
    async with session_factory() as session:
        order = await WallpaperOrderRepository(session).create(
            telegram_user_id=message.from_user.id, amount=price,
            mobile_path=str(mobile), desktop_path=str(desktop),
            stars_amount=settings.gift_price_stars,
            goals=list(goals),
            scene_prompts=list(job["scenes"]),
            scene_assignments=list(job["assignments"]),
            source_photo_paths=archived_sources,
            visual_style=style,
            raw_mobile_path=str(raw_mobile),
            raw_desktop_path=str(raw_desktop),
        )
    await attribute_collage_for_payment(session_factory, order, settings)
    buttons = None
    if order.stars_amount:
        try:
            url = await create_invoice(message.bot, OrderRef(
                "wallpaper", order.id, message.from_user.id, order.stars_amount))
            buttons = InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text=text_for(lang, f"⭐ Отримати подарунок · {order.stars_amount} Stars",
                                                    f"⭐ Получить подарок · {order.stars_amount} Stars",
                                                    f"⭐ Get the gift · {order.stars_amount} Stars"), url=url)],
                [InlineKeyboardButton(text=text_for(lang, "🔄 Перевірити оплату", "🔄 Проверить оплату", "🔄 Check payment"),
                                      callback_data=f"check_pay_{order.id}")],
            ])
        except Exception:
            logger.exception("Could not create wallpaper Stars invoice %s", order.id)
    wayforpay = WayForPayService(settings)
    wayforpay_amount = None
    if wayforpay.ready:
        try:
            async with session_factory() as session:
                attempt, checkout_url = await wayforpay.create_checkout(
                    session,
                    telegram_user_id=message.from_user.id,
                    product="wallpaper",
                    reference_id=order.id,
                    description=f"Food Porn digital gift #{order.id}",
                )
            wayforpay_amount = attempt.amount
            buttons = add_wayforpay_option(
                buttons,
                product="wallpaper",
                reference_id=order.id,
                payment_id=attempt.id,
                checkout_url=checkout_url,
                amount=f"{attempt.amount:.2f}",
                language=lang,
                test_mode=attempt.test_mode,
            )
        except Exception:
            logger.exception("Could not create WayForPay gift checkout %s", order.id)
    if buttons is None:
        await message.answer("Оплата тимчасово недоступна. Колаж збережено; спробуйте пізніше.")
        return
    await message.answer(text_for(
        lang,
        f"Повний цифровий подарунок: {f'{wayforpay_amount:.2f} UAH' if wayforpay_amount is not None else f'{order.stars_amount} Stars'}. 💛",
        f"Полный цифровой подарок: {f'{wayforpay_amount:.2f} UAH' if wayforpay_amount is not None else f'{order.stars_amount} Stars'}. 💛",
        f"Complete digital gift: {f'{wayforpay_amount:.2f} UAH' if wayforpay_amount is not None else f'{order.stars_amount} Stars'}. 💛",
    ), reply_markup=buttons, parse_mode="HTML")
    await message.answer(
        text_for(
            lang,
            "🎬 Після підтвердження оплати ви зможете створити окрему відеоісторію.",
            "🎬 После подтверждения оплаты вы сможете создать отдельную видеоисторию.",
            "🎬 After payment confirmation, you can create a separate video story.",
        ),
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(
                text=text_for(lang, "🎬 Відеоісторія", "🎬 Видеоистория", "🎬 Video story"),
                callback_data="gift_video_plans",
            )
        ]]),
    )
    await state.clear()
    await state.update_data(ui_lang=lang, lang_selected=selected)


@router.callback_query(F.message.chat.type == "private", F.data.startswith("check_pay_"))
async def verify_wallpaper_payment(callback: CallbackQuery, settings: Settings,
                                   session_factory: async_sessionmaker[AsyncSession],
                                   state: FSMContext) -> None:
    lang = (await state.get_data()).get("ui_lang") or language_for(callback.from_user)
    try:
        order_id = int((callback.data or "").removeprefix("check_pay_"))
    except ValueError:
        await callback.answer("Некоректний номер замовлення.", show_alert=True)
        return
    async with session_factory() as session:
        repo = WallpaperOrderRepository(session)
        order = await repo.get_for_user(order_id, callback.from_user.id)
        if order is None:
            await callback.answer("Замовлення не знайдено.", show_alert=True)
            return
        if not order.paid:
            if getattr(order, "stars_amount", None):
                await callback.answer("Оплата Stars ещё обрабатывается Telegram.", show_alert=True)
                return
            try:
                verified = await PaymentService(settings).verify_portmone_payment(
                    order_id, order.amount, product="wallpaper",
                )
            except Exception:
                logger.exception("Wallpaper payment verification failed for order %s", order_id)
                await callback.answer("Не вдалося перевірити оплату. Спробуйте пізніше.", show_alert=True)
                return
            if verified is None:
                await callback.answer(text_for(lang, "Оплату ще не підтверджено Portmone.",
                                               "Оплата пока не подтверждена Portmone.",
                                               "Portmone has not confirmed the payment yet."), show_alert=True)
                return
        mobile, desktop = Path(order.mobile_path), Path(order.desktop_path)
        if not mobile.is_file() or not desktop.is_file():
            await callback.answer("Платіж отримано, але файли недоступні. Напишіть в підтримку.", show_alert=True)
            return
        if not order.paid:
            await repo.mark_paid(order, verified.payment_id)
        await callback.answer(text_for(lang, "Оплату підтверджено!",
                                       "Оплата подтверждена!", "Payment confirmed!"))
    await send_paid_wallpaper_files(callback.message, order_id, mobile, desktop, settings, lang)


async def send_paid_wallpaper_files(
    message: Message, order_id: int, mobile: Path, desktop: Path, settings: Settings, lang: str,
) -> None:
    """Send saved paid files in Telegram, never render the product again."""
    await _send_full(message, mobile, desktop, lang)
    try:
        archive = await asyncio.to_thread(
            create_print_bundle, order_id, mobile, desktop,
            width_mm=settings.print_poster_width_mm,
            height_mm=settings.print_poster_height_mm,
            dpi=settings.print_dpi,
        )
        await message.answer_document(FSInputFile(str(archive)), caption=text_for(lang,
                                                                                           "Архів для друкарні 💛 Усередині постер, PDF, оригінали й параметри друку. "
                                                                                           "Перед великим тиражем попросіть пробний друк.",
                                                                                           "Архив для типографии 💛 Внутри постер, PDF, оригиналы и параметры печати. "
                                                                                           "Перед большим тиражом попросите пробную печать.",
                                                                                           "Print archive 💛 Contains the poster, PDF, originals and print details. "
                                                                                           "Please request a proof before a large run."))
    except Exception:
        logger.exception("Could not deliver print bundle for paid order %s", order_id)
        await message.answer(text_for(lang,
                                               "Оплату підтверджено, зображення надіслано. Архів ще не готовий; повторіть перевірку пізніше.",
                                               "Оплата подтверждена, изображения отправлены. Архив ещё не готов; повторите проверку позже.",
                                               "Payment confirmed and images sent. The print archive is not ready; check again later."))

@router.callback_query(F.data == "order_print_poster")
async def process_print_order(callback: CallbackQuery) -> None:
    await callback.answer("Друк постерів поки недоступний.", show_alert=True)
