"""One optional ownership-scoped plot branch reaches the writer, not a PDF menu."""
from datetime import UTC, datetime
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from pypdf import PdfReader
from sqlalchemy import insert, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.bot.handlers import little_legend_child_plot as telegram
from app.bot.handlers import little_legend_writer_start as writer_start
from app.bot.handlers.little_legend_manuscript import review_text
from app.little_legend.blueprint import quick_blueprint
from app.little_legend.child_plot_choice import BRANCHES
from app.little_legend.client_sketch import ParentSketch, outline_from_sketch
from app.little_legend.consent import ConsentDecision, ConsentRecord, record_decision
from app.little_legend.hero_contract import contract_from_blueprint
from app.little_legend.manuscript_pdf import render_manuscript_proof
from app.little_legend.router import StoryDraft, stories
from app.little_legend.sketch_manuscript_writer import write_sketch_manuscript
from app.little_legend.sketch_writer_briefs import (
    SketchWritingSettings,
    compose_sketch_chapter_briefs,
)
from app.little_legend.story_writer import WritingPolicy
from app.little_legend.writer_queue_store import writer_jobs


def draft_for(choice=None):
    sketch = ParentSketch(
        premise="Марта находит загадочную карту на чердаке.",
        moments=["Сова вручает ключ.", "Марта открывает башню."],
        ending="Марта возвращается домой.",
        avoid=["страшные сцены"],
        child_plot_choice=choice,
    )
    outline = outline_from_sketch(sketch, chapter_count=3)
    blueprint = quick_blueprint("Марта")
    blueprint.family_approved = True
    return StoryDraft(
        hero="Марта", parent_sketch=sketch, design=outline.design, graph=outline.graph,
        blueprint=blueprint, outline_approved=True,
        consent=record_decision(
            ConsentRecord(), ConsentDecision(accept_terms=True, declare_parental_authority=True)
        ),
    )


@pytest.fixture
async def store(tmp_path, monkeypatch):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'branches.db'}")
    async with engine.begin() as connection:
        await connection.run_sync(stories.create)
        await connection.run_sync(writer_jobs.create)
        now = datetime.now(UTC)
        for key in [2, 4]:
            await connection.execute(insert(stories).values(
                id=key, owner_id=99, title="Book", hero="Марта",
                data=draft_for().model_dump_json(), updated_at=now,
            ))
        await connection.execute(insert(writer_jobs).values(
            job_id="already-queued", story_id=4, owner_id=99, status="queued",
            payload="{}", created_at=now, updated_at=now,
        ))
    factory = async_sessionmaker(engine)
    monkeypatch.setattr(telegram, "async_session_maker", factory)
    monkeypatch.setattr(writer_start, "async_session_maker", factory)
    yield factory
    await engine.dispose()


def callback(data, *, owner=99, chat="private"):
    return SimpleNamespace(
        data=data, from_user=SimpleNamespace(id=owner),
        message=SimpleNamespace(chat=SimpleNamespace(type=chat), answer=AsyncMock()),
        answer=AsyncMock(),
    )


