"""Telegram-first Little Legend pilot: two starts and one durable next step."""
from __future__ import annotations

import logging
from secrets import token_urlsafe

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import BaseFilter, Command, CommandStart
from aiogram.types import (
    BotCommandScopeChat,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)
from pydantic import ValidationError

from app.bot.handlers.little_legend import send_little_legend_book_list
from app.bot.handlers.little_legend_outline import render_little_legend_outline
from app.bot.handlers.wallpaper import text_for
from app.bot.pilot_commands import pilot_commands
from app.database.session import async_session_maker
from app.little_legend import classic_lookup, pilot_intake
from app.little_legend.hero_secret import HeroSecret
from app.little_legend.pilot_language import read_pilot_language, save_pilot_language
from app.little_legend.pilot_navigation import refresh_pilot_card
from app.little_legend.router import insert_story_with_budget

logger = logging.getLogger(__name__)
router = Router(name="little_legend_pilot_flow")

_CATALOGUE_PAGE_SIZE = 6
_CATALOGUE_FIRST = ("cinderella", "red-cap", "three-pigs", "snow-queen", "mitten", "momotaro")


def keyboard(*buttons: tuple[str, str]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text=title, callback_data=value),
    ] for title, value in buttons])


def home(lang: str) -> tuple[str, InlineKeyboardMarkup]:
    return text_for(lang, "Яку книгу створимо?", "Какую книгу сделаем?",
                    "What kind of book shall we make?"), keyboard(
        (text_for(lang, "Книга за класикою", "Книга по классике", "Book based on a classic"), "llp:classic"),
        (text_for(lang, "Моя історія", "Моя история", "My story"), "llp:original"),
        (text_for(lang, "📚 Мої книги", "📚 Мои книги", "📚 My books"), "ll_books"),
    )


def prompt(key: str, draft: pilot_intake.Intake) -> tuple[str, InlineKeyboardMarkup | None]:
    text, buttons = _prompt_body(key, draft)
    steps = ("source", "hero", "secret", "review") if draft.mode == "classic" else (
        "hero", "idea", "secret", "review",
    )
    # Only the intake steps are counted, not production or parental approvals.
    number = steps.index(draft.step) + 1 if draft.step in steps else 1
    caption = text_for(draft.lang, "Чернетка", "Черновик", "Draft")
    return f"{caption} · {number}/{len(steps)}\n\n{text}", buttons


def _catalogue_button(key: str, lang: str) -> tuple[str, str]:
    return text_for(lang, "Показати список", "Показать список", "Show suggestions"), f"llp:{key}:catalog-0"


def _catalogue_page(key: str, draft: pilot_intake.Intake, page: int) -> tuple[str, InlineKeyboardMarkup] | None:
    keys = [k for k in _CATALOGUE_FIRST if k in pilot_intake.CATALOG]
    keys.extend(sorted(
        set(pilot_intake.CATALOG) - set(keys),
        key=lambda k: (pilot_intake.CATALOG[k][0][draft.locale].casefold(), k),
    ))
    pages = (len(keys) + _CATALOGUE_PAGE_SIZE - 1) // _CATALOGUE_PAGE_SIZE
    if not 0 <= page < pages:
        return None
    start = page * _CATALOGUE_PAGE_SIZE
    rows = [[InlineKeyboardButton(
        text=pilot_intake.CATALOG[slug][0][draft.locale], callback_data=f"llp:{key}:pick-{slug}",
    )] for slug in keys[start:start + _CATALOGUE_PAGE_SIZE]]
    nav = []
    if page:
        nav.append(InlineKeyboardButton(
            text=text_for(draft.lang, "‹ Назад", "‹ Назад", "‹ Previous"), callback_data=f"llp:{key}:catalog-{page - 1}",
        ))
    if page + 1 < pages:
        nav.append(InlineKeyboardButton(
            text=text_for(draft.lang, "Далі ›", "Дальше ›", "Next ›"), callback_data=f"llp:{key}:catalog-{page + 1}",
        ))
    if nav:
        rows.append(nav)
    rows.append([InlineKeyboardButton(
        text=text_for(draft.lang, "Згорнути список", "Свернуть список", "Close suggestions"),
        callback_data=f"llp:{key}:catalog-hide",
    )])
    text = text_for(
        draft.lang,
        f"Казки на вибір · {page + 1}/{pages}\n\nМожеш вибрати казку або написати свою назву прямо тут.",
        f"Сказки на выбор · {page + 1}/{pages}\n\nВыбери сказку или напиши своё название прямо здесь.",
        f"Suggested tales · {page + 1}/{pages}\n\nPick a tale or type your own title right here.",
    )
    return text, InlineKeyboardMarkup(inline_keyboard=rows)


