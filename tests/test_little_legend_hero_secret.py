"""Exercise the Telegram intake and the paid-writer boundary without provider calls."""
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError

from app.bot.handlers import little_legend_guided as guided
from app.little_legend.blueprint import quick_blueprint
from app.little_legend.hero_contract import contract_from_blueprint
from app.little_legend.hero_secret import HeroSecret
from app.little_legend.router import StoryDraft
from app.little_legend.sketch_writer_briefs import (
    SketchWritingSettings,
    compose_sketch_chapter_briefs,
)


class FakeState:
    def __init__(self):
        self.current = guided.BookIntake.moral
        self.data = {
            "mode": "brief",
            "hero": "Марта",
            "characters": ["кот"],
            "events": ["Марта находит карту", "Кот отыскивает башню"],
        }

    async def get_data(self):
        return self.data.copy()

    async def update_data(self, **fields):
        self.data.update(fields)

    async def set_state(self, state):
        self.current = state

    async def clear(self):
        self.data.clear()
        self.current = None


def _chat(chat_type="private"):
    return SimpleNamespace(
        from_user=SimpleNamespace(id=9),
        chat=SimpleNamespace(type=chat_type),
        text=None,
        answer=AsyncMock(),
    )


def _writer_briefs(draft, *, approved):
    blueprint = quick_blueprint(draft.hero)
    blueprint.family_approved = True
    return compose_sketch_chapter_briefs(
        sketch=draft.parent_sketch,
        graph=draft.graph,
        contract=contract_from_blueprint(blueprint, draft.hero),
        blueprint=blueprint,
        design=draft.design,
        settings=SketchWritingSettings(),
        outline_approved=approved,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("with_detail", [False, True])
async def test_optional_telegram_secret_reaches_one_causal_payoff(monkeypatch, with_detail):
    monkeypatch.setattr(guided, "selected_language", AsyncMock(return_value="ru"))
    persist = AsyncMock(return_value={"id": 3})
    monkeypatch.setattr(guided, "create_story", persist)
    state = FakeState()
    message = _chat()
    callback = SimpleNamespace(message=message, from_user=message.from_user, answer=AsyncMock())
    await guided.skip_moral(callback, state)
    assert state.current == guided.BookIntake.hero_secret
    keyboard = message.answer.await_args.kwargs["reply_markup"].inline_keyboard
    assert keyboard[0][0].callback_data == "ll_hero_secret_skip"

    if with_detail:
        message.text = "игрушечный поезд\nдважды стучит, чтобы позвать кота\nумеет чинить игрушки"
        await guided.receive_hero_secret(message, state)
    else:
        await guided.skip_hero_secret(callback, state)
    assert state.current == guided.BookIntake.photo_consent
    await guided.skip_photos(callback, state)
    await guided.save_intake(callback, state)
    persist.assert_awaited_once()
    assert persist.await_args.kwargs == {"owner": 9}
    draft = StoryDraft.model_validate_json(persist.await_args.args[0].model_dump_json())
    assert not draft.outline_approved and not draft.text_ai_consent.active
    with pytest.raises(PermissionError, match="outline"):
        _writer_briefs(draft, approved=False)
    generated_briefs = _writer_briefs(draft, approved=True)
    if not with_detail:
        assert all("hero_secret" not in item for item in generated_briefs)
        return
    assert draft.entry.brief.hero_secret == draft.parent_sketch.hero_secret
    roles = [item["hero_secret"]["role"] for item in generated_briefs]
    assert roles == ["seed", "payoff", "consequence"]
    payoff = generated_briefs[1]["hero_secret"]
    assert payoff["causal_detail"] == "дважды стучит, чтобы позвать кота"
    assert "consequence" in payoff["instruction"]
    assert "passing mention" in payoff["instruction"]
    assert generated_briefs[1]["parent_original"]["ordered_moments"] == draft.parent_sketch.moments


@pytest.mark.asyncio
@pytest.mark.parametrize("chat_type,text", [("group", "поезд"), ("private", "а@b.com")])
async def test_hero_secret_rejects_group_and_obvious_contacts(monkeypatch, chat_type, text):
    monkeypatch.setattr(guided, "selected_language", AsyncMock(return_value="ru"))
    state = FakeState()
    state.current = guided.BookIntake.hero_secret
    message = _chat(chat_type)
    message.text = text
    await guided.receive_hero_secret(message, state)
    assert "hero_secret" not in state.data
    assert state.current == guided.BookIntake.hero_secret


def test_secret_uses_nonblank_story_details_only():
    assert HeroSecret(favorite_thing="  красный   поезд  ").favorite_thing == "красный поезд"
    for invalid in ("", "   ", "+380 (12) 345-6789", "https://example.com", "more\nlines"):
        with pytest.raises(ValidationError):
            HeroSecret(funny_habit=invalid)
