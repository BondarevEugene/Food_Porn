"""Owner diagnostics: read the minimum needed, return only status metadata."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.crm.models import Audit
from app.little_legend.illustration_queue_store import IllustrationJob, illustration_jobs
from app.little_legend.pilot_cover import PILOT_COVER_SCENE_ID, cover_source
from app.little_legend.pilot_pdf_delivery import pilot_delivery_identity
from app.little_legend.pilot_pdf_events import ACTOR, audit_action
from app.little_legend.production_effect_ledger import EffectStatus, production_effects
from app.little_legend.release_manifest_store import release_manifests
from app.little_legend.router import StoryDraft, stories
from app.little_legend.writer_queue import JobStatus, WriterJob
from app.little_legend.writer_queue_store import writer_jobs


@dataclass(frozen=True)
class Stage:
    name: str
    status: str
    detail: str


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _latest(jobs: list[WriterJob]) -> list[WriterJob]:
    seen = {}
    for job in jobs:
        seen.setdefault(job.scene_id, job)
    return list(seen.values())


def _queue_stage(
    name: str, jobs: list[WriterJob], *, done: int, expected: int, unit: str,
    now: datetime,
) -> Stage:
    counts = Counter(job.status for job in jobs)
    detail = f"{done} из {expected} {unit}"
    unresolved_dispatch = any(
        job.provider_dispatched_at and (
            job.status in {JobStatus.FAILED, JobStatus.CANCELLED, JobStatus.RETRY_WAIT}
            or (
                job.status == JobStatus.RUNNING and job.lease_expires_at
                and _utc(job.lease_expires_at) <= now
            )
        ) for job in jobs
    )
    if unresolved_dispatch:
        return Stage(name, "check", f"{detail}. Сверьте вызов AI; не запускайте повтор вслепую.")
    if counts[JobStatus.FAILED]:
        return Stage(name, "error", f"{detail}. Есть ошибки; проверьте логи {name}.")
    if expected and done == expected:
        return Stage(name, "done", detail)
    if not expected:
        return Stage(name, "waiting", "Пока нет утверждённого состава глав.")
    if any(
        job.status == JobStatus.RUNNING and job.lease_expires_at
        and _utc(job.lease_expires_at) <= now for job in jobs
    ):
        return Stage(name, "check", f"{detail}. Время выполнения истекло; проверьте воркер.")
    if counts[JobStatus.RUNNING]:
        return Stage(name, "active", f"{detail}. Есть задания в работе.")
    if counts[JobStatus.RETRY_WAIT]:
        return Stage(name, "check", f"{detail}. Задание ожидает решения по повтору.")
    if counts[JobStatus.QUEUED]:
        return Stage(name, "waiting", f"{detail}. Очередь: {counts[JobStatus.QUEUED]}.")
    return Stage(name, "waiting", f"{detail}. Активных заданий нет.")


def describe_book(
    draft: StoryDraft, writers: list[WriterJob], art: list[IllustrationJob], *,
    pilot: bool, release: str | None, outcome: str | None, now: datetime,
) -> list[Stage]:
    expected = {node.id for node in draft.graph.nodes} if draft.graph else set()
    manuscript = draft.manuscript
    chapters = {
        chapter.scene_id: chapter for chapter in (manuscript.chapters if manuscript else [])
        if chapter.scene_id in expected
    }
    approved = sum(chapter.approved for chapter in chapters.values())
    approved_book = bool(
        expected and approved == len(expected) and manuscript and manuscript.parent_approved
    )
    writer = _queue_stage(
        "Writer", _latest([j for j in writers if j.scene_id in expected
                           and (not draft.writer_job_ids
                                or draft.writer_job_ids.get(j.scene_id) == j.job_id)]),
        done=len(chapters), expected=len(expected), unit="глав написано", now=now,
    )
    if writer.status == "done" and not approved_book:
        writer = Stage(
            "Writer", "check", f"Главы написаны. Утверждено {approved} из {len(expected)}; "
            "проверьте итоговое утверждение рукописи.",
        )
    image_revisions = {scene: c.revision for scene, c in chapters.items()}
    image_expected = set(expected)
    if pilot and expected:
        image_expected.add(PILOT_COVER_SCENE_ID)
        anchor = cover_source(draft).id
        if anchor in image_revisions:
            image_revisions[PILOT_COVER_SCENE_ID] = image_revisions[anchor]
    allowed = _latest([
        j for j in art if j.scene_id in image_expected
        and (j.expected_revision == image_revisions.get(j.scene_id)
             or j.status != JobStatus.COMPLETED and j.scene_id not in image_revisions)
        and (not pilot or j.premium_manifest_fingerprint is None)
    ])
    images = sum(j.status == JobStatus.COMPLETED for j in allowed)
    illustrator = _queue_stage(
        "Illustrator", allowed, done=images, expected=len(image_expected),
        unit="изображений актуальной версии", now=now,
    )
    if not approved_book and illustrator.status == "waiting":
        illustrator = Stage("Illustrator", "waiting", "Сначала утвердите рукопись.")
    if outcome in {"sent", "delivery_unconfirmed", "delivery_reserved"} or release in {"ready", "sending", "sent", "uncertain"}:
        pdf = Stage("PDF", "done", "Сборка подтверждена.")
    elif outcome == "pdf_error":
        pdf = Stage("PDF", "error", "Последняя сборка не удалась. Проверьте PDF-сервис и бакет.")
    elif outcome == "not_ready":
        pdf = Stage("PDF", "check", "Сборщик не принял материалы. Проверьте утверждения и версии файлов.")
    elif approved_book and illustrator.status == "done":
        pdf = Stage("PDF", "waiting", "Входные материалы готовы, запись о сборке отсутствует.")
    else:
        pdf = Stage("PDF", "waiting", "Ожидает утверждённый текст и актуальные изображения.")
    if outcome == "sent" or release == "sent":
        delivery = Stage("Telegram", "done", "Telegram подтвердил отправку.")
    elif outcome == "delivery_unconfirmed" or release in {"sending", "uncertain"}:
        delivery = Stage("Telegram", "check", "Подтверждения нет. Сверьте чат до повторной отправки.")
    else:
        delivery = Stage("Telegram", "waiting", "Нет записи о доставке этой версии.")
    return [Stage("Bot", "done", "Карточка книги есть в базе. Это не проверка доступности бота."),
            writer, illustrator, pdf, delivery]


async def load_book_diagnostics(
    session: AsyncSession, story_id: int, *, pilot: bool, owner_id: int | None = None,
) -> dict | None:
    query = select(stories.c.owner_id, stories.c.data, stories.c.updated_at).where(
        stories.c.id == story_id,
    )
    if owner_id is not None:
        query = query.where(stories.c.owner_id == owner_id)
    row = (await session.execute(query)).one_or_none()
    if row is None:
        return None
    owner_id, raw, story_updated = row
    draft = StoryDraft.model_validate_json(raw)

    async def load_jobs(table):
        result = await session.scalars(
            select(table.c.payload).where(table.c.story_id == story_id, table.c.owner_id == owner_id)
            .order_by(table.c.updated_at.desc(), table.c.job_id.desc()).limit(240)
        )
        return result.all()

    writers = [WriterJob.model_validate_json(raw) for raw in await load_jobs(writer_jobs)]
    art = [IllustrationJob.model_validate_json(raw) for raw in await load_jobs(illustration_jobs)]
    release = (await session.execute(select(release_manifests.c.status, release_manifests.c.created_at)
                                     .where(release_manifests.c.story_id == story_id,
                                            release_manifests.c.owner_id == owner_id))).one_or_none()
    event = (await session.execute(
        select(Audit.details, Audit.created_at).where(
            Audit.actor == ACTOR, Audit.action == audit_action(story_id),
        ).order_by(Audit.created_at.desc(), Audit.id.desc()).limit(1)
    )).one_or_none() if pilot else None
    event_details = event[0] if event and _utc(event[1]) >= _utc(story_updated) else {}
    release_status = release[0] if release and _utc(release[1]) >= _utc(story_updated) else None
    outcome = event_details.get("outcome")
    if pilot:
        key = pilot_delivery_identity(owner_id=owner_id, story_id=story_id)["effect_key"]
        effect = (await session.execute(
            select(production_effects.c.status, production_effects.c.updated_at).where(
                production_effects.c.effect_key == key,
                production_effects.c.owner_id == owner_id,
                production_effects.c.story_id == story_id,
            )
        )).one_or_none()
        if effect:
            if effect.status == EffectStatus.CONFIRMED and _utc(effect.updated_at) >= _utc(story_updated):
                outcome = "sent"
            elif effect.status == EffectStatus.RESERVED:
                outcome = "delivery_reserved"
            else:
                outcome = "delivery_unconfirmed"
    now = datetime.now(UTC)
    stages = describe_book(
        draft, writers, art, pilot=pilot, release=release_status,
        outcome=outcome, now=now,
    )
    return {
        "story_id": story_id, "checked_at": now, "stages": stages,
        "first_blocker": next((stage.name for stage in stages if stage.status != "done"), None),
    }
