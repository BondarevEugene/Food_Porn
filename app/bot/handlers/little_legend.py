"""Entry point for Little Legend as Food_Porn's third product."""
import logging
import os
from datetime import UTC, datetime
from urllib.parse import urlsplit, urlunsplit

from aiogram import F, Router
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    WebAppInfo,
)
from sqlalchemy import select, update

from app.bot.handlers.little_legend_checkpoint import router as checkpoint_router
from app.bot.handlers.little_legend_context_help import router as context_help_router
from app.bot.handlers.little_legend_editorial import router as editorial_router
from app.bot.handlers.little_legend_gift import router as gift_router
from app.bot.handlers.little_legend_gift_audio import router as gift_audio_router
from app.bot.handlers.little_legend_guided import router as guided_router
from app.bot.handlers.little_legend_illustrations import router as illustrations_router
from app.bot.handlers.little_legend_likeness import router as likeness_router
from app.bot.handlers.little_legend_manuscript import router as manuscript_router
from app.bot.handlers.little_legend_outline import router as outline_router
from app.bot.handlers.little_legend_palettes import router as palette_router
from app.bot.handlers.little_legend_photo import router as photo_router
from app.bot.handlers.little_legend_release_preflight import router as release_preflight_router
from app.bot.handlers.little_legend_writer_start import render_writer_start
from app.bot.handlers.little_legend_writer_start import router as writer_start_router
from app.bot.handlers.wallpaper import language_for, text_for
from app.config import get_settings
from app.database.models import Customer
from app.database.session import async_session_maker
from app.little_legend.aiogram_pdf_sender import AiogramPDFSender
from app.little_legend.art_storage_config import configured_generated_art_store
from app.little_legend.blueprint import quick_blueprint
from app.little_legend.book_delivery import DeliveryStatus
from app.little_legend.commercial_catalog import crm_book_catalog
from app.little_legend.consent import consent_status
from app.little_legend.likeness_review import likeness_enabled
from app.little_legend.owned_production import load_owned_production
from app.little_legend.pdf_storage_config import configured_private_pdf_store
from app.little_legend.pilot_navigation import linear_pilot, refresh_pilot_card
from app.little_legend.release_manifest_store import get_release_manifest
from app.little_legend.release_orchestrator import prepare_owned_release, send_owned_release
from app.little_legend.router import StoryDraft, stories
from app.little_legend.text_ai_consent import TextAIConsentDecision
from app.little_legend.text_ai_disclosure import (
    accept_server_disclosure,
    configured_text_ai_disclosure,
    consent_allows_provider,
)

logger = logging.getLogger(__name__)

router = Router(name="little_legend")
router.include_router(context_help_router)
router.include_router(editorial_router)
router.include_router(gift_audio_router)
router.include_router(palette_router)
router.include_router(photo_router)
router.include_router(checkpoint_router)
router.include_router(manuscript_router)
router.include_router(illustrations_router)
router.include_router(likeness_router)
router.include_router(release_preflight_router)
router.include_router(outline_router)
router.include_router(guided_router)
router.include_router(gift_router)
router.include_router(writer_start_router)


