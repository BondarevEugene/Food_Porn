"""Read-only assembly of the existing five-picture pilot book."""
from __future__ import annotations

from app.little_legend.generated_art_store import GeneratedArtStore, illustration_key
from app.little_legend.illustrated_pdf import render_illustrated_proof
from app.little_legend.illustration_queue_store import IllustrationJob
from app.little_legend.pilot_cover import PILOT_COVER_SCENE_ID, cover_source, typeset_cover
from app.little_legend.router import StoryDraft
from app.little_legend.writer_queue import JobStatus

PILOT_PDF_CHAPTER_COUNT = 4


def approved_pilot_pdf_assets(
    draft: StoryDraft, *, owner_id: int, story_id: int, jobs: list[IllustrationJob],
) -> dict[str, str]:
    """Bind each saved asset to the current approved manuscript and owner."""
    graph = draft.graph
    manuscript = draft.manuscript
    if graph is None or manuscript is None or manuscript.hero_name != draft.hero:
        raise PermissionError("Approved manuscript is missing")
    expected = {scene.id for scene in graph.nodes}
    chapters = {chapter.scene_id: chapter for chapter in manuscript.chapters}
    if (
        owner_id <= 0 or story_id <= 0
        or len(expected) != PILOT_PDF_CHAPTER_COUNT
        or len(graph.nodes) != PILOT_PDF_CHAPTER_COUNT
        or set(chapters) != expected
        or not manuscript.parent_approved
        or not all(chapter.approved for chapter in chapters.values())
    ):
        raise PermissionError("Four approved chapters are required")
    if PILOT_COVER_SCENE_ID in expected:
        raise PermissionError("Cover and chapter IDs collide")
    jobs_by_scene = {job.scene_id: job for job in jobs}
    if (
        len(jobs) != PILOT_PDF_CHAPTER_COUNT + 1
        or set(jobs_by_scene) != expected | {PILOT_COVER_SCENE_ID}
    ):
        raise PermissionError("A separate cover and four images are required")
    cover_anchor = cover_source(draft).id
    result = {}
    for scene_id, job in jobs_by_scene.items():
        chapter_id = cover_anchor if scene_id == PILOT_COVER_SCENE_ID else scene_id
        if (
            job.owner_id != owner_id or job.story_id != story_id
            or job.status != JobStatus.COMPLETED
            or job.premium_manifest_fingerprint is not None
            or job.expected_revision != chapters[chapter_id].revision
        ):
            raise PermissionError("An illustration is stale or belongs to a different book")
        result[scene_id] = illustration_key(owner_id=owner_id, story_id=story_id, job_id=job.job_id)
    return result


def assemble_pilot_pdf(
    draft: StoryDraft, *, owner_id: int, story_id: int, jobs: list[IllustrationJob],
    store: GeneratedArtStore,
) -> bytes:
    keys = approved_pilot_pdf_assets(draft, owner_id=owner_id, story_id=story_id, jobs=jobs)
    graph, manuscript = draft.graph, draft.manuscript
    if graph is None or manuscript is None:
        raise PermissionError("Approved manuscript is missing")
    # Preview and PDF use the same approved portrait art and typeset title.
    cover = typeset_cover(store.get(key=keys.pop(PILOT_COVER_SCENE_ID)), draft.title)
    images = {scene_id: store.get(key=key) for scene_id, key in keys.items()}
    result = render_illustrated_proof(
        title=draft.title, dedication=draft.dedication, graph=graph, manuscript=manuscript,
        illustrations=images, approved_scene_ids=set(images), edition="digital",
        palette=draft.palette, typeset_cover_art=cover,
    )
    if not result.startswith(b"%PDF-") or len(result) > 40 * 1024 * 1024:
        raise ValueError("PDF is invalid or too large for pilot delivery")
    return result
