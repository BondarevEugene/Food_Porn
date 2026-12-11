"""Parental manuscript approval is an explicit, complete-story decision."""
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.bot.handlers import little_legend_manuscript
from app.bot.handlers.little_legend_manuscript import (
    _markup,
    _parse,
    approve_complete_manuscript,
    review_text,
)
from app.little_legend.router import StoryDraft
from app.little_legend.story_graph import build_graph
from app.little_legend.story_writer import ChapterDraft, StoryManuscript


def test_unwritten_story_cannot_be_finally_approved():
    with pytest.raises(ValueError, match="outline"):
        approve_complete_manuscript(
            StoryManuscript(hero_name="Оля"), StoryDraft(),
        )


def test_empty_review_does_not_claim_approval():
    assert "Сначала нужен план" in review_text(StoryDraft())


def test_callback_identifiers_reject_invalid_values():
    class Callback:
        data = "ll_chapter:-1:0"

    assert _parse(Callback(), 2) is None
    Callback.data = "ll_chapter:4:not-an-int"
    assert _parse(Callback(), 2) is None
    Callback.data = "ll_chapter:4:0"
    assert _parse(Callback(), 2) == [4, 0]



def _approved_story() -> StoryDraft:
    graph = build_graph(["Герой находит поезд", "Поезд возвращается домой"])
    return StoryDraft(
        hero="Мира", graph=graph,
        manuscript=StoryManuscript(
            hero_name="Мира", parent_approved=True,
            chapters=[
                ChapterDraft(scene_id=n.id, text="Текст утверждённой главы.", approved=True)
                for n in graph.nodes
            ],
        ),
    )


def test_approved_manuscript_keeps_read_buttons_without_new_approval():
    draft = _approved_story()
    rows = _markup(2, draft).inline_keyboard
    assert [row[0].callback_data for row in rows] == [
        "ll_chapter:2:0", "ll_chapter:2:1", "ll_book:2",
    ]


@pytest.mark.asyncio
async def test_read_approved_chapter_is_read_only_and_owner_scoped(monkeypatch):
    load_story = AsyncMock(return_value=_approved_story())
    monkeypatch.setattr(little_legend_manuscript, "_owned", load_story)
    callback = SimpleNamespace(
        data="ll_chapter:2:0", from_user=SimpleNamespace(id=42), answer=AsyncMock(),
        message=SimpleNamespace(chat=SimpleNamespace(type="private"), answer=AsyncMock()),
    )
    await little_legend_manuscript.show_chapter(callback)
    load_story.assert_awaited_once_with(2, 42)
    messages = callback.message.answer.await_args_list
    assert messages[1].args == ("Текст утверждённой главы.",)
    assert messages[-1].args == ("✅ Глава утверждена.",)
    rows = messages[-1].kwargs["reply_markup"].inline_keyboard
    assert [row[0].callback_data for row in rows] == ["ll_manuscript_review:2"]
