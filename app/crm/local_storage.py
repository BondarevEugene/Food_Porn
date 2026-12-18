"""Bounded, read-only inventory of this service's managed Railway directories."""

from __future__ import annotations

import hashlib
import os
import re
import stat
from datetime import UTC, datetime
from pathlib import Path

ROOTS = ("uploads", "generated", "miniapp_jobs", "cache", "demo")
GROUPS = {"menu": "Меню", "gift": "Коллажи / видео", "shared": "Общие и служебные"}
SCAN_LIMIT = 20_000
PAGE_SIZE = 30
_PRINT_PDF = re.compile(r"generated/([1-9][0-9]{0,8})/food_porn_menu_\1_(?:A3_print|A4_home|mobile)\.pdf")


_RECIPE_PDF = re.compile(r"generated/([1-9][0-9]{0,8})/food_porn_recipe_sheet_\1\.pdf")


def is_menu_document(path: str) -> bool:
    return bool(_PRINT_PDF.fullmatch(path) or _RECIPE_PDF.fullmatch(path))


def print_pdf_order(path: str) -> int | None:
    match = _PRINT_PDF.fullmatch(path)
    return int(match[1]) if match else None


def supports_delete() -> bool:
    return (
        hasattr(os, "O_DIRECTORY") and hasattr(os, "O_NOFOLLOW")
        and all(operation in os.supports_dir_fd for operation in (os.open, os.stat, os.unlink))
    )


def _revision(info: os.stat_result) -> str:
    values = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
    return hashlib.sha256(repr(values).encode("ascii")).hexdigest()


def delete_print_pdf(root: Path, path: str, revision: str) -> int:
    """Remove one exact print PDF on the mounted volume, never following links."""
    if not supports_delete() or print_pdf_order(path) is None:
        raise PermissionError("Not a managed print PDF")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    folder, order, name = path.split("/")
    root_fd = os.open(root.resolve(), flags)
    try:
        device = os.fstat(root_fd).st_dev
        generated_fd = os.open(folder, flags, dir_fd=root_fd)
        try:
            if os.fstat(generated_fd).st_dev != device:
                raise PermissionError("Not on the managed volume")
            order_fd = os.open(order, flags, dir_fd=generated_fd)
            try:
                if os.fstat(order_fd).st_dev != device:
                    raise PermissionError("Not on the managed volume")
                info = os.stat(name, dir_fd=order_fd, follow_symlinks=False)
                if not stat.S_ISREG(info.st_mode) or info.st_dev != device or info.st_nlink != 1:
                    raise PermissionError("Not a regular managed file")
                if _revision(info) != revision:
                    raise FileExistsError("File changed after listing")
                os.unlink(name, dir_fd=order_fd)
                return info.st_size
            finally:
                os.close(order_fd)
        finally:
            os.close(generated_fd)
    finally:
        os.close(root_fd)


def _group(parts: tuple[str, ...]) -> str:
    if parts[0] == "miniapp_jobs" or (len(parts) > 1 and parts[1] == "wallpapers"):
        return "gift"
    if parts[0] in {"uploads", "generated"} and len(parts) > 1 and parts[1].isascii() and parts[1].isdecimal():
        return "menu"
    return "shared"


def inventory(root: Path, *, page: int = 1, search: str = "", category: str = "all", sort: str = "size") -> dict:
    """Return only metadata. Paths supplied by callers are never used for access."""
    root = root.resolve()
    device = root.stat().st_dev
    counters = {key: {"id": key, "label": label, "bytes": 0, "files": 0} for key, label in GROUPS.items()}
    stack = [root / name for name in reversed(ROOTS)]
    matches = []
    errors = examined = 0
    truncated = False
    needle = search.strip().casefold()
    while stack and not truncated:
        directory = stack.pop()
        try:
            info = directory.stat(follow_symlinks=False)
            if not stat.S_ISDIR(info.st_mode) or info.st_dev != device or not directory.resolve().is_relative_to(root):
                errors += 1
                continue
            with os.scandir(directory) as entries:
                for entry in entries:
                    if examined >= SCAN_LIMIT:
                        truncated = True
                        break
                    examined += 1
                    try:
                        info = entry.stat(follow_symlinks=False)
                    except OSError:
                        errors += 1
                        continue
                    if info.st_dev != device or stat.S_ISLNK(info.st_mode):
                        continue
                    path = Path(entry.path)
                    if stat.S_ISDIR(info.st_mode):
                        stack.append(path)
                    elif stat.S_ISREG(info.st_mode):
                        relative = path.relative_to(root)
                        kind = _group(relative.parts)
                        group = counters[kind]
                        group["bytes"] += info.st_size
                        group["files"] += 1
                        display_path = relative.as_posix()
                        if category in {"all", kind} and needle in display_path.casefold():
                            revision = (
                                _revision(info)
                                if info.st_nlink == 1 and print_pdf_order(display_path) and supports_delete()
                                else None
                            )
                            matches.append((display_path, kind, info.st_size, info.st_mtime, revision))
        except FileNotFoundError:
            # Product folders are lazy-created. A disappearing nested directory
            # during a scan is different: totals are no longer authoritative.
            if directory.parent != root:
                errors += 1
        except OSError:
            errors += 1
    if sort == "oldest":
        matches.sort(key=lambda row: (row[3], row[0]))
    else:
        matches.sort(key=lambda row: (-(row[3] if sort == "date" else row[2]), row[0]))
    total = len(matches)
    page = min(page, max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE))
    offset = (page - 1) * PAGE_SIZE
    return {
        "bot_id": "food_porn",
        "status": "partial" if truncated or errors else "ok",
        "truncated": truncated,
        "groups": list(counters.values()),
        "used_bytes": sum(group["bytes"] for group in counters.values()),
        "file_count": sum(group["files"] for group in counters.values()),
        "page": page,
        "limit": PAGE_SIZE,
        "total": total,
        "matched_bytes": sum(row[2] for row in matches),
        "items": [
            {
                "path": path, "category": kind, "bytes": size,
                "modified_at": datetime.fromtimestamp(mtime, UTC).isoformat(),
                "delete_revision": revision,
            }
            for path, kind, size, mtime, revision in matches[offset:offset + PAGE_SIZE]
        ],
    }