def little_legend_studio_url(configured_url: str) -> str | None:
    """Convert an existing MINIAPP_URL into the studio URL."""
    try:
        parsed = urlsplit(configured_url.strip())
    except ValueError:
        return None
    if (
        parsed.scheme != "https"
        or not parsed.netloc
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        return None
    path = parsed.path.rstrip("/")
    if path.endswith("/miniapp"):
        path = path.removesuffix("/miniapp")
    return urlunsplit(("https", parsed.netloc, path + "/little-legend", "", ""))



async def little_legend_language(user: object) -> str:
    """Use the persisted customer selection, not Telegram device language."""
    user_id = getattr(user, "id", None)
    if os.getenv("APP_ENV") == "pilot" and user_id is not None:
        from app.little_legend.pilot_language import load_pilot_language

        return await load_pilot_language(user_id)
    if user_id is not None:
        async with async_session_maker() as session:
            saved = (await session.execute(
                select(Customer.language).where(Customer.telegram_user_id == user_id)
            )).scalar_one_or_none()
        if saved is not None:
            value = getattr(saved, "value", saved)
            if value in {"uk", "ru", "en"}:
                return value
    return language_for(user)


def _legend_home(lang: str, studio_url: str | None, *, expanded: bool):
    """Compact main actions; explanation expands in the same Telegram message."""
    buttons = [[InlineKeyboardButton(
        text=text_for(lang, "▶ Створити книгу", "▶ Создать книгу", "▶ Create book"),
        callback_data="ll_choose_mode",
    )]]
    if studio_url:
        buttons.append([InlineKeyboardButton(
            text=text_for(lang, "✏️ Редактор", "✏️ Редактор", "✏️ Editor"),
            web_app=WebAppInfo(url=studio_url),
        )])
    buttons.append([InlineKeyboardButton(
        text=text_for(lang, "📚 Мої книги", "📚 Мои книги", "📚 My books"),
        callback_data="ll_books",
    )])
    buttons.append([InlineKeyboardButton(
        text=text_for(lang, "ⓘ Згорнути підказку", "ⓘ Скрыть подсказку", "ⓘ Hide help")
        if expanded else text_for(lang, "ⓘ Що тут робити?", "ⓘ Что здесь делать?", "ⓘ What to do?"),
        callback_data="ll_home:hide" if expanded else "ll_home:help",
    )])
    buttons.append([InlineKeyboardButton(
        text=text_for(lang, "↩ До продуктів", "↩ К продуктам", "↩ Products"),
        callback_data="back_to_products",
    )])
    message = text_for(
        lang,
        "📖 <b>Little Legend</b>\nВаша дитина — герой книги.\n\n"
        "▶ <b>Створити книгу</b>\nОберіть сюжет і спосіб створення.\n"
        "✏️ <b>Редактор</b>\nЗмінюйте героїв, сцени й оформлення.\n"
        "📚 <b>Мої книги</b>\nПереглядайте та отримуйте готове.",
        "📖 <b>Little Legend</b>\nВаш ребёнок — герой книги.\n\n"
        "▶ <b>Создать книгу</b>\nВыберите сюжет и способ создания.\n"
        "✏️ <b>Редактор</b>\nМеняйте героев, сцены и оформление.\n"
        "📚 <b>Мои книги</b>\nПросматривайте и получайте готовое.",
        "📖 <b>Little Legend</b>\nYour child stars in a book.\n\n"
        "▶ <b>Create book</b>\nChoose a story and creation path.\n"
        "✏️ <b>Editor</b>\nEdit characters, scenes and design.\n"
        "📚 <b>My books</b>\nReview drafts and receive PDFs.",
    )
    if expanded:
        message += "\n\n" + text_for(
            lang,
            "ⓘ <b>Підказка</b>\n1. Почніть зі створення історії.\n"
            "2. У редакторі затвердьте сцени й ілюстрації.\n"
            "3. У «Мої книги» перевірте готовність PDF.\n"
            "Формати й ціни відкриваються з довідки. Оплата ще недоступна.",
            "ⓘ <b>Подсказка</b>\n1. Начните с создания истории.\n"
            "2. В редакторе утвердите сцены и иллюстрации.\n"
            "3. В «Мои книги» проверьте готовность PDF.\n"
            "Форматы и цены доступны через справку. Оплата пока недоступна.",
            "ⓘ <b>Help</b>\n1. Start by creating a story.\n"
            "2. Approve scenes and art in the editor.\n"
            "3. Check PDF readiness in My books.\n"
            "Editions and prices are in Help. Checkout is not available.",
        )
        buttons.insert(-2, [InlineKeyboardButton(
            text=text_for(lang, "💎 Формати й ціни", "💎 Форматы и цены", "💎 Editions & prices"),
            callback_data="ll_catalog",
        )])
    return message, InlineKeyboardMarkup(inline_keyboard=buttons)


@router.callback_query(F.data == "prod_little_legend")
async def open_little_legend(callback: CallbackQuery) -> None:
    lang = await little_legend_language(callback.from_user)
    studio_url = little_legend_studio_url(get_settings().miniapp_url)
    message, keyboard = _legend_home(lang, studio_url, expanded=False)
    await callback.message.answer(message, parse_mode="HTML", reply_markup=keyboard)
    await callback.answer()


@router.callback_query(F.data.in_({"ll_home:help", "ll_home:hide"}))
async def toggle_little_legend_home_help(callback: CallbackQuery) -> None:
    """Expand/collapse inline without replacing the user's current selection."""
    lang = await little_legend_language(callback.from_user)
    studio_url = little_legend_studio_url(get_settings().miniapp_url)
    expanded = callback.data == "ll_home:help"
    message, keyboard = _legend_home(lang, studio_url, expanded=expanded)
    await callback.message.edit_text(message, parse_mode="HTML", reply_markup=keyboard)
    await callback.answer()


@router.callback_query(F.data == "ll_help")
async def show_little_legend_help(callback: CallbackQuery) -> None:
    lang = await little_legend_language(callback.from_user)
    message = text_for(
        lang,
        "❓ <b>Як працює Little Legend</b>\n\n"
        "✨ <b>Створити книгу</b> — оберіть спосіб створення історії. "
        "Режим «Моя історія» відкриває покрокову роботу над сюжетом.\n\n"
        "🎨 <b>Редактор книги</b> — студія для роботи над героями, сценами, "
        "ілюстраціями та перевіркою результату. Це не окремий платний формат.\n\n"
        "💎 <b>Формати й ціни</b> — цифровий PDF або майбутня друкована версія.\n\n"
        "📚 <b>Мої книги</b> — чернетки, перевірки, підготовка й отримання PDF.\n\n"
        "<b>Порядок:</b> створіть історію → відредагуйте й затвердьте "
        "сцени → перевірте ілюстрації → підготуйте PDF → отримайте книгу. "
        "Оплата ще недоступна.",
        "❓ <b>Как работает Little Legend</b>\n\n"
        "✨ <b>Создать книгу</b> — выбрать способ создания истории. "
        "Режим «Моя история» ведёт к пошаговой работе над сюжетом.\n\n"
        "🎨 <b>Редактор книги</b> — студия для работы с героями, сценами, "
        "иллюстрациями и проверки результата. Это не отдельный платный формат.\n\n"
        "💎 <b>Форматы и цены</b> — цифровой PDF или будущая печатная версия.\n\n"
        "📚 <b>Мои книги</b> — черновики, проверки, подготовка и получение PDF.\n\n"
        "<b>Порядок:</b> создайте историю → отредактируйте и утвердите "
        "сцены → проверьте иллюстрации → подготовьте PDF → получите книгу. "
        "Оплата пока недоступна.",
        "❓ <b>How Little Legend works</b>\n\n"
        "✨ <b>Create a book</b> — choose a story creation path. "
        "My Story leads to the guided story workflow.\n\n"
        "🎨 <b>Book editor</b> — a studio for characters, scenes, illustrations "
        "and reviewing the result. It is not a separate paid edition.\n\n"
        "💎 <b>Editions & prices</b> — digital PDF or a future print edition.\n\n"
        "📚 <b>My books</b> — drafts, reviews, preparation and PDF delivery.\n\n"
        "<b>Order:</b> create a story → review and approve scenes → "
        "review illustrations → prepare PDF → receive the book. "
        "Checkout is not yet available.",
    )
    await callback.message.answer(
        message,
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(
                text=text_for(lang, "⬅️ До книги", "⬅️ К книге", "⬅️ Back to book"),
                callback_data="prod_little_legend",
            ),
        ]]),
    )
    await callback.answer()


