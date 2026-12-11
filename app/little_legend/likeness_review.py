"""Review policy for the first personalized image, which doubles as the cover."""
from __future__ import annotations

import hashlib
import re
from os import environ
from typing import TYPE_CHECKING

from app.little_legend.writer_queue import JobStatus

if TYPE_CHECKING:
    from app.little_legend.illustration_queue_store import IllustrationJob
    from app.little_legend.premium_batch_manifest import PremiumBatchManifest

COVER = "premium-cover"


def likeness_enabled() -> bool:
    return environ.get("LL_HERO_LIKENESS_ENABLED") == "true"


def art_digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def require_shared_photo(manifest: PremiumBatchManifest) -> None:
    if len({request.reference_id for request in manifest.requests}) != 1:
        raise PermissionError("Choose one reference photo for the whole book")


def require_reviewable_cover(
    cover: IllustrationJob, *, manifest: PremiumBatchManifest, cover_id: str,
    digest: str, story_fingerprint: str,
) -> None:
    if (
        cover.job_id != cover_id or cover.scene_id != COVER
        or not cover.likeness_review or cover.likeness_rejected
        or cover.status != JobStatus.COMPLETED
        or cover.premium_manifest_fingerprint != manifest.fingerprint
        or cover.premium_story_fingerprint != story_fingerprint
        or not re.fullmatch(r"[0-9a-f]{64}", digest)
    ):
        raise PermissionError("This cover is not the current reviewable preview")
    if cover.likeness_digest not in (None, digest):
        raise PermissionError("The approved preview cannot change")


def require_approved_anchor(job: IllustrationJob, cover: IllustrationJob) -> None:
    if (
        not job.likeness_review or job.scene_id == COVER or job.likeness_rejected
        or not cover.likeness_review or cover.likeness_rejected
        or cover.scene_id != COVER or cover.status != JobStatus.COMPLETED
        or not job.likeness_digest or cover.likeness_digest != job.likeness_digest
        or job.likeness_cover_job_id != cover.job_id
        or (job.owner_id, job.story_id) != (cover.owner_id, cover.story_id)
        or job.premium_manifest_fingerprint != cover.premium_manifest_fingerprint
        or job.premium_story_fingerprint != cover.premium_story_fingerprint
    ):
        raise PermissionError("Approved character reference is missing or stale")
