"""Read-only assembly of the existing five-picture pilot book."""
from __future__ import annotations

from app.little_legend.generated_art_store import GeneratedArtStore, illustration_key
from app.little_legend.illustrated_pdf import render_illustrated_proof
from app.little_legend.illustration_queue_store import IllustrationJob
from app.little_legend.pilot_cover import PILOT_COVER_SCENE_ID, cover_source, typeset_cover
from app.little_legend.router import StoryDraft
from app.little_legend.writer_queue import JobStatus

PILOT_PDF_CHAPTER_COUNT = 4


_NICOLAI_PLAN_LABELS = (
    "Кто герой и чего он хочет?",
    "Какая улика меняет цель?",
    "Что оказалось не таким, как думали?",
    "Какой план выберет герой?",
)
_NICOLAI_CHAPTER_TITLES = (
    "В поисках говорящего меча",
    "Камень, который засветился",
    "Дороже сокровищ",
    "Амулет дружбы",
)


def pilot_pdf_labels(draft: StoryDraft, *, story_id: int) -> tuple[str, dict[str, str]]:
    """Apply this approved copy edit only to the known book and source headings."""
    if story_id != 2 or draft.hero.strip() != "Николай" or draft.title.strip() != "Сказка про Николай":
        return draft.title, {}
    nodes = sorted(draft.graph.nodes, key=lambda node: node.order) if draft.graph else []
    labels = tuple(node.title.strip() for node in nodes)
    titles = (
        {node.id: title for node, title in zip(nodes, _NICOLAI_CHAPTER_TITLES, strict=True)}
        if labels == _NICOLAI_PLAN_LABELS else {}
    )
    return "Сказка про Николая", titles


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
    title, chapter_titles = pilot_pdf_labels(draft, story_id=story_id)
    if chapter_titles:
        graph = graph.model_copy(update={"nodes": [
            node.model_copy(update={"title": chapter_titles[node.id]}) for node in graph.nodes
        ]})
    # Preview and PDF use the same approved portrait art and typeset title.
    cover = typeset_cover(store.get(key=keys.pop(PILOT_COVER_SCENE_ID)), title)
    images = {scene_id: store.get(key=key) for scene_id, key in keys.items()}
    result = render_illustrated_proof(
        title=title, dedication=draft.dedication, graph=graph, manuscript=manuscript,
        illustrations=images, approved_scene_ids=set(images), edition="digital",
        palette=draft.palette, typeset_cover_art=cover, compact_layout=True,
    )
    if not result.startswith(b"%PDF-") or len(result) > 40 * 1024 * 1024:
        raise ValueError("PDF is invalid or too large for pilot delivery")
    return result
