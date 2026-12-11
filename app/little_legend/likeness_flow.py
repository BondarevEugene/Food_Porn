"""Owner-scoped orchestration shared by photo preview and series commands."""
from __future__ import annotations

import asyncio
from decimal import Decimal, InvalidOperation
from os import environ

from app.little_legend.art_preflight import require_book_art_ready
from app.little_legend.art_storage_config import configured_generated_art_store
from app.little_legend.generated_art_store import illustration_key, validate_generated_art
from app.little_legend.illustration_queue_store import (
    IllustrationJob,
    enqueue_premium_illustration_jobs,
    list_owner_illustration_jobs,
)
from app.little_legend.likeness_review import COVER, art_digest, likeness_enabled
from app.little_legend.neon_photo_vault import NeonVaultMetadataRepository
from app.little_legend.neon_premium_photo_consent import NeonPremiumPhotoConsentRepository
from app.little_legend.premium_batch_manifest import build_premium_batch_manifest
from app.little_legend.premium_job_context import restore_premium_job_context
from app.little_legend.premium_photo_consent import (
    configured_premium_photo_disclosure,
    premium_photo_consent_allows_transfer,
)
from app.little_legend.premium_visual_contract import BookGenre, build_visual_plan
from app.little_legend.writer_queue import JobStatus


def server_likeness_pricing() -> tuple[str, str]:
    unit = environ.get("LL_HERO_IMAGE_UNIT_USD", "")
    cap = environ.get("LL_HERO_BOOK_BUDGET_USD", "")
    try:
        u, c = Decimal(unit), Decimal(cap)
        if not (u.is_finite() and c.is_finite() and Decimal("0.000001") <= u <= c <= 50):
            raise ValueError("Invalid likeness price")
        if any(n != n.quantize(Decimal("0.000001")) for n in (u, c)):
            raise ValueError("Likeness prices may have at most six decimal places")
    except InvalidOperation as exc:
        raise ValueError("Likeness price is not configured") from exc
    return unit, cap


async def live_photo_references(*, story_id: int, owner_id: int) -> list[str]:
    if not likeness_enabled():
        raise PermissionError("Likeness review is disabled")
    consent = await NeonPremiumPhotoConsentRepository().get_photo_consent(
        story_id=story_id, owner_id=owner_id,
    )
    if not premium_photo_consent_allows_transfer(consent, configured_premium_photo_disclosure()):
        return []
    return await NeonVaultMetadataRepository().list_stored_reference_ids(
        story_id=story_id, owner_id=owner_id,
    )


def _genre(text: str) -> BookGenre:
    value = text.casefold()
    try:
        return BookGenre(value)
    except ValueError:
        if "детектив" in value:
            return BookGenre.DETECTIVE
        if "фантаст" in value or "science" in value:
            return BookGenre.SCIENCE_FICTION
        if "приключ" in value or "пригод" in value:
            return BookGenre.ADVENTURE
        if "фэнтези" in value or "фентезі" in value:
            return BookGenre.EPIC_FANTASY
        return BookGenre.FAIRY_TALE


async def queue_likeness_preview(*, story_id: int, owner_id: int) -> list[str]:
    from app.little_legend.router import _owned_draft

    draft = await _owned_draft(story_id, owner_id)
    require_book_art_ready(draft)
    if draft.graph is None or draft.manuscript is None:
        raise PermissionError("Approved manuscript required")
    refs = await live_photo_references(story_id=story_id, owner_id=owner_id)
    if not refs:
        raise PermissionError("An authorized reference photo is required")
    nodes = sorted(draft.graph.nodes, key=lambda node: node.order)
    revisions = {chapter.scene_id: chapter.revision for chapter in draft.manuscript.chapters}
    unit, cap = server_likeness_pricing()
    plan = build_visual_plan(
        genre=_genre(draft.genre), reference_ids=[refs[-1]],
        chapter_moments=[
            (f"{node.summary} — establishing scene", f"{node.summary} — hero in action")
            for node in nodes
        ],
    )
    manifest = build_premium_batch_manifest(
        owner_id=owner_id, story_id=story_id, plan=plan,
        chapter_revisions=[revisions[node.id] for node in nodes],
        image_unit_cost_usd=unit, max_budget_usd=cap,
    )
    return await enqueue_premium_illustration_jobs(manifest=manifest, plan=plan)


async def get_likeness_cover(
    *, story_id: int, owner_id: int, jobs: list[IllustrationJob] | None = None,
) -> IllustrationJob | None:
    if not likeness_enabled():
        raise PermissionError("Likeness review is disabled")
    if jobs is None:
        jobs = await list_owner_illustration_jobs(story_id=story_id, owner_id=owner_id)
    covers = [
        job for job in jobs if job.likeness_review and job.scene_id == COVER
        and (job.owner_id, job.story_id) == (owner_id, story_id)
    ]
    if len(covers) > 1:
        raise PermissionError("Ambiguous preview")
    return covers[0] if covers else None


async def read_likeness_cover(cover: IllustrationJob) -> bytes:
    if not likeness_enabled() or (
        not cover.likeness_review or cover.scene_id != COVER
        or cover.status != JobStatus.COMPLETED or cover.likeness_rejected
    ):
        raise PermissionError("Preview is not ready")
    context = restore_premium_job_context(cover)
    refs = await live_photo_references(story_id=cover.story_id, owner_id=cover.owner_id)
    if context.plan.cover_reference_id not in refs:
        raise PermissionError("The preview photo is missing or withdrawn")
    store = configured_generated_art_store()
    data = await asyncio.to_thread(store.get, key=illustration_key(
        owner_id=cover.owner_id, story_id=cover.story_id, job_id=cover.job_id,
    ))
    validate_generated_art(data)
    return data


def decision_token(cover: IllustrationJob, data: bytes) -> str:
    return art_digest(cover.job_id.encode() + bytes.fromhex(art_digest(data)))[:16]


async def decide_likeness_cover(
    *, cover: IllustrationJob, version: str, reject: bool,
) -> list[str]:
    data = await read_likeness_cover(cover)
    digest = art_digest(data)
    if version != decision_token(cover, data):
        raise PermissionError("Open the current preview before making a decision")
    context = restore_premium_job_context(cover)
    return await enqueue_premium_illustration_jobs(
        manifest=context.manifest, plan=context.plan,
        review_cover_id=cover.job_id, review_digest=digest, reject=reject,
    )