def _prompt_body(key: str, draft: pilot_intake.Intake) -> tuple[str, InlineKeyboardMarkup | None]:
    lang = draft.lang
    if draft.step == "source":
        if draft.source_suggestion in pilot_intake.CATALOG and draft.source_request:
            title = pilot_intake.CATALOG[draft.source_suggestion][0][draft.locale]
            return text_for(
                lang, f"Можливо, ти маєш на увазі «{title}»? Якщо ні, напиши назву ще раз.",
                f"Возможно, ты имел в виду «{title}»? Если нет, напиши название ещё раз.",
                f"Did you mean “{title}”? If not, type the title again.",
            ), keyboard((text_for(lang, "Так, це вона", "Да, это она", "Yes, that’s it"),
                         f"llp:{key}:use-{draft.source_request}"), _catalogue_button(key, lang))
        return text_for(
            lang, "Вибери казку зі списку або напиши свою назву. Для пошуку передається лише назва.",
            "Выбери сказку из списка или напиши своё название. Для поиска передаётся только название.",
            "Pick a tale from the list or type your own title. Only the title is used for the lookup.",
        ), keyboard(_catalogue_button(key, lang))
    if draft.step == "hero":
        return text_for(
            lang, "Напиши ім’я героя. Можна вигадане.", "Напиши имя героя. Можно вымышленное.",
            "Type the hero’s name. It can be made up.",
        ), None
    if draft.step == "idea":
        return text_for(
            lang, "Що має статися? Опиши це в кількох реченнях.",
            "Что должно случиться? Опиши в нескольких предложениях.",
            "What should happen? Describe it in a few sentences.",
        ), None
    if draft.step == "secret":
        return text_for(
            lang, "Додай звичку чи улюблену річ героя. Цей крок можна пропустити.",
            "Добавь привычку или любимую вещь героя. Этот шаг можно пропустить.",
            "Add a habit or favorite object for the hero. You can skip this step.",
        ), keyboard((text_for(lang, "Пропустити", "Пропустить", "Skip"), f"llp:{key}:skip"))
    return text_for(
        lang, "Чернетка готова. Перевір план історії.",
        "Черновик готов. Проверь план истории.",
        "Your draft is ready. Review the story outline.",
    ), keyboard((text_for(lang, "Перевірити план", "Проверить план", "Review outline"), f"llp:{key}:save"))


async def _reply(message: Message, response: tuple[str, InlineKeyboardMarkup | None]) -> None:
    title, buttons = response
    await message.answer(title, reply_markup=buttons, parse_mode=None)


async def _fresh_home(message: Message, owner: int) -> str:
    async with async_session_maker.begin() as session:
        lang = await read_pilot_language(session, owner)
        await pilot_intake.park_active(session, owner)
    logger.info("little_legend_flow event=home")
    await _reply(message, home(lang))
    return lang


async def _home_or_resume(message: Message, user) -> None:
    async with async_session_maker() as session:
        lang = await read_pilot_language(session, user.id)
        result = await pilot_intake.load(session, user.id)
    if result is None:
        await _reply(message, home(lang))
    else:
        key, draft = result
        await _reply(message, prompt(key, draft.model_copy(update={"lang": lang})))


async def _books(message: Message, user) -> None:
    async with async_session_maker() as session:
        lang = await read_pilot_language(session, user.id)
        drafts = await pilot_intake.list_drafts(session, user.id)
    buttons = []
    for key, draft in drafts:
        if draft.hero:
            title = draft.model_copy(update={"lang": lang}).title
        elif draft.mode == "classic":
            title = text_for(lang, "За класикою", "По классике", "Classic")
        else:
            title = text_for(lang, "Моя історія", "Моя история", "My story")
        label = text_for(lang, "Чернетка", "Черновик", "Draft")
        buttons.append((f"{label} · {title[:36]}", f"llp_resume:{key}"))
    await send_little_legend_book_list(message, user, draft_buttons=buttons)


@router.message(Command("books"), F.chat.type == "private", F.from_user)
async def my_books(message: Message) -> None:
    await _books(message, message.from_user)


@router.callback_query(F.data.in_({"ll_books", "llp_resume"}))
async def open_books(callback: CallbackQuery) -> None:
    if not _owner_chat(callback):
        await callback.answer(show_alert=True)
        return
    await callback.answer()
    await _books(callback.message, callback.from_user)


