"""Deterministic fingerprint of the exact art context used by a worker.

This prevents a stale in-memory prompt from being dispatched after a parent
edits a story while the worker is waiting for the transactional fence.
"""
from __future__ import annotations

import hashlib
import json

from app.little_legend.pilot_cover import PILOT_COVER_SCENE_ID, cover_source, direct_cover
from app.little_legend.router import StoryDraft


def art_dispatch_fingerprint(draft: StoryDraft, scene_id: str) -> str:
    from app.little_legend.book_art_director import plan_book_shots
    from app.little_legend.reviewed_identity_prompt import reviewed_identity_continuity

    if draft.graph is None or draft.manuscript is None:
        raise PermissionError("Art source is unavailable")
    is_cover = scene_id == PILOT_COVER_SCENE_ID
    source_id = cover_source(draft).id if is_cover else scene_id
    scene = next((item for item in draft.graph.nodes if item.id == source_id), None)
    chapter = next(
        (item for item in draft.manuscript.chapters if item.scene_id == source_id), None
    )
    if scene is None or chapter is None:
        raise PermissionError("Art scene or chapter is unavailable")
    directed = next(
        item for item in plan_book_shots(draft.graph).shots
        if item.scene_id == source_id
    )
    payload = {
        "scene": direct_cover(draft).summary if is_cover else directed.prompt,
        "hero": draft.hero,
        "style": (
            draft.blueprint.controls.illustration_style
            if draft.blueprint else "storybook"
        ),
        "continuity": reviewed_identity_continuity(
            blueprint=draft.blueprint, bible=draft.identity_bible,
            hero_name=draft.hero,
        ),
        "chapter_revision": chapter.revision,
        "chapter_approved": chapter.approved,
        "manuscript_approved": draft.manuscript.parent_approved,
    }
    encoded = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()