@router.callback_query(F.data == "ll_choose_mode")
async def choose_little_legend_mode(callback: CallbackQuery) -> None:
    """One clear decision per screen; preserve the existing editor route."""
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Open this in a private chat", show_alert=True)
        return
    lang = await little_legend_language(callback.from_user)
    options = [
        ("director", ("✍️ Моя історія", "✍️ Моя история", "✍️ My story")),
        ("classic", ("🏰 Я — герой казки", "🏰 Я — герой сказки", "🏰 Classic hero")),
        ("brief", ("✨ Казка за моєю ідеєю", "✨ Сказка по моей идее", "✨ My story idea")),
    ]
    buttons = [
        [InlineKeyboardButton(text=text_for(lang, *labels), callback_data=f"ll_mode:{mode}")]
        for mode, labels in options
    ]
    buttons.append([InlineKeyboardButton(
        text=text_for(lang, "⬅️ Назад", "⬅️ Назад", "⬅️ Back"),
        callback_data="prod_little_legend",
    )])
    await callback.message.answer(
        text_for(
            lang,
            "📖 <b>Крок 1/5 · Оберіть спосіб</b>\n\n"
            "✍️ <b>Моя історія</b> — ви керуєте сюжетом.\n"
            "🏰 <b>Герой казки</b> — адаптація готується.\n"
            "✨ <b>За моєю ідеєю</b> — редактор готується.\n\n"
            "ⓘ Почніть із «Моя історія».",
            "📖 <b>Шаг 1/5 · Выберите способ</b>\n\n"
            "✍️ <b>Моя история</b> — управляйте сюжетом сами.\n"
            "🏰 <b>Герой сказки</b> — адаптация готовится.\n"
            "✨ <b>По моей идее</b> — редактор готовится.\n\n"
            "ⓘ Начните с «Моя история».",
            "📖 <b>Step 1/5 · Choose a path</b>\n\n"
            "✍️ <b>My story</b> — direct the plot yourself.\n"
            "🏰 <b>Classic hero</b> — coming later.\n"
            "✨ <b>My idea</b> — editor coming later.\n\n"
            "ⓘ Start with My story.",
        ),
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
    )
    await callback.answer()


@router.callback_query(F.data == "ll_mode:director")
async def show_little_legend_mode(callback: CallbackQuery) -> None:
    """Explain mode readiness without pretending an unsupported editor is live."""
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Open this in a private chat", show_alert=True)
        return
    lang = await little_legend_language(callback.from_user)
    mode = (callback.data or "").removeprefix("ll_mode:")
    if mode not in {"director", "classic", "brief"}:
        await callback.answer("Unknown mode", show_alert=True)
        return
    studio_url = little_legend_studio_url(get_settings().miniapp_url)
    if mode == "director":
        message = text_for(
            lang,
            "✍️ Моя історія: детально створюйте героїв, події та сцени.",
            "✍️ Моя история: подробно создавайте героев, события и сцены.",
            "✍️ My story: design characters, events and scenes in detail.",
        )
    elif mode == "classic":
        message = text_for(
            lang,
            "🏰 Адаптація класики: перевірка прав на твір та новий редактор ще готуються.",
            "🏰 Адаптация классики: проверка прав на произведение и новый редактор ещё готовятся.",
            "🏰 Classic adaptation: rights review and the new editor are being prepared.",
        )
    else:
        message = text_for(
            lang,
            "✨ Короткий бриф: сценарний рушій додано, покроковий редактор ще готується.",
            "✨ Короткий бриф: сценарный движок добавлен, пошаговый редактор ещё готовится.",
            "✨ Short brief: story planning is available internally; the guided editor is coming.",
        )
    buttons = []
    if mode == "director" and studio_url:
        buttons.append([InlineKeyboardButton(
            text=text_for(lang, "📖 Відкрити редактор", "📖 Открыть редактор", "📖 Open editor"),
            web_app=WebAppInfo(url=studio_url),
        )])
    buttons.append([InlineKeyboardButton(
        text=text_for(lang, "⬅️ Обрати інший режим", "⬅️ Выбрать другой режим", "⬅️ Choose another mode"),
        callback_data="ll_choose_mode",
    )])
    await callback.message.answer(
        message, reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
    )
    await callback.answer()


