"""Reject newly tracked runtime media/credentials without printing private paths.

Use --all for the complete tree after the separately approved legacy cleanup.
Default compares a supplied base with HEAD; deletes are intentionally allowed.
"""
from __future__ import annotations

import argparse
import re
import subprocess
from pathlib import PurePosixPath

_DEMO = re.compile(r"storage/demo/(?:cover|spread|placeholder|item_(?:[1-9]|1[0-2]))\.jpg\Z")
_KEEP = {"storage/cache/.gitkeep", "storage/generated/.gitkeep", "storage/uploads/.gitkeep"}
_PRIVATE_SUFFIXES = {".sqlite", ".sqlite3", ".db", ".agekey", ".pem", ".p12", ".pfx", ".key"}


def forbidden(path: str) -> bool:
    p = PurePosixPath(path)
    if any(part in {"venv", ".venv", "__pycache__"} for part in p.parts):
        return True
    if p.parts and p.parts[0] == "storage":
        return path not in _KEEP and _DEMO.fullmatch(path) is None
    if p.name == ".env.example":
        return False
    return p.name == ".env" or p.name.startswith(".env.") or p.suffix.casefold() in _PRIVATE_SUFFIXES


def paths(base: str | None) -> list[str]:
    cmd = (["git", "diff", "--name-only", "--no-renames", "--diff-filter=AMCT", "-z", base, "HEAD", "--"]
           if base else ["git", "ls-files", "-z"])
    return [p for p in subprocess.check_output(cmd).decode("utf-8", "surrogateescape").split("\0") if p]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--base")
    mode.add_argument("--all", action="store_true")
    args = parser.parse_args()
    if args.base and not re.fullmatch(r"[a-fA-F0-9]{40,64}", args.base):
        parser.error("Expected a full Git object ID")
    blocked = sum(forbidden(p) for p in paths(args.base))
    if blocked:
        print(f"Repository policy: {blocked} forbidden files; paths intentionally withheld.")
        return 1
    print("Repository policy passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
