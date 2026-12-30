from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.bot.handlers import menu as handlers
from app.config import Settings
from app.database.models import Base, Customer, ItemCategory, Language, MenuStatus
from app.database.repositories import MenuRepository
from app.services.menu_photo_consent import (
    accept_menu_photo_consent,
    menu_photo_consent_valid,
    menu_photo_fingerprint,
)
from app.services.menu_portrait_guard import MenuPortraitUnavailable, require_menu_scene_consent


def test_photo_consent_bound_to_the_two_references_not_mount_path():
    menu = SimpleNamespace(
        id=10, visual_style="light", cover_photo_path="c.jpg", spread_photo_path="s.jpg",
        cover_telegram_file_id="cover-r1", spread_telegram_file_id="spread-r1",
    )
    with pytest.raises(MenuPortraitUnavailable):
        require_menu_scene_consent(menu)
    proof = menu_photo_fingerprint(menu)
    accept_menu_photo_consent(menu, proof[:24])
    assert menu_photo_consent_valid(menu)
    menu.cover_photo_path = "recovered-c.jpg"
    assert menu_photo_consent_valid(menu)
    menu.cover_telegram_file_id = "cover-r2"
    assert not menu_photo_consent_valid(menu)
    with pytest.raises(ValueError):
        accept_menu_photo_consent(menu, proof[:24])
    with pytest.raises(MenuPortraitUnavailable):
        require_menu_scene_consent(menu)


@pytest.mark.asyncio
async def test_consent_is_explicit_stale_buttons_fail_and_approval_queues_once(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'consent.db'}")
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as c:
        await c.run_sync(Base.metadata.create_all)
    uid = 86421
    async with factory() as s:
        c = Customer(telegram_user_id=uid, name="Owner", phone="+380000000000",
                     language=Language.RU, country="UA", city="Kyiv")
        s.add(c)
        await s.commit()
        repo = MenuRepository(s)
        m = await repo.create(c, meal_period="breakfast", visual_style="light")
        mid = m.id
        await repo.set_premium_preferences(mid, output_format="a4")
        await repo.set_photos(mid, cover="c.jpg", spread="s.jpg",
                              cover_file_id="c1", spread_file_id="s1")
        await repo.add_item(menu_id=mid, category=ItemCategory.MAIN, position=1, title="Омлет")
    callback = SimpleNamespace(from_user=SimpleNamespace(id=uid), answer=AsyncMock(),
                               message=SimpleNamespace(answer=AsyncMock(), edit_text=AsyncMock()))
    pipeline = SimpleNamespace(settings=Settings(_env_file=None, menu_portrait_studio_enabled=True), submit=AsyncMock())
    state = SimpleNamespace(clear=AsyncMock())

    async def click(action):
        await handlers.confirm_generation(callback, action, state, factory, pipeline)

    async def request():
        async with factory() as session:
            m = await MenuRepository(session).get(mid, full=True)
            signature = handlers._review_signature(m)
        await click(handlers.MenuAction(action="approve_order", menu_id=mid, category=signature))
        notice = callback.message.answer.await_args
        assert "OpenAI" in notice.args[0]
        return handlers.MenuAction.unpack(notice.kwargs["reply_markup"].inline_keyboard[0][0].callback_data)

    old = await request()
    pipeline.submit.assert_not_awaited()
    async with factory() as s:
        repo = MenuRepository(s)
        await repo.set_photos(mid, cover="new.jpg", cover_file_id="c2")
    await click(old)
    pipeline.submit.assert_not_awaited()
    cb = await request()
    await click(cb)
    await click(cb)
    pipeline.submit.assert_awaited_once_with(mid, uid, pending_only=True)
    async with factory() as s:
        repo = MenuRepository(s)
        m = await repo.get(mid)
        assert m.status == MenuStatus.QUEUED and menu_photo_consent_valid(m)
        with pytest.raises(ValueError, match="queued"):
            await repo.set_photos(mid, spread="different.jpg", spread_file_id="s2")
        await repo.set_photos(mid, spread="recovered.jpg", recovery=True)
        assert menu_photo_consent_valid(await repo.get(mid))
    await engine.dispose()
