"""Durable, owner-scoped illustration jobs in Neon PostgreSQL.

Provider dispatch is fenced before a paid request. Dispatched jobs cannot be
reclaimed automatically after a crash, preventing ambiguous double billing.
"""
from __future__ import annotations

import secrets
from datetime import UTC, datetime

from pydantic import BaseModel, Field
from sqlalchemy import (
    BigInteger,
    Column,
    DateTime,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    insert,
    select,
    update,
)

from app.database.session import async_session_maker
from app.little_legend.pilot_cover import PILOT_COVER_SCENE_ID, cover_source
from app.little_legend.writer_queue import (
    JobPolicy,
    JobStatus,
    WriterJob,
    claim_job,
    finish_job,
)

illustration_metadata = MetaData()
illustration_jobs = Table(
    "little_legend_illustration_jobs", illustration_metadata,
    Column("job_id", String(120), primary_key=True),
    Column("story_id", Integer, nullable=False, index=True),
    Column("owner_id", BigInteger, nullable=False, index=True),
    Column("scene_id", String(100), nullable=False),
    Column("status", String(20), nullable=False, index=True),
    Column("payload", Text, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
)


class IllustrationJob(WriterJob):
    """Reuses the proven lease and dispatch state machine for paid image jobs."""

    premium_manifest_fingerprint: str | None = None
    premium_story_fingerprint: str | None = None
    premium_manifest_snapshot: dict | None = None
    premium_plan_snapshot: dict | None = None
    likeness_review: bool = False
    likeness_rejected: bool = False
    likeness_cover_job_id: str | None = None
    likeness_digest: str | None = None


class IllustrationQueuePolicy(BaseModel):
    max_scene_jobs: int = Field(default=40, ge=1, le=40)
    max_estimated_total_usd: float = Field(default=5, gt=0, le=50)


async def enqueue_illustration_jobs(
    *, story_id: int, owner_id: int, scene_ids: list[str],
    estimated_cost_usd: float = 0.05,
    policy: IllustrationQueuePolicy | None = None, include_pilot_cover: bool = False,
) -> list[str]:
    """Atomically enqueue one job per approved scene; never call AI here."""
    from app.little_legend.image_ai_consent import (
        configured_image_ai_disclosure,
        consent_allows_image_ai,
    )
    from app.little_legend.router import StoryDraft, stories

    policy = policy or IllustrationQueuePolicy()
    if not scene_ids or len(scene_ids) + int(include_pilot_cover) > policy.max_scene_jobs:
        raise ValueError("Invalid number of illustration scenes")
    if PILOT_COVER_SCENE_ID in scene_ids or len(set(scene_ids)) != len(scene_ids):
        raise ValueError("Duplicate scene IDs")
    if estimated_cost_usd <= 0 or (
        estimated_cost_usd * len(scene_ids) + (0.24 if include_pilot_cover else 0)
        > policy.max_estimated_total_usd
    ):
        raise ValueError("Illustration budget exceeds limit")
    now = datetime.now(UTC)
    async with async_session_maker() as session:
        raw = (await session.execute(select(stories.c.data).where(
            stories.c.id == story_id, stories.c.owner_id == owner_id,
        ).with_for_update())).scalar_one_or_none()
        if raw is None:
            raise ValueError("Story not found")
        draft = StoryDraft.model_validate_json(raw)
        if not consent_allows_image_ai(
            draft.image_ai_consent, configured_image_ai_disclosure(),
        ):
            raise PermissionError("Image AI consent is missing or outdated")
        if draft.manuscript is None or draft.graph is None:
            raise PermissionError("Approved manuscript and graph required")
        from app.little_legend.art_preflight import require_book_art_ready

        require_book_art_ready(draft)
        expected = {node.id for node in draft.graph.nodes}
        chapters = {c.scene_id: c for c in draft.manuscript.chapters}
        if (set(scene_ids) != expected or set(chapters) != expected
                or not draft.manuscript.parent_approved
                or any(not c.approved for c in chapters.values())):
            raise PermissionError("Complete approved manuscript required")
        existing = (await session.execute(
            select(illustration_jobs.c.payload).where(
                illustration_jobs.c.story_id == story_id,
                illustration_jobs.c.owner_id == owner_id,
            )
        )).scalars().all()
        if any(not IllustrationJob.model_validate_json(raw).likeness_rejected for raw in existing):
            raise PermissionError("Illustration batch already exists")
        ids = []
        requested = [PILOT_COVER_SCENE_ID, *scene_ids] if include_pilot_cover else scene_ids
        for scene_id in requested:
            is_cover = scene_id == PILOT_COVER_SCENE_ID
            source_id = cover_source(draft).id if is_cover else scene_id
            job = IllustrationJob(
                job_id="lli_" + secrets.token_urlsafe(24),
                story_id=story_id, owner_id=owner_id,
                scene_id=scene_id, expected_revision=chapters[source_id].revision,
                estimated_cost_usd=0.24 if is_cover else estimated_cost_usd,
            )
            await session.execute(insert(illustration_jobs).values(
                job_id=job.job_id, story_id=story_id, owner_id=owner_id,
                scene_id=scene_id, status=job.status.value,
                payload=job.model_dump_json(), created_at=now, updated_at=now,
            ))
            ids.append(job.job_id)
        await session.commit()
    return ids


async def enqueue_premium_illustration_jobs(
    *, manifest, plan, review_cover_id: str | None = None,
    review_digest: str | None = None, reject: bool = False,
) -> list[str]:
    """Stage only the personalized cover first in the likeness rollout.

    An explicit, version-bound approval atomically unlocks the missing scenes.
    Rejection archives only the completed cover; costs and job history remain.
    """
    from app.little_legend.art_preflight import require_book_art_ready
    from app.little_legend.image_ai_consent import (
        configured_image_ai_disclosure,
        consent_allows_image_ai,
    )
    from app.little_legend.likeness_review import (
        COVER,
        likeness_enabled,
        require_reviewable_cover,
        require_shared_photo,
    )
    from app.little_legend.premium_batch_manifest import PremiumBatchManifest
    from app.little_legend.premium_queue_safety import require_premium_batch_ready
    from app.little_legend.premium_visual_contract import BookVisualPlan
    from app.little_legend.router import StoryDraft, stories

    if not isinstance(manifest, PremiumBatchManifest) or not isinstance(plan, BookVisualPlan):
        raise TypeError("Validated premium manifest and plan are required")
    now = datetime.now(UTC)
    async with async_session_maker() as session:
        raw = (await session.execute(select(stories.c.data).where(
            stories.c.id == manifest.story_id,
            stories.c.owner_id == manifest.owner_id,
        ).with_for_update())).scalar_one_or_none()
        if raw is None:
            raise ValueError("Story not found")
        draft = StoryDraft.model_validate_json(raw)
        if not consent_allows_image_ai(
            draft.image_ai_consent, configured_image_ai_disclosure(),
        ):
            raise PermissionError("Image AI consent is missing or outdated")
        require_book_art_ready(draft)
        if draft.graph is None or draft.manuscript is None:
            raise PermissionError("Approved manuscript and graph required")
        fingerprint = require_premium_batch_ready(
            manifest=manifest, plan=plan, graph=draft.graph,
            manuscript=draft.manuscript, owner_id=manifest.owner_id,
            story_id=manifest.story_id,
        )
        mode = likeness_enabled()
        if (review_cover_id is not None or review_digest is not None or reject) and not mode:
            raise PermissionError("Likeness review is disabled")
        if mode:
            require_shared_photo(manifest)
            await _check_likeness_photo(
                session, owner_id=manifest.owner_id, story_id=manifest.story_id,
                reference_id=plan.cover_reference_id, now=now,
            )
        rows = (await session.execute(select(illustration_jobs.c.payload).where(
            illustration_jobs.c.story_id == manifest.story_id,
            illustration_jobs.c.owner_id == manifest.owner_id,
        ))).scalars().all()
        jobs = [IllustrationJob.model_validate_json(row) for row in rows]
        active = [job for job in jobs if not job.likeness_rejected]
        requests = manifest.requests
        cover = None
        if mode and review_cover_id is not None:
            matches = [job for job in jobs if job.job_id == review_cover_id]
            if len(matches) != 1 or not review_digest:
                raise PermissionError("No current likeness preview to review")
            cover = matches[0]
            if reject and cover.likeness_rejected:
                return []
            require_reviewable_cover(
                cover, manifest=manifest, cover_id=review_cover_id,
                digest=review_digest, story_fingerprint=fingerprint,
            )
            if reject:
                if len(active) != 1 or cover.likeness_digest is not None:
                    raise PermissionError("A released illustration series cannot be rejected")
                cover = cover.model_copy(update={"likeness_rejected": True})
                await session.execute(update(illustration_jobs).where(
                    illustration_jobs.c.job_id == cover.job_id,
                ).values(payload=cover.model_dump_json(), updated_at=now))
                await session.commit()
                return []
            if cover.likeness_digest is not None:
                return [job.job_id for job in active]
            if len(active) != 1:
                raise PermissionError("Unexpected jobs alongside the review cover")
            cover = cover.model_copy(update={"likeness_digest": review_digest})
            await session.execute(update(illustration_jobs).where(
                illustration_jobs.c.job_id == cover.job_id,
            ).values(payload=cover.model_dump_json(), updated_at=now))
            requests = requests[1:]
        elif active:
            if mode and all(
                job.likeness_review and job.premium_manifest_fingerprint == manifest.fingerprint
                and job.premium_story_fingerprint == fingerprint for job in active
            ):
                return [job.job_id for job in active]
            raise PermissionError("Illustration batch already exists")
        elif mode:
            rejected_cost = sum(round(job.estimated_cost_usd * 1_000_000) for job in jobs)
            if rejected_cost + manifest.total_estimated_micro_usd > manifest.max_budget_micro_usd:
                raise PermissionError("Another attempt would exceed the book budget")
            requests = tuple(request for request in requests if request.moment_id == COVER)
        ids = [cover.job_id] if cover else []
        for request in requests:
            job = IllustrationJob(
                job_id="lli_" + secrets.token_urlsafe(24),
                story_id=manifest.story_id, owner_id=manifest.owner_id,
                scene_id=request.moment_id,
                expected_revision=request.expected_revision,
                estimated_cost_usd=request.estimated_micro_usd / 1_000_000,
                premium_manifest_fingerprint=manifest.fingerprint,
                premium_story_fingerprint=fingerprint,
                premium_manifest_snapshot=manifest.model_dump(mode="json"),
                premium_plan_snapshot=plan.model_dump(mode="json"),
                likeness_review=mode,
                likeness_cover_job_id=cover.job_id if cover else None,
                likeness_digest=cover.likeness_digest if cover else None,
            )
            await session.execute(insert(illustration_jobs).values(
                job_id=job.job_id, story_id=job.story_id, owner_id=job.owner_id,
                scene_id=job.scene_id, status=job.status.value,
                payload=job.model_dump_json(), created_at=now, updated_at=now,
            ))
            ids.append(job.job_id)
        await session.commit()
    return ids


async def _check_likeness_photo(session, *, owner_id, story_id, reference_id, now) -> None:
    """Serialize queue/dispatch with withdrawal and validate live source metadata."""
    from app.little_legend.neon_photo_vault import photo_assets
    from app.little_legend.neon_premium_photo_consent import premium_photo_consents
    from app.little_legend.premium_photo_consent import (
        PremiumPhotoConsent,
        configured_premium_photo_disclosure,
        premium_photo_consent_allows_transfer,
    )
    from app.little_legend.secure_vault import AssetState

    consent = (await session.execute(select(premium_photo_consents).where(
        premium_photo_consents.c.owner_id == owner_id,
        premium_photo_consents.c.story_id == story_id,
    ).with_for_update())).mappings().one_or_none()
    if not consent or not premium_photo_consent_allows_transfer(
        PremiumPhotoConsent(
            active=consent["withdrawn_at"] is None, provider=consent["provider"],
            notice_snapshot=consent["notice_snapshot"], accepted_at=consent["accepted_at"],
            withdrawn_at=consent["withdrawn_at"],
        ), configured_premium_photo_disclosure(),
    ):
        raise PermissionError("Current photo consent required")
    source = (await session.execute(select(photo_assets.c.asset_id).where(
        photo_assets.c.owner_id == owner_id, photo_assets.c.story_id == story_id,
        photo_assets.c.asset_id == reference_id, photo_assets.c.state == AssetState.STORED.value,
        photo_assets.c.expires_at > now,
    ).with_for_update())).scalar_one_or_none()
    if not source:
        raise PermissionError("Photo is missing, expired, or withdrawn")


async def recover_undispatched_pilot_cover(*, story_id: int, chapter_count: int) -> bool:
    """Return a preflight-only cover lease, never an ambiguous provider call.

    Provider dispatch stamps the job in the same transaction as its effect and
    budget reservations. A row lock prevents racing that durable fence.
    """
    if story_id <= 0 or not 1 <= chapter_count <= 4:
        raise ValueError("Invalid pilot recovery scope")
    now = datetime.now(UTC)
    async with async_session_maker() as session:
        rows = (await session.execute(
            select(illustration_jobs)
            .where(illustration_jobs.c.story_id == story_id)
            .order_by(illustration_jobs.c.job_id)
            .limit(chapter_count + 2)
            .with_for_update()
        )).mappings().all()
        if len(rows) != chapter_count + 1:
            raise PermissionError("Unexpected pilot illustration batch")
        jobs = [(row, IllustrationJob.model_validate_json(row["payload"])) for row in rows]
        if any(
            job.story_id != story_id or job.job_id != row["job_id"]
            or job.owner_id != row["owner_id"] or job.scene_id != row["scene_id"]
            or job.status.value != row["status"] or job.premium_manifest_fingerprint is not None
            for row, job in jobs
        ) or len({job.owner_id for _, job in jobs}) != 1:
            raise PermissionError("Unexpected pilot illustration scope")
        covers = [job for _, job in jobs if job.scene_id == PILOT_COVER_SCENE_ID]
        if len(covers) != 1 or any(
            job.status != JobStatus.QUEUED or job.attempt != 0
            or job.provider_dispatched_at is not None
            for _, job in jobs if job.scene_id != PILOT_COVER_SCENE_ID
        ):
            raise PermissionError("Other pilot images are not fresh")
        cover = covers[0]
        if cover.provider_dispatched_at is not None:
            raise PermissionError("A possibly billable cover cannot be retried")
        if cover.status == JobStatus.QUEUED and cover.attempt == 0:
            return False
        if (
            cover.status != JobStatus.RUNNING or cover.attempt != 1
            or cover.lease_expires_at is None or cover.lease_expires_at > now
        ):
            raise PermissionError("Cover cannot be recovered from this lease state")
        fresh = cover.model_copy(update={
            "status": JobStatus.QUEUED, "attempt": 0, "lease_token": None,
            "lease_expires_at": None, "retry_after": None, "error_code": None,
        })
        await session.execute(update(illustration_jobs).where(
            illustration_jobs.c.job_id == cover.job_id,
            illustration_jobs.c.story_id == story_id,
            illustration_jobs.c.owner_id == cover.owner_id,
        ).values(status=fresh.status.value, payload=fresh.model_dump_json(), updated_at=now))
        await session.commit()
        return True


async def snapshot_pilot_illustrations(
    *, story_id: int, expected_count: int, require_cover: bool = False,
) -> tuple[str, ...]:
    """Require an exact fresh batch rather than processing an arbitrary queue."""
    async with async_session_maker() as session:
        rows = (await session.execute(
            select(illustration_jobs.c.job_id, illustration_jobs.c.status, illustration_jobs.c.scene_id)
            .where(illustration_jobs.c.story_id == story_id)
            .order_by(illustration_jobs.c.created_at, illustration_jobs.c.job_id)
            .limit(expected_count + 1)
        )).all()
    if len(rows) != expected_count or any(
        status != JobStatus.QUEUED.value for _, status, _ in rows
    ):
        raise PermissionError("Pilot requires exactly the authorized fresh batch")
    covers = [job_id for job_id, _, scene in rows if scene == PILOT_COVER_SCENE_ID]
    if len(covers) != int(require_cover):
        raise PermissionError("Pilot cover is missing or outside the authorized scope")
    return tuple(covers + [
        job_id for job_id, _, scene in rows if scene != PILOT_COVER_SCENE_ID
    ])


async def claim_next_illustration_job(
    policy: JobPolicy, *, story_id: int | None = None, job_id: str | None = None,
) -> IllustrationJob | None:
    if (story_id is None) != (job_id is None):
        raise ValueError("Scoped claim requires both story and job")
    now = datetime.now(UTC)
    query = select(illustration_jobs)
    if story_id is None:
        query = query.where(illustration_jobs.c.status.in_([
            JobStatus.QUEUED.value, JobStatus.RETRY_WAIT.value, JobStatus.RUNNING.value,
        ]), illustration_jobs.c.scene_id != PILOT_COVER_SCENE_ID)
    else:
        query = query.where(
            illustration_jobs.c.story_id == story_id,
            illustration_jobs.c.job_id == job_id,
            illustration_jobs.c.status == JobStatus.QUEUED.value,
        )
    async with async_session_maker() as session:
        rows = (await session.execute(
            query.order_by(illustration_jobs.c.created_at)
            .with_for_update(skip_locked=True).limit(50)
        )).mappings().all()
        for row in rows:
            job = IllustrationJob.model_validate_json(row["payload"])
            if story_id is not None and (
                job.story_id != story_id or job.job_id != job_id
                or job.owner_id != row["owner_id"] or job.attempt != 0
                or job.scene_id != row["scene_id"]
            ):
                raise PermissionError("Scoped image job does not match a fresh queue record")
            if job.premium_manifest_fingerprint is not None:
                # The legacy worker cannot safely dispatch per-moment premium art.
                continue
            try:
                claimed = claim_job(
                    job, token=secrets.token_urlsafe(32), policy=policy, now=now,
                )
            except (ValueError, PermissionError):
                continue
            await session.execute(update(illustration_jobs).where(
                illustration_jobs.c.job_id == job.job_id,
            ).values(
                status=claimed.status.value,
                payload=claimed.model_dump_json(), updated_at=now,
            ))
            await session.commit()
            return IllustrationJob.model_validate(claimed)
        await session.commit()
    return None


async def fence_illustration_dispatch(
    *, job_id: str, owner_id: int, token: str,
    expected_art_fingerprint: str | None = None,
) -> IllustrationJob:
    """Persist dispatch marker BEFORE invoking any billable image provider."""
    now = datetime.now(UTC)
    async with async_session_maker() as session:
        raw = (await session.execute(
            select(illustration_jobs.c.payload).where(
                illustration_jobs.c.job_id == job_id,
                illustration_jobs.c.owner_id == owner_id,
            ).with_for_update()
        )).scalar_one_or_none()
        if raw is None:
            raise ValueError("Illustration job not found")
        job = IllustrationJob.model_validate_json(raw)
        if job.premium_manifest_fingerprint is not None:
            raise PermissionError("Premium dispatch requires a premium-aware fence")
        if (job.status != JobStatus.RUNNING or job.lease_token != token
                or job.lease_expires_at is None or job.lease_expires_at <= now
                or job.provider_dispatched_at is not None):
            raise PermissionError("Invalid or already dispatched illustration lease")
        # Recheck under the story row lock immediately before a billable call.
        # A revoked consent or edited chapter must block dispatch even when
        # the worker loaded an older snapshot.
        from app.little_legend.image_ai_consent import (
            configured_image_ai_disclosure,
            consent_allows_image_ai,
        )
        from app.little_legend.router import StoryDraft, stories

        story_raw = (await session.execute(select(stories.c.data).where(
            stories.c.id == job.story_id,
            stories.c.owner_id == owner_id,
        ).with_for_update())).scalar_one_or_none()
        if story_raw is None:
            raise PermissionError("Story was deleted or ownership changed")
        draft = StoryDraft.model_validate_json(story_raw)
        if not consent_allows_image_ai(
            draft.image_ai_consent, configured_image_ai_disclosure(),
        ):
            raise PermissionError("Image AI consent was revoked")
        if draft.graph is None or draft.manuscript is None:
            raise PermissionError("Approved story is unavailable")
        source_id = (cover_source(draft).id if job.scene_id == PILOT_COVER_SCENE_ID
                     else job.scene_id)
        chapter = next((
            chapter for chapter in draft.manuscript.chapters
            if chapter.scene_id == source_id
        ), None)
        if (not draft.manuscript.parent_approved or chapter is None
                or not chapter.approved
                or chapter.revision != job.expected_revision
                or source_id not in {node.id for node in draft.graph.nodes}):
            raise PermissionError("Story approval or revision changed")
        # Parent edits may invalidate the visual identity or another chapter
        # after queueing. Revalidate the entire book under the story row lock
        # immediately before the irreversible paid-provider dispatch fence.
        from app.little_legend.art_preflight import require_book_art_ready

        require_book_art_ready(draft)
        if expected_art_fingerprint is not None:
            from app.little_legend.art_dispatch_snapshot import (
                art_dispatch_fingerprint,
            )

            actual_fingerprint = art_dispatch_fingerprint(draft, job.scene_id)
            if actual_fingerprint != expected_art_fingerprint:
                raise PermissionError(
                    "Art context changed after worker snapshot; dispatch cancelled"
                )
        from app.little_legend.production_effect_ledger import EffectKind
        from app.little_legend.worker_ai_fence import fence_worker_ai_effect

        await fence_worker_ai_effect(
            session, job=job, kind=EffectKind.ILLUSTRATION_AI,
        )
        job = job.model_copy(update={"provider_dispatched_at": now})
        await session.execute(update(illustration_jobs).where(
            illustration_jobs.c.job_id == job_id,
        ).values(payload=job.model_dump_json(), updated_at=now))
        await session.commit()
    return job


async def complete_illustration_job(
    *, job_id: str, owner_id: int, token: str,
    success: bool, policy: JobPolicy,
    actual_micro_usd: int | None = None,
    provider_reference: str | None = None,
) -> IllustrationJob:
    now = datetime.now(UTC)
    async with async_session_maker() as session:
        raw = (await session.execute(
            select(illustration_jobs.c.payload).where(
                illustration_jobs.c.job_id == job_id,
                illustration_jobs.c.owner_id == owner_id,
            ).with_for_update()
        )).scalar_one_or_none()
        if raw is None:
            raise ValueError("Illustration job not found")
        job = IllustrationJob.model_validate_json(raw)
        if job.provider_dispatched_at is None:
            raise PermissionError("Provider dispatch was not fenced")
        changed = finish_job(
            job, token=token, success=success, policy=policy,
            retryable=False, now=now,
        )
        from app.little_legend.production_effect_ledger import EffectKind
        from app.little_legend.worker_charge_receipts import (
            settle_worker_receipt,
            validate_provider_receipt,
        )

        has_receipt = validate_provider_receipt(
            actual_micro_usd=actual_micro_usd,
            provider_reference=provider_reference,
        )
        if has_receipt:
            if not success:
                raise ValueError("Cannot settle failed provider result")
            await settle_worker_receipt(
                session,
                job=job,
                kind=EffectKind.ILLUSTRATION_AI,
                actual_micro_usd=actual_micro_usd,
                provider_reference=provider_reference,
            )
        await session.execute(update(illustration_jobs).where(
            illustration_jobs.c.job_id == job_id,
        ).values(
            status=changed.status.value, payload=changed.model_dump_json(),
            updated_at=now,
        ))
        await session.commit()
    return IllustrationJob.model_validate(changed)


async def list_owner_illustration_jobs(
    *, story_id: int, owner_id: int,
) -> list[IllustrationJob]:
    """Return only metadata for this owner's story; never expose lease tokens."""
    from app.little_legend.router import stories

    async with async_session_maker() as session:
        owned = (await session.execute(select(stories.c.id).where(
            stories.c.id == story_id, stories.c.owner_id == owner_id,
        ))).scalar_one_or_none()
        if owned is None:
            raise ValueError("Story not found")
        rows = (await session.execute(select(illustration_jobs.c.payload).where(
            illustration_jobs.c.story_id == story_id,
            illustration_jobs.c.owner_id == owner_id,
        ).order_by(illustration_jobs.c.created_at))).scalars().all()
    jobs = [IllustrationJob.model_validate_json(raw) for raw in rows]
    return [job for job in jobs if not job.likeness_rejected]