@router.message(Command("language"), F.chat.type == "private", F.from_user)
async def choose_language(message: Message) -> None:
    async with async_session_maker() as session:
        language = await read_pilot_language(session, message.from_user.id)
    await _reply(message, (
        text_for(language, "Обери мову.", "Выбери язык.", "Choose a language."),
        keyboard(("Русский", "llplang:ru"), ("Українська", "llplang:uk"), ("English", "llplang:en")),
    ))


@router.callback_query(F.data.in_({"llplang:ru", "llplang:uk", "llplang:en"}))
async def apply_language(callback: CallbackQuery) -> None:
    if not _owner_chat(callback):
        await callback.answer(show_alert=True)
        return
    language = (callback.data or "").split(":", 1)[1]
    async with async_session_maker() as session:
        await save_pilot_language(session, callback.from_user.id, language)
        await session.commit()
    await callback.answer()
    try:
        await callback.bot.set_my_commands(
            pilot_commands(language), scope=BotCommandScopeChat(chat_id=callback.from_user.id),
        )
    except TelegramAPIError:
        logger.warning("little_legend_flow event=language_commands_not_updated")
    await _home_or_resume(callback.message, callback.from_user)


@router.message(CommandStart(), F.chat.type == "private", F.from_user)
async def start(message: Message) -> None:
    lang = await _fresh_home(message, message.from_user.id)
    try:
        # The chat override, set by older releases, takes priority over bootstrap's default.
        await message.bot.set_my_commands(
            pilot_commands(lang), scope=BotCommandScopeChat(chat_id=message.from_user.id),
        )
    except TelegramAPIError:
        logger.warning("little_legend_flow event=start_commands_not_updated")


@router.callback_query(F.data.in_({"prod_little_legend", "ll_choose_mode", "ll_home:help", "ll_home:hide"}))
async def open_home(callback: CallbackQuery) -> None:
    if not _owner_chat(callback):
        await callback.answer(show_alert=True)
        return
    await callback.answer()
    await _fresh_home(callback.message, callback.from_user.id)


@router.callback_query(F.data.startswith("llp_resume:"))
async def resume_draft(callback: CallbackQuery) -> None:
    if not _owner_chat(callback):
        await callback.answer(show_alert=True)
        return
    owner = callback.from_user.id
    key = (callback.data or "").partition(":")[2]
    async with async_session_maker.begin() as session:
        lang = await read_pilot_language(session, owner)
        resumed = await pilot_intake.activate_draft(session, owner, key)
    await callback.answer()
    if resumed is None:
        await _books(callback.message, callback.from_user)
        return
    key, draft = resumed
    await _reply(callback.message, prompt(key, draft.model_copy(update={"lang": lang})))


def _owner_chat(callback: CallbackQuery) -> bool:
    return bool(
        callback.message is not None and callback.message.chat.type == "private"
        and callback.message.chat.id == callback.from_user.id
    )


@router.callback_query(F.data.in_({
    "llp:original", "llp:classic", "ll_mode:brief", "ll_mode:director", "ll_mode:classic",
}))
async def choose(callback: CallbackQuery) -> None:
    if not _owner_chat(callback):
        await callback.answer(show_alert=True)
        return
    classic = (callback.data or "").endswith(":classic")
    async with async_session_maker() as session:
        lang = await read_pilot_language(session, callback.from_user.id)
        key, intake = await pilot_intake.open_intake(session, callback.from_user.id, pilot_intake.Intake(
            mode="classic" if classic else "original", step="source" if classic else "hero", lang=lang,
        ))
        await session.commit()
    logger.info("little_legend_flow event=open mode=%s step=%s", intake.mode, intake.step)
    await callback.answer()
    await _reply(callback.message, prompt(key, intake.model_copy(update={"lang": lang})))