async def send_little_legend_book_list(
    message: Message, user, *, draft_buttons: list[tuple[str, str]] | None = None,
) -> None:
    """Telegram-native owner-scoped list; no profiles or manuscripts exposed."""
    owner_id = user.id
    async with async_session_maker() as session:
        rows = (await session.execute(
            select(stories.c.id, stories.c.title).where(
                stories.c.owner_id == owner_id,
            ).order_by(stories.c.id.desc()).limit(10)
        )).all()
    lang = await little_legend_language(user)
    buttons = [
        [InlineKeyboardButton(
            text=f"📖 #{story_id} · {title[:36]}",
            callback_data=f"ll_book:{story_id}",
        )]
        for story_id, title in rows
    ]
    buttons.extend(
        [InlineKeyboardButton(text=label, callback_data=data)]
        for label, data in draft_buttons or ()
    )
    pilot = os.getenv("APP_ENV") == "pilot"
    buttons.append([InlineKeyboardButton(
        text=(
            text_for(lang, "⬅️ До створення книги", "⬅️ К созданию книги", "⬅️ Book creation")
            if pilot else text_for(lang, "⬅️ До продуктів", "⬅️ К продуктам", "⬅️ Back to products")
        ),
        callback_data="prod_little_legend" if pilot else "back_to_products",
    )])
    caption = text_for(
        lang, "📚 Ваші книги", "📚 Ваши книги", "📚 Your books",
    ) if rows or draft_buttons else text_for(
        lang, "Поки немає книг.", "Пока нет книг.", "No books yet.",
    )
    await message.answer(
        caption, reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
    )


@router.callback_query(F.data == "ll_books")
async def list_my_little_legend_books(callback: CallbackQuery) -> None:
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Только в личном чате", show_alert=True)
        return
    await send_little_legend_book_list(callback.message, callback.from_user)
    await callback.answer()


@router.callback_query(F.data.startswith("ll_book:"))
async def show_little_legend_book(callback: CallbackQuery) -> None:
    """Never reveal whether a foreign story ID exists."""
    if callback.message is None:
        await callback.answer("Откройте книгу в личном чате", show_alert=True)
        return
    try:
        story_id = int((callback.data or "").split(":", 1)[1])
    except (IndexError, ValueError):
        await callback.answer("Invalid book", show_alert=True)
        return
    if story_id <= 0:
        await callback.answer("Invalid book", show_alert=True)
        return
    if await send_little_legend_book_step(callback.message, callback.from_user, story_id):
        await callback.answer()
    else:
        await callback.answer("Book not found", show_alert=True)


