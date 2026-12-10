"""Bounded, read-only disk usage inventory for the owner's storage screen."""
from __future__ import annotations

import os
import stat
import time
from dataclasses import dataclass
from pathlib import Path

_KNOWN_AREAS = ("uploads", "generated", "cache", "miniapp_jobs", "wallpapers", "demo")


@dataclass
class StorageBreakdown:
    allocated_bytes: dict[str, int]
    scanned_entries: int = 0
    complete: bool = True


def measure_storage(
    root: Path, *, max_entries: int = 10_000, timeout_seconds: float = 1.5,
) -> StorageBreakdown:
    """Return estimates for app files on this filesystem, not a volume total."""
    result = StorageBreakdown(dict.fromkeys((*_KNOWN_AREAS, "other"), 0))
    deadline = time.monotonic() + timeout_seconds
    device = root.stat().st_dev
    pending: list[tuple[Path, str | None]] = [(root, None)]
    hardlinks: set[int] = set()
    while pending:
        directory, area = pending.pop()
        try:
            with os.scandir(directory) as entries:
                for entry in entries:
                    if result.scanned_entries >= max_entries or time.monotonic() >= deadline:
                        result.complete = False
                        return result
                    result.scanned_entries += 1
                    try:
                        info = entry.stat(follow_symlinks=False)
                    except OSError:
                        result.complete = False
                        continue
                    if info.st_dev != device or stat.S_ISLNK(info.st_mode):
                        continue
                    bucket = area or (entry.name if entry.name in _KNOWN_AREAS else "other")
                    if stat.S_ISDIR(info.st_mode):
                        pending.append((Path(entry.path), bucket))
                    elif stat.S_ISREG(info.st_mode):
                        if info.st_nlink > 1:
                            if info.st_ino in hardlinks:
                                continue
                            hardlinks.add(info.st_ino)
                        blocks = getattr(info, "st_blocks", None)
                        result.allocated_bytes[bucket] += info.st_size if blocks is None else blocks * 512
        except OSError:
            result.complete = False
    return result
