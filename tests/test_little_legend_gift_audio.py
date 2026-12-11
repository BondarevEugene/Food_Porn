"""Synthetic book, signed receipt fixture and offline narration only."""
from datetime import UTC, datetime
from io import BytesIO
from shutil import which
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from PIL import Image
from pypdf import PdfReader
from sqlalchemy import MetaData, insert, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.bot.handlers import little_legend_gift_audio as handler
from app.little_legend import gift_audio
from app.little_legend.fulfillment_queue import fulfillment_jobs
from app.little_legend.gift_cover_preview import preview_regular_cover
from app.little_legend.order_quotes import order_quotes
from app.little_legend.payment_entitlement import receipts
from app.little_legend.production_effect_ledger import EffectStatus
from app.little_legend.router import StoryDraft, stories
from app.little_legend.story_graph import build_graph
from app.little_legend.story_writer import ChapterDraft, StoryManuscript


def sample_book():
    graph = build_graph(["Начало путешествия.", "Секрет найден."])
    return StoryDraft(
        title="Сказка про свет", hero="Николай", graph=graph,
        manuscript=StoryManuscript(hero_name="Николай", parent_approved=True, chapters=[
            ChapterDraft(scene_id=graph.nodes[1].id, text="Это вторая глава.", approved=True),
            ChapterDraft(scene_id=graph.nodes[0].id, text="Николай поднял старый фонарь.", approved=True),
        ]),
    )


@pytest.mark.asyncio
async def test_audio_loader_requires_matching_owner_delivered_gift_and_receipt(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'gift.db'}")
    meta = MetaData()
    for table in (stories, order_quotes, receipts, fulfillment_jobs):
        table.to_metadata(meta)
    now = datetime.now(UTC)
    factory = async_sessionmaker(engine)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(meta.create_all)
        async with factory.begin() as session:
            for no, package, delivered, paid in [
                (3, "gift", True, True), (4, "standard", True, True),
                (5, "gift", False, True), (6, "gift", True, False),
            ]:
                story = sample_book()
                await session.execute(insert(stories).values(
                    id=no, owner_id=9, title=story.title, hero=story.hero, data=story.model_dump_json(),
                    updated_at=now,
                ))
                await session.execute(insert(order_quotes).values(
                    id=no, story_id=no, owner_id=9, edition="digital", currency="UAH",
                    price_minor=15900 if package == "gift" else 12900, status="quoted",
                    package=package, gift_surcharge_minor=3000 if package == "gift" else 0,
                    dedication="Пусть светит фонарь" if package == "gift" else None,
                    created_at=now,
                ))
                await session.execute(insert(fulfillment_jobs).values(
                    quote_id=no, owner_id=9, status="ready", created_at=now, updated_at=now,
                    delivered_at=now if delivered else None, telegram_message_id=99 if delivered else None,
                    gift_audio_source_sha256=gift_audio.approved_narration_source(story)[1],
                ))
                if paid:
                    await session.execute(insert(receipts).values(
                        quote_id=no, owner_id=9, provider="wayforpay", provider_reference=f"test-fixture-{no}",
                        amount_minor=15900 if package == "gift" else 12900, currency="UAH", verified_at=now,
                    ))
            result = await gift_audio.load_gift_chapter(session, owner_id=9, story_id=3)
            assert result == gift_audio.GiftChapter(3, "Николай поднял старый фонарь.")
            for owner, no in [(10, 3), (9, 4), (9, 5), (9, 6)]:
                assert await gift_audio.load_gift_chapter(session, owner_id=owner, story_id=no) is None
            revised = sample_book()
            revised.manuscript.chapters[1].text = "Это другой, переутверждённый текст."
            await session.execute(update(stories).where(stories.c.id == 3).values(data=revised.model_dump_json()))
            assert await gift_audio.load_gift_chapter(session, owner_id=9, story_id=3) is None
    finally:
        await engine.dispose()


def test_cover_preview_is_one_page_without_prose():
    img = BytesIO()
    Image.new("RGB", (800, 600), "#ad855f").save(img, "JPEG")
    preview = PdfReader(BytesIO(preview_regular_cover(sample_book(), img.getvalue())))
    assert len(preview.pages) == 1
    text = preview.pages[0].extract_text()
    assert "Сказка про свет" in text and "поднял" not in text


def test_gift_narration_picks_supported_voices():
    assert gift_audio.narration_voice("Їжачок і зорі", fallback="ru") == "uk"
    assert gift_audio.narration_voice("Ёжик", fallback="uk") == "ru"
    assert gift_audio.narration_voice("The lantern", fallback="ru") == "en"
    with pytest.raises(ValueError):
        gift_audio.synthesize_gift_chapter("Words", voice="../invalid")


@pytest.mark.skipif(not which("espeak-ng") or not which("ffmpeg"), reason="offline synthesizer packages required")
@pytest.mark.parametrize(("voice", "text"), [
    ("ru", "Николай поднял старый фонарь."), ("uk", "Їжачок побачив зорі."), ("en", "The lantern lit the way."),
])
def test_standalone_offline_synthesizer_returns_mp3(voice, text):
    import subprocess

    data = gift_audio.synthesize_gift_chapter(text, voice=voice)
    assert len(data) > 1024
    decode = subprocess.run(
        ["ffmpeg", "-v", "error", "-xerror", "-i", "pipe:", "-f", "null", "-"],
        input=data, capture_output=True, check=False, timeout=12,
    )
    assert decode.returncode == 0, decode.stderr.decode()


@pytest.mark.asyncio
async def test_private_telegram_action_never_sends_again_after_ambiguous_result(monkeypatch):
    callback = SimpleNamespace(
        data="ll:gift:deliver:3", answer=AsyncMock(), from_user=SimpleNamespace(id=9, language_code="ru"),
        message=SimpleNamespace(chat=SimpleNamespace(type="private", id=9), answer=AsyncMock(), answer_audio=AsyncMock()),
    )
    ctx = AsyncMock()
    monkeypatch.setattr(handler, "async_session_maker", Mock(return_value=ctx))
    monkeypatch.setattr(handler, "load_gift_chapter", AsyncMock(return_value=gift_audio.GiftChapter(3, "Глава")))
    monkeypatch.setattr(handler, "get_effect", AsyncMock(return_value=SimpleNamespace(status=EffectStatus.UNCERTAIN)))
    render = Mock()
    monkeypatch.setattr(handler, "synthesize_gift_chapter", render)
    await handler.send_gift_chapter_audio(callback)
    assert "Автоповтора не будет" in callback.message.answer.await_args.args[0]
    callback.message.answer_audio.assert_not_awaited()
    render.assert_not_called()
    callback.message.chat.type = "group"
    await handler.send_gift_chapter_audio(callback)
    assert "личном" in callback.answer.await_args.args[0]
    assert handler.load_gift_chapter.await_count == 1