async def send_little_legend_book_step(message: Message, user, story_id: int) -> bool:
    owner_id = user.id
    async with async_session_maker() as session:
        owned = (await session.execute(select(stories.c.data).where(
            stories.c.id == story_id, stories.c.owner_id == owner_id,
        ))).scalar_one_or_none()
    if owned is None:
        return False
    lang = await little_legend_language(user)
    manifest = await get_release_manifest(owner_id=owner_id, story_id=story_id)
    status = manifest.status if manifest else None
    status_labels = {
        None: ("⏳ У роботі", "⏳ В работе", "⏳ In production"),
        DeliveryStatus.READY: ("📦 Готова до видачі", "📦 Готова к выдаче", "📦 Ready for delivery"),
        DeliveryStatus.SENDING: ("⏳ Відправлення", "⏳ Отправка", "⏳ Sending"),
        DeliveryStatus.SENT: ("✅ Надіслано", "✅ Отправлено", "✅ Delivered"),
        DeliveryStatus.UNCERTAIN: ("⚠️ Потрібна перевірка", "⚠️ Нужна проверка", "⚠️ Needs review"),
    }
    status_text = text_for(lang, *status_labels[status])
    ready_for_assembly = False
    art_done = False
    editorial_done = False
    try:
        production = await load_owned_production(
            owner_id=owner_id, story_id=story_id,
        )
        readiness = production.readiness()
        ready_for_assembly = readiness.ready_for_export and status is None
        art_done = readiness.total_scenes > 0 and not any(
            issue.stage.value == "illustrations" for issue in readiness.issues
        )
        editorial_done = production.editorial_approved
    except PermissionError:
        pass  # Manuscript not ready: the next step stays available.
    except Exception:
        logger.exception("Little Legend readiness lookup failed")
    draft = StoryDraft.model_validate_json(owned)
    if likeness_enabled() and message.chat.type == "private" and message.chat.id == owner_id:
        from app.little_legend.likeness_flow import get_likeness_cover

        cover = await get_likeness_cover(story_id=story_id, owner_id=owner_id)
        if cover is not None:
            from app.little_legend.writer_queue import JobStatus

            if cover.likeness_digest:
                label = "Проверить иллюстрации"
                detail = "Образ утверждён. Здесь можно проверить готовность книги."
            elif cover.status == JobStatus.COMPLETED:
                label = "Проверить сходство"
                detail = "Пробная обложка готова. Главы ждут вашего решения."
            else:
                label = "Проверить обложку"
                detail = "Готовим пробную обложку. Главы ещё не запущены."
            await message.answer(
                f"📖 Книга №{story_id} · {draft.title}\n\n{detail}", parse_mode=None,
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                    [InlineKeyboardButton(text=label, callback_data=f"lh_show:{story_id}")],
                    [InlineKeyboardButton(text="Мои книги", callback_data="ll_books")],
                ]),
            )
            return True
    plan_done = draft.graph is not None and draft.parent_sketch is not None
    approved = plan_done and draft.outline_approved and draft.entry.plan_approved
    hero_done = (
        draft.blueprint is not None and draft.blueprint.family_approved
    )
    manuscript_done = (
        draft.manuscript is not None and draft.manuscript.parent_approved
    )
    disclosure = configured_text_ai_disclosure()
    ai_done = consent_allows_provider(draft.text_ai_consent, disclosure)
    terms_done = consent_status(draft.consent)["terms_accepted"]
    steps = [
        ("Идея и герой", bool(draft.entry.brief or draft.entry.classic or draft.parent_sketch), f"ll_outline:{story_id}"),
        ("План истории", plan_done, f"ll_outline:{story_id}"),
        ("Утверждение плана", approved, f"ll_outline:{story_id}"),
        ("Профиль героя", hero_done, f"ll_hero_review:{story_id}"),
        ("Условия и полномочия родителя", terms_done, f"ll_terms:{story_id}"),
        ("Согласие на AI-текст", ai_done, f"ll_text_notice:{story_id}"),
        ("Рукопись", manuscript_done, f"ll_manuscript_review:{story_id}" if draft.manuscript is not None else f"ll_writer_start:{story_id}"),
        ("Иллюстрации", art_done, f"ll_art_ready:{story_id}"),
        ("Финальная проверка", editorial_done, f"ll_editorial:{story_id}"),
        ("Готовый PDF", status is not None, f"ll_release_review:{story_id}"),
        ("Доставка", status == DeliveryStatus.SENT, f"ll_send:{story_id}"),
    ]
    complete = sum(bool(done) for _, done, _ in steps)
    first = next(
        ((label, action) for label, done, action in steps if not done),
        None,
    )
    checklist = "\n".join(
        f"{'✅' if done else '❌'} {label}" for label, done, _ in steps
    )
    buttons = []
    if message.chat.type == "private":
        if status == DeliveryStatus.SENT:
            primary = ("✅ Книга уже доставлена", f"ll_release_review:{story_id}")
        elif status in (DeliveryStatus.SENDING, DeliveryStatus.UNCERTAIN):
            primary = ("📦 Проверить доставку", f"ll_release_review:{story_id}")
        elif status == DeliveryStatus.READY:
            primary = ("📥 Получить готовый PDF", f"ll_send:{story_id}")
        elif ready_for_assembly:
            primary = ("📘 Подготовить книгу", f"ll_prepare:{story_id}")
        elif first is not None:
            primary = (f"▶ Продолжить: {first[0]}", first[1])
        else:
            primary = ("📊 Проверить производство", f"ll_checkpoint:{story_id}")
        pilot = linear_pilot(story_id)
        extra = ""
        if pilot and not manuscript_done and first is not None and first[0] == "Рукопись":
            from app.little_legend.writer_queue_status import writer_progress

            progress = await writer_progress(owner_id=owner_id, story_id=story_id)
            if progress.started or draft.writer_job_ids:
                if draft.manuscript and draft.manuscript.chapters:
                    primary = ("📖 Открыть главы", f"ll_manuscript_review:{story_id}")
                    extra = "Открой главы, чтобы продолжить чтение."
                else:
                    primary = ("Проверить статус", f"ll_chapter_status:{story_id}")
                    extra = progress.message() or "Главы ещё не готовы."
        buttons.append([InlineKeyboardButton(text=primary[0], callback_data=primary[1])])
        if pilot:
            if status == DeliveryStatus.SENT:
                from app.bot.handlers.little_legend_hero_video import video_button

                if video := video_button(owner_id=owner_id, story_id=story_id):
                    buttons.append([video])
            # Keep optional production tools off the main customer path.
            logger.info("little_legend_flow event=book story_id=%d action=%s", story_id, primary[1].split(":")[0])
            buttons.append([InlineKeyboardButton(text="⬅️ Мои книги", callback_data="ll_books")])
            title = draft.hero if draft.title in (f"Сказка про {draft.hero}", f"Казка про {draft.hero}") else draft.title
            action = primary[1].split(":")[0]
            hint = {
                "ll_outline": "Черновик сохранён. Проверь план.",
                "ll_hero_review": "План утверждён. Проверь героя.",
                "ll_terms": "Герой утверждён. Прочитай условия.",
                "ll_text_notice": "Условия приняты. Осталось согласие на AI-текст.",
                "ll_writer_start": "Всё готово к написанию.",
                "ll_art_ready": "Текст утверждён. Дальше иллюстрации.",
                "ll_editorial": "Иллюстрации готовы. Проверь книгу.",
                "ll_prepare": "Проверка пройдена. Можно собрать PDF.",
                "ll_send": "PDF готов. Его можно получить здесь.",
            }.get(action, status_text) if lang == "ru" else status_text
            text = f"📖 Книга №{story_id} · {title}\n\n{extra or hint}"
            await message.answer(
                text, parse_mode=None, reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
            )
            return True
        buttons.append([InlineKeyboardButton(
            text="⚙️ Дополнительные действия",
            callback_data=f"ll_book_tools:{story_id}",
        )])
    buttons.append([InlineKeyboardButton(text="⬅️ Мои книги", callback_data="ll_books")])
    await message.answer(
        f"📖 Книга №{story_id} · {status_text}\n"
        f"Выполнено {complete} из {len(steps)} обязательных этапов\n\n"
        f"{checklist}\n\n"
        + "Нажмите основную кнопку, чтобы продолжить.",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
    )
    return True