@router.callback_query(F.data.startswith("llp:"))
async def action(callback: CallbackQuery) -> None:
    if not _owner_chat(callback):
        await callback.answer(show_alert=True)
        return
    parts = (callback.data or "").split(":")
    if len(parts) != 3:
        await callback.answer()
        return
    _, key, operation = parts
    owner = callback.from_user.id
    if operation.startswith("catalog-"):
        await _show_catalogue(callback, key=key, part=operation.removeprefix("catalog-"))
        return
    async with async_session_maker() as session:
        current = await pilot_intake.load(session, owner, lock=True)
        if current is None or current[0] != key:
            await callback.answer("Эта кнопка устарела.")
            await _home_or_resume(callback.message, callback.from_user)
            return
        _, draft = current
        draft = draft.model_copy(update={"lang": await read_pilot_language(session, owner)})
        if (
            draft.mode == "classic" and draft.step == "source" and operation.startswith("pick-")
            and operation.removeprefix("pick-") in pilot_intake.CATALOG
        ):
            draft = draft.model_copy(update={
                "classic": operation.removeprefix("pick-"), "step": "hero",
                "source_suggestion": None, "source_request": "",
            })
        elif (
            draft.step == "source" and draft.source_suggestion in pilot_intake.CATALOG
            and draft.source_request and operation == f"use-{draft.source_request}"
        ):
            draft = draft.model_copy(update={
                "classic": draft.source_suggestion, "step": "hero",
                "source_suggestion": None, "source_request": "",
            })
        elif draft.step == "secret" and operation == "skip":
            draft = draft.model_copy(update={"step": "review"})
        elif draft.step == "review" and operation == "save":
            book = draft.to_draft()
            story_id = await insert_story_with_budget(session, book, owner=owner)
            await pilot_intake.remove(session, owner, key)
            await session.commit()
            logger.info("little_legend_flow event=saved mode=%s story_id=%d", draft.mode, story_id)
            await callback.answer()
            await render_little_legend_outline(callback.message, callback.from_user, story_id, book, draft.lang)
            return
        else:
            await callback.answer()
            await _reply(callback.message, prompt(key, draft))
            return
        await pilot_intake.store(session, owner, key, draft)
        await session.commit()
    logger.info("little_legend_flow event=advance mode=%s step=%s", draft.mode, draft.step)
    await callback.answer()
    await _reply(callback.message, _title_found(key, draft) if operation.startswith(("use-", "pick-")) else prompt(key, draft))


async def _show_catalogue(callback: CallbackQuery, *, key: str, part: str) -> None:
    owner = callback.from_user.id
    async with async_session_maker() as session:
        current = await pilot_intake.load(session, owner)
        lang = await read_pilot_language(session, owner)
    if current is None or current[0] != key or current[1].mode != "classic" or current[1].step != "source":
        await callback.answer(text_for(
            lang, "Цей список вже неактуальний.", "Этот список уже неактуален.", "This list is no longer current.",
        ))
        return
    draft = current[1].model_copy(update={"lang": lang})
    if part == "hide":
        response = prompt(key, draft)
    elif part.isascii() and part.isdecimal() and len(part) <= 2:
        response = _catalogue_page(key, draft, int(part))
    else:
        response = None
    if response is None:
        await callback.answer()
        return
    await refresh_pilot_card(callback, *response)


def _title_found(key: str, draft: pilot_intake.Intake) -> tuple[str, InlineKeyboardMarkup | None]:
    title = pilot_intake.CATALOG[draft.classic][0][draft.locale]
    label = text_for(
        draft.lang, f"Знайшов казку: «{title}».", f"Нашёл сказку: «{title}».", f"Found the tale: “{title}”.",
    )
    step, buttons = prompt(key, draft)
    return f"{label}\n\n{step}", buttons


async def _resolve_classic_title(message: Message, owner: int, key: str, ticket: str, lang: str) -> None:
    title = message.text.strip()
    if not classic_lookup.valid_query(title):
        match, online, ambiguous = None, None, False
    else:
        match, ambiguous = classic_lookup.catalogue_match(title)
        online = await classic_lookup.lookup_online(title, lang=lang) if not match and not ambiguous else None
    # Do not hold a DB lock across a network lookup. A newer input or /cancel wins.
    async with async_session_maker() as session:
        current = await pilot_intake.load(session, owner, lock=True)
        if current is None or current[0] != key or current[1].source_request != ticket or current[1].step != "source":
            return
        draft = current[1].model_copy(update={"lang": await read_pilot_language(session, owner)})
        if match:
            if match.distance:
                draft = draft.model_copy(update={"source_suggestion": match.key})
            else:
                draft = draft.model_copy(update={"classic": match.key, "step": "hero", "source_request": ""})
            await pilot_intake.store(session, owner, key, draft)
            await session.commit()
    if match:
        await _reply(message, prompt(key, draft) if match.distance else _title_found(key, draft))
        return
    if ambiguous or online is not None and online.status == "ambiguous":
        error = text_for(
            draft.lang, "Назва неоднозначна. Напиши її повністю.",
            "Название неоднозначное. Напиши его полностью.", "That title is ambiguous. Type the full title.",
        )
    elif online is not None and online.result:
        found = online.result
        error = text_for(
            draft.lang,
            f"Можливий збіг: «{found.title}». Для цієї версії ще немає перевіреного джерела для адаптації.",
            f"Возможное совпадение: «{found.title}». Для этой версии пока нет проверенного источника для адаптации.",
            f"Possible match: “{found.title}”. We don’t yet have a verified edition to adapt.",
        )
        link = InlineKeyboardButton(
            text=text_for(draft.lang, "Відкрити довідку", "Открыть справку", "Open reference"), url=found.page_url,
        )
        error += "\n\n" + text_for(
            draft.lang, "Можеш ввести іншу назву.", "Можешь ввести другое название.", "You can type another title.",
        )
        label, value = _catalogue_button(key, draft.lang)
        browse = InlineKeyboardButton(text=label, callback_data=value)
        await _reply(message, (error, InlineKeyboardMarkup(inline_keyboard=[[link], [browse]])))
        return
    elif online is not None and online.status == "unavailable":
        error = text_for(
            draft.lang, "Пошук тимчасово недоступний. Спробуй написати назву ще раз трохи згодом.",
            "Поиск временно недоступен. Попробуй написать название чуть позже.",
            "Search is temporarily unavailable. Try typing the title again shortly.",
        )
    else:
        error = text_for(
            draft.lang, "Не знайшов таку казку. Можливо, у назві помилка. Напиши її ще раз.",
            "Не нашёл такую сказку. Возможно, в названии ошибка. Напиши его ещё раз.",
            "I couldn’t find that tale. Check the wording and try the title again.",
        )
    await _reply(message, (error, keyboard(_catalogue_button(key, draft.lang))))


