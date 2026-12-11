#!/usr/bin/env python3
"""Run reproducible local AFS lookups without combining project content."""

from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path

CASES = {
    "afs": (
        "How do agents get notified of directed doorbell messages?",
        "message_doorbell.py",
        None,
    ),
    "afs-scawful": (
        "How does the scawfulbot core registry sync model history?",
        "scawfulbot_registry_sync.py",
        None,
    ),
    "scawfulbot": (
        "Where are Markdown checkboxes extracted into tasks and toggled?",
        "AFSTaskExtractor.swift",
        None,
    ),
    "halext-org": (
        "Where can task owners revoke a task share?",
        "routers/tasks.py",
        None,
    ),
    "oracle-of-secrets": ("Bombchu pickup receipt", "bombchu_receipt.asm", "Items"),
    "yaze": (
        "How does the dungeon room document file load from disk?",
        "dungeon_room_document_file.cc",
        "src/app/editor/dungeon",
    ),
}


def command(
    workspace: Path, project: str, task: str, *, qwen: bool = False
) -> list[str]:
    _, _, source = CASES[project]
    folder = workspace / ("hobby" if source else "lab") / project
    args = [
        str(workspace / "runtime/afs/scripts/afs"),
        "context",
        "packet",
        "--path",
        str(folder),
    ]
    if source:
        args += ["--source", source]
    if qwen:
        args.append("--local-qwen")
    return args + ["--json", "--", task]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, default=Path.home() / "src")
    parser.add_argument("--local-qwen", action="store_true")
    parser.add_argument(
        "--check",
        action="store_true",
        help="Test the six local examples. Show ranks only.",
    )
    parser.add_argument("project", nargs="?", choices=CASES)
    parser.add_argument("task", nargs="?")
    args = parser.parse_args()
    if args.check and (args.project or args.task):
        parser.error("--check takes no project or task")
    if not args.check and not (args.project and args.task):
        parser.error("Choose one project and a task, or use --check")
    failed = False
    for name in CASES if args.check else [args.project]:
        sample, expected, _ = CASES[name]
        cmd = command(args.workspace, name, args.task or sample, qwen=args.local_qwen)
        output = subprocess.run(
            cmd, check=False, stdout=subprocess.PIPE, text=True, timeout=180
        )
        if output.returncode:
            print(f"{name} unavailable")
            failed = True
            continue
        data = json.loads(output.stdout)
        if args.check:
            rank = next(
                (
                    i
                    for i, e in enumerate(data["entries"], 1)
                    if ("/" + e["path"]).endswith("/" + expected)
                ),
                None,
            )
            print(f"{name:20} {expected:38} rank {rank or 'miss'}")
            failed |= rank is None
        else:
            print(data["packet"])
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
