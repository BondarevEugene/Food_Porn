"""Classic titles are matched, never guessed, and online matches do not grant rights."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from sqlalchemy import MetaData
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.bot.handlers import little_legend_pilot_flow as ui
from app.little_legend import classic_lookup as search
from app.little_legend import pilot_intake
from app.little_legend.classic_sources import TALES
from app.little_legend.pilot_language import preferences


@pytest.mark.parametrize(("title", "key", "distance"), [
    ("Золшука", "cinderella", 1),
    ("Лев и мыш", "lion", 1),
    ("Гадкий утенок", "ugly-duckling", 0),
    ("«Кіт у чоботях»", "puss", 0),
    ("Гуси — лебеди", "geese", 0),
    ("Momotarō", "momotaro", 0),
    ("Иван царевич и серый волк", "firebird-wolf", 0),
    ("Aladdin and the Magic Lamp", "aladdin", 0),
])
def test_detects_verified_title_without_guessing_words(title, key, distance):
    assert search.valid_query(title)
    assert search.catalogue_match(title) == (search.CatalogueMatch(key, distance), False)


@pytest.mark.parametrize("title", [
    "Кот и сапогах", "Королева снежная", "Зайцы и лисы", "Гуси летят лебеди", "Голая Шапочка",
])
def test_wrong_omitted_added_or_reordered_words_never_match(title):
    assert search.catalogue_match(title) == (None, False)


@pytest.mark.parametrize("title", [
    "https://example.com/сказка", "@account", "client@example.test", "Сказка\nТелефон", "+380123456789",
])
def test_does_not_accept_links_contact_info_or_multiline_input(title):
    assert not search.valid_query(title)


def test_every_curated_source_builds_a_localized_story_without_reusing_a_translation():
    for key in TALES:
        for lang in ("ru", "uk", "en"):
            book = pilot_intake.Intake(mode="classic", step="review", lang=lang, classic=key, hero="Ника").to_draft()
            assert book.entry.classic.public_domain_verified
            assert TALES[key].source in book.entry.classic.verification_note
            assert len(book.graph.nodes) == 3


@pytest.mark.asyncio
async def test_online_checks_titles_and_returns_source_without_loading_story_text():
    records = [
        {
            "pageid": 7, "ns": 0, "title": "Урасима Таро (мультфильм)",
            "categories": [{"title": "Категория:Мультфильмы по сказкам"}],
        },
        {
            "pageid": 8, "ns": 0, "title": "Урасима Таро",
            "categories": [{"title": "Категория:Русские народные сказки"}],
            "pageprops": {"wikibase_item": "Q4321"},
        },
    ]

    def respond(req):
        assert req.url.host == "ru.wikipedia.org" and req.url.path == "/w/api.php"
        assert req.url.params["gsrsearch"] == "урасима таро"
        assert req.url.params["prop"] == "categories|pageprops"
        return httpx.Response(200, json={"query": {"pages": records}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        assert await search._search(client, lang="ru", query=search.words("Урасима Таро")) == [
            search.OnlineTitle("Урасима Таро", "https://ru.wikipedia.org/?curid=8", "Q4321", 0),
        ]


@pytest.mark.asyncio
async def test_unknown_and_online_only_stay_in_title_step_and_stale_lookup_cannot_override(monkeypatch, tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'lookup.db'}")
    metadata = MetaData()
    for table in (pilot_intake.intakes, preferences):
        table.to_metadata(metadata)
    async with engine.begin() as connection:
        await connection.run_sync(metadata.create_all)
    sessions = async_sessionmaker(engine)
    monkeypatch.setattr(ui, "async_session_maker", sessions)

    def message(text):
        return SimpleNamespace(
            from_user=SimpleNamespace(id=70), chat=SimpleNamespace(id=70, type="private"),
            text=text, answer=AsyncMock(),
        )

    try:
        async with sessions.begin() as session:
            key, _ = await pilot_intake.open_intake(session, 70, pilot_intake.Intake(mode="classic", step="source"))
        called, done = asyncio.Event(), asyncio.Event()

        async def lookup(title, *, lang):
            if title == "Урасима Таро":
                return search.OnlineLookup("found", search.OnlineTitle(
                    title, "https://ru.wikipedia.org/?curid=8", "Q4321", 0,
                ))
            if title == "Старая неизвестная сказка":
                called.set()
                await done.wait()
            return search.OnlineLookup("not_found")

        monkeypatch.setattr(search, "lookup_online", lookup)
        unknown = message("Неизвестная сказка")
        await ui.receive_answer(unknown)
        assert "Возможно, в названии ошибка" in unknown.answer.await_args.args[0]
        online = message("Урасима Таро")
        await ui.receive_answer(online)
        assert "ещё нет" in online.answer.await_args.args[0] or "пока нет проверенного" in online.answer.await_args.args[0]
        async with sessions() as session:
            _, waiting = await pilot_intake.load(session, 70)
            assert waiting.step == "source" and waiting.classic is None

        old = message("Старая неизвестная сказка")
        task = asyncio.create_task(ui.receive_answer(old))
        await asyncio.wait_for(called.wait(), timeout=3)
        exact = message("Снежная королева")
        try:
            await ui.receive_answer(exact)
        finally:
            done.set()
            await task
        old.answer.assert_not_awaited()
        assert "Напиши имя героя" in exact.answer.await_args.args[0]
        async with sessions() as session:
            current_key, current = await pilot_intake.load(session, 70)
            assert (current_key, current.step, current.classic) == (key, "hero", "snow-queen")
    finally:
        await engine.dispose()


def test_equal_typo_candidates_require_more_exact_title(monkeypatch):
    _, hero, scenes = pilot_intake.CATALOG["lion"]
    monkeypatch.setitem(pilot_intake.CATALOG, "lion", (("Колабек", "Колабек", "Kolabek"), hero, scenes))
    assert search.catalogue_match("Колабок") == (None, True)
