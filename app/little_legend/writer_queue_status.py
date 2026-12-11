"""Compact writer status for an owner-facing next action."""
from sqlalchemy import func, select

from app.database.session import async_session_maker
from app.little_legend.writer_queue import JobStatus
from app.little_legend.writer_queue_store import writer_jobs


async def active_writer_chapters(*, owner_id: int, story_id: int) -> int:
    async with async_session_maker() as session:
        count = await session.scalar(select(func.count()).select_from(writer_jobs).where(
            writer_jobs.c.owner_id == owner_id, writer_jobs.c.story_id == story_id,
            writer_jobs.c.status.in_([JobStatus.QUEUED, JobStatus.RUNNING, JobStatus.RETRY_WAIT]),
        ))
    return int(count or 0)
