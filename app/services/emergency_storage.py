"""Explicit operator-controlled pruning before workers start."""
from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path

logger = logging.getLogger(__name__)


def prune_before(root: Path, cutoff: str) -> int:
    boundary = datetime.fromisoformat(cutoff)
    if boundary.tzinfo is None:
        raise ValueError("Cleanup cutoff must include timezone")
    stamp = boundary.timestamp()
    deleted = 0
    for name in ("uploads", "generated"):
        folder = root / name
        if folder.is_symlink() or not folder.is_dir():
            continue
        for order in folder.iterdir():
            if order.is_symlink() or not order.is_dir() or not order.name.isdecimal():
                continue
            if int(order.name) >= 133:
                continue
            paths = list(order.rglob("*"))
            if any(p.is_symlink() or p.stat().st_mtime >= stamp for p in [order, *paths]):
                continue
            for path in paths:
                if path.is_file():
                    path.unlink()
                    deleted += 1
            for path in sorted(paths, key=lambda p: len(p.parts), reverse=True):
                if path.is_dir():
                    path.rmdir()
            order.rmdir()
    logger.info("Emergency menu storage cleanup: %s files removed", deleted)
    return deleted
