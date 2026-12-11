"""Owner-scoped Writer progress; queued is not the same as being written."""
from dataclasses import dataclass

from sqlalchemy import func, select

from app.database.session import async_session_maker
from app.little_legend.writer_queue import JobStatus
from app.little_legend.writer_queue_store import writer_jobs


@dataclass(frozen=True)
class WriterProgress:
    queued: int = 0
    running: int = 0
    retry: int = 0
    failed: int = 0
    completed: int = 0

    @property
    def active(self) -> int:
        return self.queued + self.running + self.retry

    @property
    def started(self) -> bool:
        return bool(self.active or self.failed or self.completed)

    def message(self) -> str:
        if self.running:
            return f"Пишутся главы: {self.running}. Повторно запускать не нужно."
        if self.failed:
            return "Не все главы написаны. Нужна проверка на стороне пилота. Книга сохранена."
        if self.active:
            return (
                f"Глав ждут запуска: {self.active}. На пилоте очередь запускается оператором. "
                "Данные сохранены, повторять запуск не нужно."
            )
        return ""


async def writer_progress(*, owner_id: int, story_id: int) -> WriterProgress:
    async with async_session_maker() as session:
        counts = dict((await session.execute(
            select(writer_jobs.c.status, func.count()).where(
                writer_jobs.c.owner_id == owner_id, writer_jobs.c.story_id == story_id,
            ).group_by(writer_jobs.c.status)
        )).all())
    return WriterProgress(
        queued=counts.get(JobStatus.QUEUED, 0),
        running=counts.get(JobStatus.RUNNING, 0),
        retry=counts.get(JobStatus.RETRY_WAIT, 0),
        failed=counts.get(JobStatus.FAILED, 0) + counts.get(JobStatus.CANCELLED, 0),
        completed=counts.get(JobStatus.COMPLETED, 0),
    )


async def active_writer_chapters(*, owner_id: int, story_id: int) -> int:
    return (await writer_progress(owner_id=owner_id, story_id=story_id)).active
