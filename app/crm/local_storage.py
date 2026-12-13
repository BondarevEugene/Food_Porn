"""Bounded, read-only inventory of this service's managed Railway directories."""

from __future__ import annotations

import os
import stat
from datetime import UTC, datetime
from pathlib import Path

ROOTS = ("uploads", "generated", "miniapp_jobs", "cache", "demo")
GROUPS = {"menu": "Меню", "gift": "Коллажи / видео", "shared": "Общие и служебные"}
SCAN_LIMIT = 20_000
PAGE_SIZE = 30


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
                            matches.append((display_path, kind, info.st_size, info.st_mtime))
        except FileNotFoundError:
            # Product folders are lazy-created. A disappearing nested directory
            # during a scan is different: totals are no longer authoritative.
            if directory.parent != root:
                errors += 1
        except OSError:
            errors += 1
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
        "items": [
            {"path": path, "category": kind, "bytes": size, "modified_at": datetime.fromtimestamp(mtime, UTC).isoformat()}
            for path, kind, size, mtime in matches[offset:offset + PAGE_SIZE]
        ],
    }