class HasPilotIntake(BaseFilter):
    async def __call__(self, message: Message) -> bool:
        if message.from_user is None or not message.text or message.text.startswith("/"):
            return False
        async with async_session_maker() as session:
            return await pilot_intake.load(session, message.from_user.id) is not None


def apply_answer(draft: pilot_intake.Intake, answer: str) -> pilot_intake.Intake:
    answer = answer.strip()
    if draft.step == "hero" and 1 <= len(answer) <= 60:
        hero = HeroSecret(favorite_thing=answer).favorite_thing
        return draft.model_copy(update={"hero": hero, "step": "secret" if draft.mode == "classic" else "idea"})
    if draft.step == "idea" and 2 <= len(answer) <= 900 and 1 <= len(pilot_intake.story_moments(answer)) <= 12:
        return draft.model_copy(update={"idea": answer, "step": "secret"})
    if draft.step == "secret" and len(answer) <= 100:
        secret = HeroSecret(funny_habit=answer)
        return draft.model_copy(update={"secret": secret, "step": "review"})
    raise ValueError("Invalid answer for current step")


@router.message(F.chat.type == "private", F.text, HasPilotIntake())
async def receive_answer(message: Message) -> None:
    owner = message.from_user.id
    ticket = ""
    async with async_session_maker() as session:
        result = await pilot_intake.load(session, owner, lock=True)
        if result is None:
            return
        key, draft = result
        draft = draft.model_copy(update={"lang": await read_pilot_language(session, owner)})
        if draft.mode == "classic" and draft.step == "source":
            ticket = token_urlsafe(9)
            following = draft.model_copy(update={"source_request": ticket, "source_suggestion": None})
        else:
            try:
                following = apply_answer(draft, message.text)
            except (ValueError, ValidationError):
                lang = draft.lang
                reason = {
                    "hero": text_for(lang, "Коротке ім’я, до 60 символів.", "Короткое имя, до 60 символов.",
                                     "Use a short name, up to 60 characters."),
                    "idea": text_for(lang, "Скоротіть ідею до кількох речень.", "Сократи идею до нескольких предложений.",
                                     "Shorten your idea to a few sentences."),
                    "secret": text_for(lang, "Одна коротка деталь або «Пропустити».",
                                       "Одна короткая деталь или «Пропустить».", "One short detail, or tap Skip."),
                }.get(draft.step)
                title, buttons = prompt(key, draft)
                await _reply(message, (f"{reason}\n\n{title}" if reason else title, buttons))
                return
        await pilot_intake.store(session, owner, key, following)
        await session.commit()
    if ticket:
        await _resolve_classic_title(message, owner, key, ticket, draft.lang)
        return
    logger.info("little_legend_flow event=advance mode=%s step=%s", following.mode, following.step)
    await _reply(message, prompt(key, following))


@router.message(Command("cancel"), F.chat.type == "private", F.from_user)
async def cancel(message: Message) -> None:
    owner = message.from_user.id
    async with async_session_maker() as session:
        saved = await pilot_intake.load(session, owner, lock=True)
        if saved is not None:
            await pilot_intake.remove(session, owner, saved[0])
            await session.commit()
    logger.info("little_legend_flow event=cancel_unsaved")
    await _home_or_resume(message, message.from_user)
