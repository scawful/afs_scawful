#!/usr/bin/env python3
"""Report local developer storage, excluding symlinks and counting hard links once."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import stat
from pathlib import Path

ROOTS = {
    "Agent trash": "Archives/agent-trash",
    "AFS indexes": "src/lab/afs/.context/.afs",
    "Scawfulbot models": "src/lab/scawfulbot/models",
    "Scawfulbot training": "src/lab/scawfulbot/training",
    "Local models": "models",
    "Training runs": "src/training/runs",
    "Local AI downloads": ".cache/huggingface",
    "Oracle scratch": "src/hobby/oracle-of-secrets-scratch",
    "Compiler cache": "Library/Caches/ccache",
    "Local staging": "src/scratch",
}


def scan(root: Path, seen: set[tuple[int, int]]) -> dict:
    result = {"allocated": 0, "files": 0, "links": 0, "skipped": 0, "partial": 0}
    if not root.is_dir() or root.resolve() != root.absolute():
        result["skipped"] += 1
        return result
    device = root.stat().st_dev
    stack = [root]
    while stack:
        try:
            with os.scandir(stack.pop()) as items:
                for entry in items:
                    try:
                        info = entry.stat(follow_symlinks=False)
                    except OSError:
                        result["skipped"] += 1
                        continue
                    if info.st_dev != device or stat.S_ISLNK(info.st_mode):
                        result["skipped"] += 1
                    elif stat.S_ISDIR(info.st_mode):
                        stack.append(Path(entry.path))
                    elif stat.S_ISREG(info.st_mode):
                        if info.st_nlink > 1:
                            key = (device, info.st_ino)
                            if key in seen:
                                result["links"] += 1
                                continue
                            seen.add(key)
                        size = info.st_blocks * 512
                        result["allocated"] += size
                        result["files"] += 1
                        if entry.name.endswith((".part", ".partial", ".incomplete")):
                            result["partial"] += size
        except OSError:
            result["skipped"] += 1
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true")
    parser.add_argument(
        "--include-scratch",
        action="store_true",
        help="Include the large Oracle scratch tree",
    )
    args = parser.parse_args()
    seen: set[tuple[int, int]] = set()
    home = Path.home()
    totals = {
        name: scan(home / path, seen)
        for name, path in ROOTS.items()
        if name != "Oracle scratch" or args.include_scratch
    }
    disk = shutil.disk_usage(home)
    if args.json:
        print(
            json.dumps(
                {"free": disk.free, "total": disk.total, "roots": totals}, indent=2
            )
        )
        return
    print(f"Mac free {disk.free / 2**30:.1f} GiB ({disk.free / disk.total:.1%})")
    for name, row in sorted(totals.items(), key=lambda pair: -pair[1]["allocated"]):
        print(
            f"{row['allocated'] / 2**30:7.2f} GiB  {name:24}  "
            f"{row['files']:8d} files  {row['partial'] / 2**20:6.0f} MiB partial  "
            f"{row['links']} hard links counted elsewhere  {row['skipped']} skipped"
        )
    print(
        "Estimates only. APFS clones can share blocks. Active downloads may have partial files."
    )


if __name__ == "__main__":
    main()
