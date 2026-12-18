"""One-off cleanup of obsolete rendered test menus from before the database switch."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select, text

from app.crm.local_storage import _revision, supports_delete
from app.database.models import GeneratedFile, Menu

# Midnight Kyiv before the Dec 18 database change: deliberately excludes the
# entire rollover day, even if a file appears to have no database record.
CUTOFF = datetime(2026, 12, 17, 22, tzinfo=UTC)
RENDERED = re.compile(r"(?:inside_cmyk|outside_cmyk|preview_inside|preview_outside)\.jpg")
ORDER = re.compile(r"[1-9][0-9]{0,8}")
LIMIT = 100
SCAN_LIMIT = 20_000


class CleanupUnavailable(ValueError):
    pass


def _known_output(folder: str, name: str) -> bool:
    return bool(
        RENDERED.fullmatch(name)
        or name in {
            f"food_porn_menu_{folder}_{variant}.pdf" for variant in ("A3_print", "A4_home", "mobile")
        }
        or name == f"food_porn_recipe_sheet_{folder}.pdf"
    )


async def protected_orders_and_files(session, root: Path, *, lock=False) -> tuple[set[int], set[str]]:
    if lock and session.get_bind().dialect.name == "postgresql":
        await session.execute(text("SET LOCAL lock_timeout = '2s'"))
        # Keep current order/file registrations stable for the bounded cleanup.
        await session.execute(text("LOCK TABLE menus, generated_files IN SHARE MODE"))
    order_ids = set((await session.scalars(select(Menu.id))).all())
    linked = set()
    for path in (await session.scalars(select(GeneratedFile.path))).all():
        try:
            linked.add(Path(path).absolute().relative_to(root.absolute()).as_posix())
        except (TypeError, ValueError):
            continue
    return order_ids, linked


@contextmanager
def _generated(root: Path):
    if not supports_delete():
        raise CleanupUnavailable("Безопасная очистка недоступна в этой среде.")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    root_fd = os.open(root.resolve(), flags)
    try:
        device = os.fstat(root_fd).st_dev
        generated_fd = os.open("generated", flags, dir_fd=root_fd)
        try:
            if os.fstat(generated_fd).st_dev != device:
                raise CleanupUnavailable("Каталог не на рабочем томе.")
            yield generated_fd, device, flags
        finally:
            os.close(generated_fd)
    finally:
        os.close(root_fd)


def _eligible(info: os.stat_result, device: int) -> bool:
    return (
        stat.S_ISREG(info.st_mode) and info.st_dev == device and info.st_nlink == 1
        and info.st_mtime < CUTOFF.timestamp()
    )


def candidates(root: Path, protected: set[int], linked: set[str]) -> list[tuple[str, int, str]]:
    result = []
    examined = 0
    with _generated(root) as (folder_fd, device, flags):
        with os.scandir(folder_fd) as folders:
            for folder in folders:
                examined += 1
                if examined > SCAN_LIMIT:
                    raise CleanupUnavailable("Инвентаризация не завершена, очистка остановлена.")
                if not ORDER.fullmatch(folder.name) or int(folder.name) in protected:
                    continue
                if not folder.is_dir(follow_symlinks=False):
                    continue
                order_fd = os.open(folder.name, flags, dir_fd=folder_fd)
                try:
                    if os.fstat(order_fd).st_dev != device:
                        continue
                    with os.scandir(order_fd) as entries:
                        for entry in entries:
                            examined += 1
                            if examined > SCAN_LIMIT:
                                raise CleanupUnavailable("Инвентаризация не завершена, очистка остановлена.")
                            relative = f"generated/{folder.name}/{entry.name}"
                            if relative in linked or not _known_output(folder.name, entry.name):
                                continue
                            info = entry.stat(follow_symlinks=False)
                            if _eligible(info, device):
                                result.append((relative, info.st_size, _revision(info)))
                finally:
                    os.close(order_fd)
    return sorted(result, key=lambda row: (-row[1], row[0]))


def preview(rows: list[tuple[str, int, str]]) -> dict:
    batch = rows[:LIMIT]
    manifest = hashlib.sha256(json.dumps(batch, separators=(",", ":")).encode()).hexdigest()
    return {
        "manifest": manifest, "total_files": len(rows), "total_bytes": sum(row[1] for row in rows),
        "batch_files": len(batch), "batch_bytes": sum(row[1] for row in batch),
        "examples": [row[0] for row in batch[:5]],
    }


def remove_batch(root: Path, rows: list[tuple[str, int, str]]) -> dict:
    removed = reclaimed = skipped = 0
    with _generated(root) as (folder_fd, device, flags):
        for path, _, revision in rows[:LIMIT]:
            folder, order, name = path.split("/")
            if folder != "generated" or not ORDER.fullmatch(order) or not _known_output(order, name):
                skipped += 1
                continue
            try:
                order_fd = os.open(order, flags, dir_fd=folder_fd)
                try:
                    if os.fstat(order_fd).st_dev != device:
                        skipped += 1
                        continue
                    info = os.stat(name, dir_fd=order_fd, follow_symlinks=False)
                    if not _eligible(info, device) or _revision(info) != revision:
                        skipped += 1
                        continue
                    os.unlink(name, dir_fd=order_fd)
                    reclaimed += info.st_size
                    removed += 1
                finally:
                    os.close(order_fd)
            except OSError:
                skipped += 1
    return {"deleted": removed, "bytes": reclaimed, "skipped": skipped}
