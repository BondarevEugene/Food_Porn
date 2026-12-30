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
from app.database.models import Base, Customer, FileKind, ItemCategory, Language, MenuStatus
from app.database.repositories import MenuRepository
from app.render.booklet import BookletRenderer
from app.services.menu_editorial import editorial_plan


def press(user: int, channel: str = "private") -> CallbackQuery:
    return CallbackQuery(
        id="test",
        from_user=User(id=user, is_bot=False, first_name="Client"),
        chat_instance="test",
        message=Message(message_id=1, date=datetime.now(UTC), chat=Chat(id=user, type=channel)),
    )


@pytest.mark.asyncio
async def test_format_selection_review_edit_and_confirmation(tmp_path, monkeypatch):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'format.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    uid = 8642
    async with factory() as session:
        customer = Customer(
            telegram_user_id=uid, name="Owner", phone="+380000000000",
            language=Language.RU, country="UA", city="Kyiv",
        )
        session.add(customer)
        await session.commit()
        repo = MenuRepository(session)
        menu = await repo.create(customer, meal_period="breakfast", visual_style="premium_light")
        mid = menu.id
        await repo.set_photos(mid, cover="c.jpg", spread="s.jpg", cover_file_id="c1", spread_file_id="s1")
        await repo.add_item(menu_id=mid, category=ItemCategory.MAIN, title="Омлет & зелень", position=1)
        await repo.add_item(menu_id=mid, category=ItemCategory.DRINK, title="Кофе", position=1)
    answer = AsyncMock()
    alert = AsyncMock()
    monkeypatch.setattr(Message, "answer", answer)
    monkeypatch.setattr(Message, "edit_text", AsyncMock())
    monkeypatch.setattr(CallbackQuery, "answer", alert)
    pipeline = SimpleNamespace(settings=Settings(_env_file=None), submit=AsyncMock())
    state = SimpleNamespace(clear=AsyncMock())

    async def click(action: str, category=None, cb=None):
        await flow.review_or_choose_format(
            cb or press(uid), flow.MenuAction(action=action, menu_id=mid, category=category), factory,
        )

    def current_approval():
        return flow.MenuAction.unpack(answer.await_args.kwargs["reply_markup"].inline_keyboard[0][0].callback_data)

    await click("review_order")
    choices = answer.await_args.kwargs["reply_markup"].inline_keyboard
    assert [flow.MenuAction.unpack(row[0].callback_data).category for row in choices[:3]] == ["a3", "a4", "mobile"]
    await click("set_format", "a4")
    review = answer.await_args.args[0]
    assert all(piece in review for piece in ("A4", "Светлая", "Омлет &amp; зелень", "Напитки", "Кофе"))
    approval = current_approval()
    pipeline.submit.assert_not_awaited()
    await click("set_format", "a3", press(1029))
    assert alert.await_args.kwargs == {"show_alert": True}
    await click("set_format", "a3", press(uid, "group"))
    assert alert.await_args.kwargs == {"show_alert": True}
    async with factory() as session:
        menu = await MenuRepository(session).get(mid)
        assert menu.output_format == "a4" and menu.status == MenuStatus.DRAFT
    await click("set_format", "mobile")
    await flow.confirm_generation(press(uid), approval, state, factory, pipeline)
    pipeline.submit.assert_not_awaited()
    assert "изменился" in alert.await_args.args[0]
    await flow.confirm_generation(press(uid), current_approval(), state, factory, pipeline)
    await flow.confirm_generation(press(uid), current_approval(), state, factory, pipeline)
    pipeline.submit.assert_awaited_once_with(mid, uid, pending_only=True)
    async with factory() as session:
        menu = await MenuRepository(session).get(mid)
        assert menu.status == MenuStatus.QUEUED and menu.output_format == "mobile"
    await engine.dispose()


@pytest.mark.parametrize(("output_format", "suffix", "page_count", "aspect"), [
    (None, "_A3_print.pdf", 2, 426 / 303),
    ("a3", "_A3_print.pdf", 2, 426 / 303),
    ("a4", "_A4_home.pdf", 4, 210 / 297),
    ("mobile", "_mobile.pdf", 5, 9 / 16),
])
def test_render_only_requested_format(tmp_path, output_format, suffix, page_count, aspect):
    photo = tmp_path / "saved.jpg"
    Image.new("RGB", (960, 720), (190, 91, 37)).save(photo)
    items = [
        SimpleNamespace(id=i, category=kind, title=title, position=i, image_path=str(photo), meal_slot=None)
        for i, (title, kind) in enumerate([
            ("Омлет", ItemCategory.MAIN), ("Круассан", ItemCategory.MAIN),
            ("Палтус под сливочно-лимонным соусом — Chardonnay", ItemCategory.MAIN),
            ("Кофе", ItemCategory.DRINK), ("Чай", ItemCategory.DRINK),
        ], start=1)
    ]
    menu = SimpleNamespace(
        id=23, meal_period="breakfast", output_format=output_format, visual_style="light",
        cover_photo_path=str(photo), spread_photo_path=str(photo),
        customer=SimpleNamespace(language="ru", name="Тест"), items=items,
        editorial_plan=editorial_plan(23, "light", [item.title for item in items]),
    )
    rendered = BookletRenderer(tmp_path / "rendered").render(menu)
    path = rendered.as_mapping()[FileKind.PRINT_PDF]
    assert path.name.endswith(suffix)
    assert list(path.parent.glob("*.pdf")) == [path]
    assert rendered.outside_preview.is_file() and rendered.inside_preview.is_file()
    pdf = PdfReader(path)
    assert len(pdf.pages) == page_count
    for p in pdf.pages:
        assert float(p.mediabox.width) / float(p.mediabox.height) == pytest.approx(aspect, abs=0.001)
        assert len(p.images) == 1
        assert p.images[0].image.mode == "RGB"