@router.callback_query(F.data.startswith("ll_hero_review:"))
async def little_legend_hero_review(callback: CallbackQuery) -> None:
    """Show a readable hero profile before explicit parental approval."""
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Только в личном чате", show_alert=True)
        return
    try:
        story_id = int((callback.data or "").split(":", 1)[1])
        if story_id <= 0:
            raise ValueError
    except (IndexError, ValueError):
        await callback.answer("Неверная книга", show_alert=True)
        return
    async with async_session_maker() as session:
        raw = (await session.execute(select(stories.c.data).where(
            stories.c.id == story_id, stories.c.owner_id == callback.from_user.id,
        ))).scalar_one_or_none()
    if raw is None:
        await callback.answer("Книга не найдена", show_alert=True)
        return
    draft = StoryDraft.model_validate_json(raw)
    blueprint = draft.blueprint or quick_blueprint(draft.hero)
    hero = next((person for person in blueprint.characters if person.role == "hero"), None)
    if hero is None or hero.name != draft.hero:
        await callback.answer("Профиль героя требует исправления", show_alert=True)
        return
    age = blueprint.controls.age
    description = (
        f"👤 Герой: {hero.name}\n"
        f"Возраст: {age if age is not None else 'не указан'}\n"
        f"Внешность: {hero.appearance or 'на усмотрение художника'}\n"
        f"Особенности: {hero.mannerisms or 'не указаны'}\n\n"
        "Подтвердите описание героя. Фото необязательны и требуют отдельного согласия."
    )
    buttons = []
    if not blueprint.family_approved:
        buttons.append([InlineKeyboardButton(
            text="✅ Утвердить профиль героя",
            callback_data=f"ll_hero_approve:{story_id}",
        )])
    buttons.append([InlineKeyboardButton(
        text="⬅️ К этапам книги", callback_data=f"ll_book:{story_id}",
    )])
    await callback.message.answer(
        description, reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("ll_hero_approve:"))
async def little_legend_hero_approve(callback: CallbackQuery) -> None:
    """Persist family approval without claiming photo or likeness approval."""
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Только в личном чате", show_alert=True)
        return
    try:
        story_id = int((callback.data or "").split(":", 1)[1])
        if story_id <= 0:
            raise ValueError
    except (IndexError, ValueError):
        await callback.answer("Неверная книга", show_alert=True)
        return
    async with async_session_maker() as session:
        raw = (await session.execute(select(stories.c.data).where(
            stories.c.id == story_id, stories.c.owner_id == callback.from_user.id,
        ).with_for_update())).scalar_one_or_none()
        if raw is None:
            await callback.answer("Книга не найдена", show_alert=True)
            return
        draft = StoryDraft.model_validate_json(raw)
        blueprint = draft.blueprint or quick_blueprint(draft.hero)
        hero = next((person for person in blueprint.characters if person.role == "hero"), None)
        if hero is None or hero.name != draft.hero:
            await callback.answer("Проверьте имя героя", show_alert=True)
            return
        blueprint.family_approved = True
        draft.blueprint = blueprint
        await session.execute(update(stories).where(
            stories.c.id == story_id, stories.c.owner_id == callback.from_user.id,
        ).values(data=draft.model_dump_json(), updated_at=datetime.now(UTC)))
        await session.commit()
    await callback.message.answer(
        "✅ Профиль героя утверждён и сохранён. Фото и AI-согласия не изменены.",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(
                text="▶ Условия книги" if linear_pilot(story_id) else "▶ Продолжить создание книги",
                callback_data=f"ll_terms:{story_id}" if linear_pilot(story_id) else f"ll_book:{story_id}",
            )],
        ]),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("ll_text_notice:"))
async def little_legend_text_notice(callback: CallbackQuery) -> None:
    """Show the current server-owned provider notice; never imply consent."""
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Только в личном чате", show_alert=True)
        return
    try:
        story_id = int((callback.data or "").split(":", 1)[1])
        if story_id <= 0:
            raise ValueError
    except (IndexError, ValueError):
        await callback.answer("Неверная книга", show_alert=True)
        return
    await render_text_notice(callback, story_id)


async def render_text_notice(callback: CallbackQuery, story_id: int, *, in_place: bool = False) -> None:
    async with async_session_maker() as session:
        raw = (await session.execute(select(stories.c.data).where(
            stories.c.id == story_id, stories.c.owner_id == callback.from_user.id,
        ))).scalar_one_or_none()
    if raw is None:
        await callback.answer("Книга не найдена", show_alert=True)
        return
    draft = StoryDraft.model_validate_json(raw)
    disclosure = configured_text_ai_disclosure()
    if not disclosure.ready:
        await callback.message.answer(
            "⚠️ Генерация текста временно недоступна: AI-провайдер не настроен. "
            "Ваш черновик сохранён, повторно вводить данные не нужно.",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="⬅️ К книге", callback_data=f"ll_book:{story_id}"),
            ]]),
        )
        await callback.answer()
        return
    if consent_allows_provider(draft.text_ai_consent, disclosure):
        if linear_pilot(story_id):
            await render_writer_start(callback, story_id, consent_saved=True)
            return
        await callback.message.answer(
            "✅ Согласие на обработку текста уже сохранено.",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="▶ Продолжить", callback_data=f"ll_book:{story_id}"),
            ]]),
        )
        await callback.answer()
        return
    terms = consent_status(draft.consent)
    if not (draft.consent.terms_accepted_at and draft.consent.parental_authority_declared
            and draft.consent.version == terms["version"]):
        await callback.message.answer(
            "❌ Сначала необходимо принять условия и подтвердить полномочия "
            "родителя или законного представителя в настройках книги.",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="⬅️ К книге", callback_data=f"ll_book:{story_id}"),
            ]]),
        )
        await callback.answer()
        return
    text = (
        disclosure.notice() + "\n\n"
        "Это отдельное добровольное согласие на передачу текста AI-провайдеру. "
        "Фотографии не передаются. Подтвердите только если согласны."
    )
    markup = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text="✅ Согласен(на) на обработку текста",
            callback_data=f"ll_text_accept:{story_id}",
        )],
        [InlineKeyboardButton(
            text="⬅️ Не соглашаться", callback_data=f"ll_book:{story_id}",
        )],
    ])
    if in_place:
        await refresh_pilot_card(callback, text, markup)
    else:
        await callback.message.answer(text, reply_markup=markup)
        await callback.answer()


