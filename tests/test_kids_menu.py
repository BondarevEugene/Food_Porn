from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiogram.types import CallbackQuery, Chat, Message, User
from PIL import Image
from pypdf import PdfReader
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.bot.handlers import menu as flow
from app.config import Settings
from app.database.models import Base, Customer, ItemCategory, Language, MenuStatus
from app.database.repositories import MenuRepository
from app.render.booklet import BookletRenderer, menu_render_snapshot
from app.services.kids_menu import THEMES, clean_display_name, theme_art


def callback(user, data=None, chat_type="private"):
    return CallbackQuery(
        id="t", from_user=User(id=user, is_bot=False, first_name="Parent"), data=data,
        chat_instance="t", message=Message(message_id=1, date=datetime.now(UTC), chat=Chat(id=user, type=chat_type)),
    )


@pytest.mark.asyncio
async def test_kids_flow_names_the_menu_and_never_requests_or_stores_photos(tmp_path, monkeypatch):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'kids.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    uid = 51
    async with factory() as session:
        session.add(Customer(telegram_user_id=uid, name="Parent", phone="+380000000000",
                             language=Language.RU, country="UA", city="Kyiv"))
        await session.commit()
    edit, answer, ack = AsyncMock(), AsyncMock(), AsyncMock()
    monkeypatch.setattr(Message, "edit_text", edit)
    monkeypatch.setattr(Message, "answer", answer)
    monkeypatch.setattr(CallbackQuery, "answer", ack)
    state = SimpleNamespace(clear=AsyncMock(), set_state=AsyncMock(), update_data=AsyncMock(), get_data=AsyncMock())
    disabled = Settings(_env_file=None, menu_kids_enabled=False)
    enabled = Settings(_env_file=None, menu_kids_enabled=True)
    await flow.begin_kids_menu(callback(uid, "kids_new:kids_mage"), state, factory, disabled)
    assert ack.await_args.kwargs["show_alert"]
    await flow.begin_kids_menu(callback(uid, "kids_new:themes", "group"), state, factory, enabled)
    assert ack.await_args.kwargs["show_alert"]
    await flow.begin_kids_menu(callback(uid, "kids_new:themes"), state, factory, enabled)
    assert len(edit.await_args.kwargs["reply_markup"].inline_keyboard) == 8
    await flow.begin_kids_menu(callback(uid, "kids_new:kids_mage"), state, factory, enabled)
    mid = state.update_data.await_args.kwargs["menu_id"]
    assert "Фото не нужно" in edit.await_args.args[0]
    state.get_data.return_value = {"menu_id": mid, "ui_lang": "ru"}
    name = Message(message_id=2, date=datetime.now(UTC), chat=Chat(id=uid, type="private"),
                   from_user=User(id=uid, is_bot=False, first_name="Parent"), text="Мика")
    await flow.receive_kids_name(name, state, factory)
    assert "Мика" in answer.await_args.args[0]
    await flow.prompt_photo(callback(uid), flow.MenuAction(action="req_cover", menu_id=mid), state, factory)
    assert "отключена" in ack.await_args.args[0]
    async with factory() as session:
        repo = MenuRepository(session)
        menu = await repo.get(mid)
        assert menu.kids_display_name == "Мика" and menu.visual_style == "kids_mage"
        with pytest.raises(ValueError, match="do not accept"):
            await repo.set_photos(mid, cover="not-allowed.jpg")
        with pytest.raises(ValueError, match="Invalid visual"):
            await repo.set_premium_preferences(mid, visual_style="dark")
        await repo.add_item(menu_id=mid, category=ItemCategory.MAIN, position=1, title="Вафли")
        await repo.set_premium_preferences(mid, output_format="mobile")
    await flow.review_or_choose_format(callback(uid), flow.MenuAction(action="review_order", menu_id=mid), factory)
    review = answer.await_args.args[0]
    assert "Школа магии" in review and "Фото не загружаются" in review and "Мика" in review
    confirm = flow.MenuAction.unpack(answer.await_args.kwargs["reply_markup"].inline_keyboard[0][0].callback_data)
    pipeline = SimpleNamespace(settings=enabled, submit=AsyncMock())
    await flow.confirm_generation(callback(uid), confirm, state, factory, pipeline)
    pipeline.submit.assert_awaited_once_with(mid, uid)
    async with factory() as session:
        result = await MenuRepository(session).get(mid)
        assert result.status == MenuStatus.QUEUED
        assert not result.cover_photo_path and not result.spread_photo_path and not result.portrait_ai_consent
    await engine.dispose()


@pytest.mark.parametrize("theme", THEMES)
def test_all_seven_themes_have_original_art(theme):
    with Image.open(theme_art(theme)) as image:
        assert image.width >= 750 and image.height >= 300
        image.verify()


@pytest.mark.parametrize("theme,fmt,count,aspect", [
    ("kids_space", "a3", 2, 426 / 303),
    ("kids_lab", "a4", 2, 210 / 297),
    ("kids_mage", "mobile", 3, 9 / 16),
])
def test_renders_only_selected_pdf_without_portraits(tmp_path, theme, fmt, count, aspect):
    path = tmp_path / "food.jpg"
    Image.new("RGB", (950, 760), (190, 120, 80)).save(path)
    items = [
        SimpleNamespace(id=i, title=f"Блюдо {i}", meal_slot=None, position=i, image_path=str(path),
                        category=ItemCategory.DRINK if i == 5 else ItemCategory.MAIN)
        for i in range(1, 6)
    ]
    menu = SimpleNamespace(
        id=44, meal_period="full_day", visual_style=theme, output_format=fmt,
        cover_photo_path=None, spread_photo_path=None, kids_display_name="Мика",
        items=items, customer=SimpleNamespace(language="ru", name="Parent"),
    )
    snapshot = menu_render_snapshot(menu)
    files = BookletRenderer(tmp_path).render(snapshot)
    pdf = PdfReader(files.print_pdf)
    assert len(pdf.pages) == count
    assert list(files.print_pdf.parent.glob("*.pdf")) == [files.print_pdf]
    for page in pdf.pages:
        assert float(page.mediabox.width) / float(page.mediabox.height) == pytest.approx(aspect, abs=.001)
    assert files.inside_preview.is_file() and files.outside_preview.is_file()


def test_name_does_not_accept_urls_phone_or_markup():
    assert clean_display_name("  Анна-Марія ") == "Анна-Марія"
    for invalid in ("https://example.org", "+380123456789", "Dima<test>", "x" * 31, " "):
        with pytest.raises(ValueError):
            clean_display_name(invalid)


@pytest.mark.asyncio
async def test_worker_preflight_does_not_restore_detect_or_transmit_kids_portraits(monkeypatch):
    from app.workers import menu_pipeline

    restore = AsyncMock()
    monkeypatch.setattr(menu_pipeline, "restore_missing_menu_photos", restore)
    worker = SimpleNamespace(settings=Settings(_env_file=None, use_mock_images=False))
    menu = SimpleNamespace(visual_style="kids_mage")
    assert await menu_pipeline.MenuPipeline._prepare_menu_inputs(worker, menu, object()) == "kids_mage"
    restore.assert_not_awaited()
    menu.cover_telegram_file_id = "unexpected"
    with pytest.raises(ValueError, match="do not accept personal photos"):
        await menu_pipeline.MenuPipeline._prepare_menu_inputs(worker, menu, object())
    restore.assert_not_awaited()