@pytest.mark.asyncio
async def test_child_choice_telegram_only_records_one_owned_branch(store, monkeypatch):
    monkeypatch.setattr(writer_start, "chapter_readiness", lambda _: {"ready": True})
    start = callback("ll_writer_start:2")
    await writer_start.show_writer_start(start)
    rows = start.message.answer.call_args.kwargs["reply_markup"].inline_keyboard
    assert [row[0].callback_data for row in rows[:2]] == ["ll_writer_confirm:2", "ll_child_plot:2"]

    display = callback("ll_child_plot:2")
    await telegram.child_plot_choice(display)
    rows = display.message.answer.call_args.kwargs["reply_markup"].inline_keyboard
    assert [row[0].callback_data for row in rows] == [
        "ll_child_plot:2:ally", "ll_child_plot:2:clue", "ll_writer_start:2"
    ]

    for invalid in [
        callback("ll_child_plot:2:ally", owner=1),
        callback("ll_child_plot:2:ally", chat="group"),
        callback("ll_child_plot:2:typo"),
        callback("ll_child_plot:4:ally"),
    ]:
        await telegram.child_plot_choice(invalid)
        assert invalid.answer.call_args.kwargs["show_alert"]
        invalid.message.answer.assert_not_called()

    selected = callback("ll_child_plot:2:clue")
    await telegram.child_plot_choice(selected)
    assert "Написание ещё не запущено" in selected.message.answer.call_args.args[0]
    conflicting_tap = callback("ll_child_plot:2:ally")
    await telegram.child_plot_choice(conflicting_tap)
    assert BRANCHES["clue"].label in conflicting_tap.message.answer.call_args.args[0]
    async with store() as session:
        raw = await session.scalar(select(stories.c.data).where(stories.c.id == 2))
        assert not await session.scalar(select(writer_jobs.c.job_id).where(writer_jobs.c.story_id == 2))
    draft = StoryDraft.model_validate_json(raw)
    assert draft.parent_sketch.child_plot_choice == "clue"
    assert draft.manuscript is None


@pytest.mark.parametrize("choice", ["ally", "clue", None])
def test_writer_briefs_only_receive_selected_outcome(choice):
    draft = draft_for(choice)
    briefs = compose_sketch_chapter_briefs(
        sketch=draft.parent_sketch, graph=draft.graph,
        contract=contract_from_blueprint(draft.blueprint, draft.hero),
        blueprint=draft.blueprint, design=draft.design,
        settings=SketchWritingSettings(), outline_approved=draft.outline_approved,
    )
    if choice is None:
        assert all("child_plot_branch" not in b["parent_original"] for b in briefs)
        return
    for brief in briefs:
        original = brief["parent_original"]
        assert original["ending"] == "Марта возвращается домой."
        assert original["excluded_topics"] == ["страшные сцены"]
        assert original["child_plot_branch"]["selected_outcome"] == BRANCHES[choice].consequence
        assert BRANCHES["ally" if choice == "clue" else "clue"].consequence not in str(brief)
    assert "Foreshadow" in briefs[0]["parent_original"]["child_plot_branch"]["use_in_this_chapter"]
    assert "make this choice" in briefs[1]["parent_original"]["child_plot_branch"]["use_in_this_chapter"]
    assert "final situation" in briefs[2]["parent_original"]["child_plot_branch"]["use_in_this_chapter"]


def test_parent_review_shows_selected_choice_only():
    message = review_text(draft_for("clue"))
    assert BRANCHES["clue"].label in message
    assert BRANCHES["ally"].label not in message
    assert "меняет развязку" in message
    assert "Выбор ребёнка" not in review_text(draft_for())


@pytest.mark.asyncio
async def test_two_separate_books_get_two_single_endings_in_pdf():
    selected_endings = {
        BRANCHES["ally"].consequence: "Марта и сова вместе спасли башню.",
        BRANCHES["clue"].consequence: "Марта разгадала надпись и спасла башню.",
    }

    class DeterministicTestWriter:
        async def write_chapter(self, brief):
            if brief["chapter"] < 3:
                return "Марта подошла к башне."
            selection = brief["parent_original"]["child_plot_branch"]["selected_outcome"]
            return selected_endings[selection]

    for option in BRANCHES:
        draft = draft_for(option)
        manuscript = await write_sketch_manuscript(
            provider=DeterministicTestWriter(), sketch=draft.parent_sketch, graph=draft.graph,
            contract=contract_from_blueprint(draft.blueprint, draft.hero),
            blueprint=draft.blueprint, design=draft.design,
            settings=SketchWritingSettings(), policy=WritingPolicy(enabled=True),
            outline_approved=True, external_processing_authorized=True,
        )
        proof = render_manuscript_proof(
            title="Книга Марты", dedication="", graph=draft.graph, manuscript=manuscript,
        )
        text = " ".join(page.extract_text() for page in PdfReader(BytesIO(proof)).pages)
        kept = selected_endings[BRANCHES[option].consequence]
        assert kept in text
        assert all(line not in text for line in selected_endings.values() if line != kept)