@router.callback_query(F.data.startswith("ll_text_accept:"))
async def little_legend_text_accept(callback: CallbackQuery) -> None:
    """Persist a separately disclosed consent under owner lock."""
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Только в личном чате", show_alert=True)
        return
    try:
        story_id = int((callback.data or "").split(":", 1)[1])
        if story_id <= 0:
            raise ValueError
    except (IndexError, ValueError):
        await callback.answer("Неверная книга", show_alert=True)
        return
    disclosure = configured_text_ai_disclosure()
    if not disclosure.ready:
        await callback.answer("AI-провайдер не настроен", show_alert=True)
        return
    async with async_session_maker() as session:
        raw = (await session.execute(select(stories.c.data).where(
            stories.c.id == story_id, stories.c.owner_id == callback.from_user.id,
        ).with_for_update())).scalar_one_or_none()
        if raw is None:
            await callback.answer("Книга не найдена", show_alert=True)
            return
        draft = StoryDraft.model_validate_json(raw)
        terms = consent_status(draft.consent)
        terms_accepted = bool(
            draft.consent.terms_accepted_at
            and draft.consent.parental_authority_declared
            and draft.consent.version == terms["version"]
        )
        if not linear_pilot(story_id) or not terms_accepted or not consent_allows_provider(
            draft.text_ai_consent, disclosure,
        ):
            try:
                draft.text_ai_consent = accept_server_disclosure(
                    decision=TextAIConsentDecision(
                        accepted=True, provider=disclosure.provider,
                        notice=disclosure.notice(),
                    ),
                    terms_accepted=terms_accepted,
                    disclosure=disclosure,
                )
            except (PermissionError, ValueError):
                await callback.answer("Согласие недоступно: проверьте условия", show_alert=True)
                return
            await session.execute(update(stories).where(
                stories.c.id == story_id, stories.c.owner_id == callback.from_user.id,
            ).values(data=draft.model_dump_json(), updated_at=datetime.now(UTC)))
            await session.commit()
    if linear_pilot(story_id):
        await render_writer_start(callback, story_id, consent_saved=True)
        return
    await callback.message.answer(
        "✅ Согласие на обработку текста сохранено. Генерация не запущена.",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(
                text="▶ Продолжить создание книги", callback_data=f"ll_book:{story_id}",
            ),
        ]]),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("ll_book_tools:"))
async def little_legend_book_tools(callback: CallbackQuery) -> None:
    """Keep optional and destructive actions away from the primary route."""
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Только в личном чате", show_alert=True)
        return
    try:
        story_id = int((callback.data or "").split(":", 1)[1])
    except (IndexError, ValueError):
        await callback.answer("Неверная книга", show_alert=True)
        return
    async with async_session_maker() as session:
        owned = (await session.execute(select(stories.c.id).where(
            stories.c.id == story_id,
            stories.c.owner_id == callback.from_user.id,
        ))).scalar_one_or_none()
    if owned is None:
        await callback.answer("Книга не найдена", show_alert=True)
        return
    actions = [
        ("📖 Рукопись", f"ll_manuscript_review:{story_id}"),
        ("🎨 Иллюстрации", f"ll_art_ready:{story_id}"),
        ("🎨 Оформление", f"ll_palette:{story_id}"),
        ("📷 Фото и согласие", f"ll_photo_notice:{story_id}"),
        ("📊 Производство", f"ll_checkpoint:{story_id}"),
        ("📘 Выпуск PDF", f"ll_release_review:{story_id}"),
        ("🗑 Удалить фото и отозвать согласие", f"ll_photo_withdraw:{story_id}"),
        ("⬅️ К этапам книги", f"ll_book:{story_id}"),
    ]
    outline_button = InlineKeyboardButton(
        text="📖 Посмотреть и утвердить план",
        callback_data=f"ll_outline:{story_id}",
    )
    await callback.message.answer(
        "⚙️ Дополнительные действия\n"
        "Они не заменяют обязательные этапы создания книги.",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=label, callback_data=data)]
            for label, data in actions
        ] + [[outline_button]]),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("ll_send:"))
async def send_little_legend_book(callback: CallbackQuery) -> None:
    """One explicit owner-authorized send; no automatic retries on ambiguity."""
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Open this in a private chat", show_alert=True)
        return
    try:
        story_id = int((callback.data or "").split(":", 1)[1])
    except (IndexError, ValueError):
        await callback.answer("Invalid book", show_alert=True)
        return
    if story_id <= 0:
        await callback.answer("Invalid book", show_alert=True)
        return
    owner_id = callback.from_user.id
    if callback.message.chat.id != owner_id:
        await callback.answer("Open your own private chat", show_alert=True)
        return
    async with async_session_maker() as session:
        owned = (await session.execute(select(stories.c.id).where(
            stories.c.id == story_id, stories.c.owner_id == owner_id,
        ))).scalar_one_or_none()
    if owned is None:
        await callback.answer("Book not found", show_alert=True)
        return
    manifest = await get_release_manifest(owner_id=owner_id, story_id=story_id)
    if manifest is None or manifest.status != DeliveryStatus.READY:
        await callback.answer("Book is not ready for delivery", show_alert=True)
        return
    try:
        pdf_store = configured_private_pdf_store()
    except ValueError:
        await callback.answer("Delivery storage is not configured", show_alert=True)
        return
    await callback.answer()
    try:
        outcome = await send_owned_release(
            owner_id=owner_id, story_id=story_id,
            pdf_store=pdf_store, sender=AiogramPDFSender(callback.bot),
        )
    except PermissionError:
        await callback.message.answer(
            "Delivery is already reserved or needs review. No duplicate was sent.",
        )
        return
    except Exception:
        logger.exception("Little Legend delivery requires reconciliation")
        await callback.message.answer(
            "⚠️ Delivery could not be confirmed. Contact support; do not retry."
        )
        return
    if outcome.status == DeliveryStatus.SENT:
        if linear_pilot(story_id):
            from app.bot.handlers.little_legend_hero_video import video_button

            lang = await little_legend_language(callback.from_user)
            button = video_button(owner_id=owner_id, story_id=story_id)
            await callback.message.answer(
                text_for(lang, "✅ Твоя книга вже в чаті.", "✅ Твоя книга уже в чате.", "✅ Your book is in this chat."),
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[[button]]) if button else None,
            )
        else:
            await callback.message.answer("✅ Your PDF book has been delivered.")
    else:
        await callback.message.answer(
            "⚠️ Delivery result is uncertain. Contact support; do not retry.",
        )


