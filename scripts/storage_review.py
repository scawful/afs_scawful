#!/usr/bin/env python3
"""Report local developer storage, excluding symlinks and counting hard links once."""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import shutil
import stat
import struct
import sys
from pathlib import Path

ROOTS = {
    "Agent trash": "Archives/agent-trash",
    "AFS indexes": "src/lab/afs/.context/.afs",
    "Scawfulbot models": "src/lab/scawfulbot/models",
    "Scawfulbot training": "src/lab/scawfulbot/training",
    "Local models": "models",
    "Training runs": "src/training/runs",
    "Local AI downloads": ".cache/huggingface",
    "Compiler cache": "Library/Caches/ccache",
    "Local staging": "src/scratch",
    "Yaze main build": "src/hobby/yaze/build",
    "Yaze build slots": "src/hobby/yaze-builds",
    "Yaze local channels": ".yaze",
}
SLOW_ROOTS = {
    "Oracle scratch": "src/hobby/oracle-of-secrets-scratch",
    "Oracle probes": ".context/projects/oracle-of-secrets/scratchpad/probe_runs",
    "Oracle headless": ".context/projects/oracle-of-secrets/scratchpad/headless_runs",
}
GIB = 2**30


def private_size_reader():
    """Darwin getattrlist(2), with no symlink traversal or fallback to du."""
    if sys.platform != "darwin":
        return None
    getattrlist = ctypes.CDLL(None).getattrlist
    # struct attrlist, bitmapcount 5, ATTR_CMNEXT_PRIVATESIZE in forkattr.
    attrs = (ctypes.c_uint32 * 6)(5, 0, 0, 0, 0, 0x08)
    result = ctypes.create_string_buffer(12)

    def read(path: str) -> int | None:
        # FSOPT_ATTR_CMN_EXTENDED | FSOPT_NOFOLLOW
        if getattrlist(os.fsencode(path), attrs, result, len(result), 0x21):
            return None
        length, private = struct.unpack("=IQ", result.raw)
        return private if length == len(result) else None

    return read


def headroom(free: int, target_gib: int) -> dict:
    target = target_gib * GIB
    return {"target": target, "shortfall": max(0, target - free)}


def scan(root: Path, seen: set[tuple[int, int]], *, private_reader=None) -> dict:
    result = {"allocated": 0, "files": 0, "links": 0, "skipped": 0, "partial": 0}
    if private_reader is not None:
        result.update(private=0, unclassified=0)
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
                        if private_reader is not None and size:
                            # decmpfs can store the compressed stream outside the
                            # data fork. Zero private data there is ambiguous.
                            compressed = getattr(info, "st_flags", 0) & 0x20
                            private = None if compressed else private_reader(entry.path)
                            if private is None or not 0 <= private <= size:
                                result["unclassified"] += size
                            else:
                                result["private"] += private
                        if entry.name.endswith((".part", ".partial", ".incomplete")):
                            result["partial"] += size
        except OSError:
            result["skipped"] += 1
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true")
    parser.add_argument(
        "--target-gib",
        type=int,
        default=150,
        help="Report the gap to this free-space goal (default 150 GiB)",
    )
    parser.add_argument(
        "--apfs",
        action="store_true",
        help="Measure private file blocks on macOS (slower)",
    )
    parser.add_argument(
        "--include-scratch",
        action="store_true",
        help="Include Oracle scratch, probe and headless run trees",
    )
    args = parser.parse_args()
    if args.target_gib < 0:
        parser.error("--target-gib must be nonnegative")
    reader = private_size_reader() if args.apfs else None
    if args.apfs and reader is None:
        parser.error("--apfs requires macOS")
    seen: set[tuple[int, int]] = set()
    home = Path.home()
    totals = {
        name: scan(home / path, seen, private_reader=reader)
        for name, path in (ROOTS | (SLOW_ROOTS if args.include_scratch else {})).items()
    }
    disk = shutil.disk_usage(home)
    budget = headroom(disk.free, args.target_gib)
    if args.json:
        print(
            json.dumps(
                {"free": disk.free, "total": disk.total, **budget, "roots": totals},
                indent=2,
            )
        )
        return
    print(f"Mac free {disk.free / 2**30:.1f} GiB ({disk.free / disk.total:.1%})")
    print(
        f"Goal {args.target_gib} GiB free, shortfall {budget['shortfall'] / GIB:.1f} GiB"
    )
    for name, row in sorted(totals.items(), key=lambda pair: -pair[1]["allocated"]):
        extra = ""
        if args.apfs:
            extra = (
                f"{row['private'] / GIB:7.2f} GiB private  "
                f"{row['unclassified'] / GIB:7.2f} GiB unknown  "
            )
        print(
            f"{row['allocated'] / GIB:7.2f} GiB  {name:24}  {extra}"
            f"{row['files']:8d} files  {row['partial'] / 2**20:6.0f} MiB partial  "
            f"{row['links']} hard links counted elsewhere  {row['skipped']} skipped"
        )
    print(
        "Estimates only. APFS clones can share blocks. Active downloads may have partial files."
    )


if __name__ == "__main__":
    main()
