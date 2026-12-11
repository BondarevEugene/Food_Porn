from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from PIL import Image, ImageDraw

from app.bot.handlers import little_legend_illustrations as ui
from app.little_legend import pilot_pdf
from app.little_legend.illustration_queue_store import IllustrationJob
from app.little_legend.pilot_cover import PILOT_COVER_SCENE_ID
from app.little_legend.router import StoryDraft
from app.little_legend.story_graph import build_graph
from app.little_legend.story_writer import ChapterDraft, StoryManuscript
from app.little_legend.writer_queue import JobStatus


async def _dispatch_test_send(*, owner_id, story_id, send):
    from app.little_legend.production_effect_ledger import EffectStatus

    assert await send() == 123
    return EffectStatus.CONFIRMED


class SyntheticArt:
    def __init__(self, objects):
        self.objects = objects
        self.calls = []

    def get(self, *, key):
        self.calls.append(key)
        return self.objects[key]


def _jpeg(width, height, color):
    image = Image.new("RGB", (width, height), color)
    draw = ImageDraw.Draw(image)
    draw.ellipse(
        (width * 26 // 100, height * 34 // 100, width * 74 // 100, height * 83 // 100),
        fill="#f2b766",
    )
    out = BytesIO()
    image.save(out, format="JPEG")
    return out.getvalue()


def fixture_book():
    graph = build_graph([
        "Мира находит красный поезд", "Искра сбивается с пути",
        "Мира замечает старый сигнал", "Поезд возвращается домой",
    ])
    draft = StoryDraft(
        title="Мира и тайна красного поезда", hero="Мира", graph=graph,
        dedication="Для тех, кто знает, что иногда два стука меняют всё.",
        manuscript=StoryManuscript(hero_name="Мира", parent_approved=True, chapters=[
            ChapterDraft(scene_id=n.id, approved=True, text=(
                f"{n.title}. Ночь казалась тихой только издалека. "
                "На станции всё ещё горел один фонарь, а в кармане лежала карта. "
            ) * 10)
            for n in graph.nodes
        ]),
    )
    jobs = [
        IllustrationJob(
            job_id=f"lli_pdf_test_{i}", owner_id=9, story_id=2, scene_id=scene_id,
            expected_revision=1, estimated_cost_usd=0.12, status=JobStatus.COMPLETED,
        )
        for i, scene_id in enumerate([PILOT_COVER_SCENE_ID, *(n.id for n in graph.nodes)])
    ]
    keys = pilot_pdf.approved_pilot_pdf_assets(draft, owner_id=9, story_id=2, jobs=jobs)
    colors = ("#334d75", "#467488", "#526877", "#695270", "#51715e")
    store = SyntheticArt({
        key: _jpeg(600, 900, colors[i]) if sid == PILOT_COVER_SCENE_ID
        else _jpeg(900, 600, colors[i])
        for i, (sid, key) in enumerate(keys.items())
    })
    return draft, jobs, keys, store


def test_pdf_reads_distinct_cover_first_and_reuses_exactly_five_saved_images():
    draft, jobs, keys, store = fixture_book()
    pdf = pilot_pdf.assemble_pilot_pdf(draft, owner_id=9, story_id=2, jobs=jobs, store=store)
    assert pdf.startswith(b"%PDF-")
    assert store.calls[0] == keys[PILOT_COVER_SCENE_ID]
    assert len(store.calls) == len(set(store.calls)) == 5


@pytest.mark.parametrize("problem", ["foreign", "stale", "missing_cover"])
def test_unapproved_or_wrong_assets_never_reach_storage(problem):
    draft, jobs, _, store = fixture_book()
    if problem == "foreign":
        jobs[1] = jobs[1].model_copy(update={"owner_id": 99})
    elif problem == "stale":
        jobs[1] = jobs[1].model_copy(update={"expected_revision": 7})
    else:
        jobs.pop(0)
    with pytest.raises(PermissionError):
        pilot_pdf.assemble_pilot_pdf(draft, owner_id=9, story_id=2, jobs=jobs, store=store)
    assert not store.calls


@pytest.mark.asyncio
async def test_pdf_delivered_as_telegram_document_in_owner_chat(monkeypatch):
    draft, jobs, _, store = fixture_book()
    monkeypatch.setenv("APP_ENV", "pilot")
    monkeypatch.setenv("LL_PILOT_COVER_STORY_ID", "2")
    monkeypatch.setenv("LL_PILOT_PDF_ENABLED", "true")
    own_story = AsyncMock(return_value=draft)
    monkeypatch.setattr(ui, "_load_owned", own_story)
    monkeypatch.setattr(ui, "list_owner_illustration_jobs", AsyncMock(return_value=jobs))
    monkeypatch.setattr(ui, "configured_generated_art_store", lambda: store)
    callback = MagicMock()
    callback.data = "ll_pilot_pdf:2"
    callback.from_user.id = 9
    callback.message.chat.type = "private"
    monkeypatch.setattr(ui, "get_pilot_delivery", AsyncMock(return_value=None))
    monkeypatch.setattr(ui, "dispatch_pilot_pdf", _dispatch_test_send)
    callback.message.answer_document = AsyncMock(return_value=SimpleNamespace(message_id=123))
    callback.answer = AsyncMock()
    await ui.send_pilot_pdf(callback)
    own_story.assert_awaited_once_with(2, 9)
    sent = callback.message.answer_document.await_args.args[0]
    assert sent.filename == "Little-Legend-2-v2.pdf"
    assert sent.data.startswith(b"%PDF-")



def test_copy_edits_leave_approved_plan_and_other_books_untouched():
    draft, *_ = fixture_book()
    nodes = [
        node.model_copy(update={"title": label})
        for node, label in zip(draft.graph.nodes, (
            "Кто герой и чего он хочет?", "Какая улика меняет цель?",
            "Что оказалось не таким, как думали?", "Какой план выберет герой?",
        ), strict=True)
    ]
    draft = draft.model_copy(update={
        "hero": "Николай", "title": "Сказка про Николай",
        "graph": draft.graph.model_copy(update={"nodes": nodes}),
    })
    title, names = pilot_pdf.pilot_pdf_labels(draft, story_id=2)
    assert title == "Сказка про Николая"
    assert names[nodes[0].id] == "В поисках говорящего меча"
    assert names[nodes[-1].id] == "Амулет дружбы"
    assert draft.graph.nodes[0].title == "Кто герой и чего он хочет?"
    assert pilot_pdf.pilot_pdf_labels(draft, story_id=3) == ("Сказка про Николай", {})