@router.callback_query(F.data.startswith("ll_prepare:"))
async def prepare_little_legend_book(callback: CallbackQuery) -> None:
    """Owner-initiated approved-art assembly; never starts paid generation."""
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Open this in a private chat", show_alert=True)
        return
    try:
        story_id = int((callback.data or "").split(":", 1)[1])
    except (IndexError, ValueError):
        await callback.answer("Invalid book", show_alert=True)
        return
    owner_id = callback.from_user.id
    if story_id <= 0 or callback.message.chat.id != owner_id:
        await callback.answer("Book not found", show_alert=True)
        return
    async with async_session_maker() as session:
        owned = (await session.execute(select(stories.c.id).where(
            stories.c.id == story_id, stories.c.owner_id == owner_id,
        ))).scalar_one_or_none()
    if owned is None:
        await callback.answer("Book not found", show_alert=True)
        return
    try:
        art_store = configured_generated_art_store()
        pdf_store = configured_private_pdf_store()
    except ValueError:
        await callback.answer("Private storage is not configured", show_alert=True)
        return
    await callback.answer()
    try:
        manifest = await prepare_owned_release(
            owner_id=owner_id, story_id=story_id,
            art_store=art_store, pdf_store=pdf_store,
            registry_bucket=os.environ.get("LITTLE_LEGEND_S3_BUCKET") or None,
        )
    except (PermissionError, ValueError):
        await callback.message.answer(
            "The book is not ready: approve all chapters and illustrations first."
        )
        return
    except Exception:
        logger.exception("Little Legend book preparation failed")
        await callback.message.answer(
            "⚠️ Book preparation failed. Contact support; no paid generation was started."
        )
        return
    if manifest.status == DeliveryStatus.READY:
        keyboard = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(
                text="📥 Получить PDF" if linear_pilot(story_id) else "📥 Get PDF", callback_data=f"ll_send:{story_id}",
            ),
        ]])
        await callback.message.answer(
            "📘 Книга собрана." if linear_pilot(story_id) else "📘 Your book is ready for delivery.",
            reply_markup=keyboard,
        )
    else:
        await callback.message.answer(
            "📘 This book has already entered the delivery workflow."
        )


@router.callback_query(F.data == "ll_catalog")
async def show_little_legend_catalog(callback: CallbackQuery) -> None:
    """Customer catalog, never an unverified checkout link."""
    lang = await little_legend_language(callback.from_user)
    try:
        catalog = await crm_book_catalog()
    except ValueError:
        logger.exception("Little Legend catalog configuration invalid")
        await callback.answer("Pricing temporarily unavailable", show_alert=True)
        return
    digital, physical = catalog.offers
    digital_price = (
        f"{digital.price_minor // 100},{digital.price_minor % 100:02d} ₴"
        if digital.price_minor is not None else "—"
    )
    physical_price = (
        f"{physical.price_minor // 100},{physical.price_minor % 100:02d} ₴"
        if physical.price_minor is not None else "—"
    )
    heading = text_for(lang, "💎 Формати Little Legend", "💎 Форматы Little Legend",
                       "💎 Little Legend editions")
    digital_label = text_for(lang, "Цифрова книга PDF", "Цифровая книга PDF",
                             "Digital PDF book")
    print_label = text_for(lang, "Друкована книга", "Печатная книга",
                           "Printed book")
    note = text_for(
        lang,
        "Цифровий формат — ілюстрований PDF для читання та збереження. "
        "Друкований формат передбачає фізичну книгу й доставку, але ще не запущений. "
        "Ціни встановлюються адміністратором у Mini CRM; відсутня ціна означає, "
        "що тариф не налаштований. Оплата ще недоступна.",
        "Цифровой формат — иллюстрированный PDF для чтения и сохранения. "
        "Печатный формат предполагает физическую книгу и доставку, но ещё не запущен. "
        "Цены задаёт администратор в Mini CRM; прочерк означает, что тариф не настроен. "
        "Оплата пока недоступна.",
        "Digital edition is an illustrated PDF. Print edition would include a physical "
        "book and shipping, but is not launched yet. The administrator sets prices "
        "in Mini CRM; a dash means no price is configured. Checkout is not available.",
    )
    keyboard = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(
            text=text_for(lang, "⬅️ Назад", "⬅️ Назад", "⬅️ Back"),
            callback_data="prod_little_legend",
        ),
    ]])
    await callback.message.answer(
        f"{heading}\n\n📱 {digital_label}: {digital_price}"
        f"\n📚 {print_label}: {physical_price} (⏳)"
        f"\n\n{note}",
        reply_markup=keyboard,
    )
    await callback.answer()
