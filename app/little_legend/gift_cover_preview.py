"""Render exactly the front page of a normal digital book from saved art."""
from io import BytesIO
from typing import TYPE_CHECKING

from pypdf import PdfReader, PdfWriter

from app.little_legend.illustrated_pdf import render_illustrated_proof
from app.little_legend.story_graph import StoryGraph
from app.little_legend.story_writer import ChapterDraft, StoryManuscript

if TYPE_CHECKING:
    from app.little_legend.router import StoryDraft


def preview_regular_cover(draft: "StoryDraft", artwork: bytes) -> bytes:
    if not draft.graph or not draft.manuscript or not draft.manuscript.parent_approved:
        raise PermissionError("Approved cover material required")
    first = min(draft.graph.nodes, key=lambda scene: scene.order)
    if not any(chapter.scene_id == first.id and chapter.approved for chapter in draft.manuscript.chapters):
        raise PermissionError("First chapter is not approved")
    # The cover page has no prose or dedication. The renderer receives only
    # placeholder body text and we copy a single, self-contained front page.
    rendered = render_illustrated_proof(
        title=draft.title, dedication="", graph=StoryGraph(nodes=[first]),
        manuscript=StoryManuscript(hero_name=draft.manuscript.hero_name, chapters=[
            ChapterDraft(scene_id=first.id, text=" ", approved=True),
        ], parent_approved=True), illustrations={first.id: artwork},
        approved_scene_ids={first.id}, edition="digital", palette=draft.palette,
    )
    result = BytesIO()
    writer = PdfWriter()
    writer.add_page(PdfReader(BytesIO(rendered)).pages[0])
    writer.write(result)
    return result.getvalue()
