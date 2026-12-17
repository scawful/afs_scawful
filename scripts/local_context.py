#!/usr/bin/env python3
"""Run reproducible local AFS lookups without combining project content."""

from __future__ import annotations

import argparse
import json
import runpy
import sys
import subprocess
from pathlib import Path

CASES = {
    "relay": (
        "How does MacModels discover the Ollama catalog?",
        "MacModels.swift",
        None,
    ),
    "barista": (
        "Where is the Studio Start music menu action?",
        "modules/integrations/music.lua",
        None,
    ),
    "yams": ("Where is the default MIDI export directory?", "midi_export.cc", None),
    "emacs": (
        "Where does scawful prepare an AFS session for a client?",
        "scawful-domain-halext.el",
        None,
    ),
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


# Most projects live at lab/<name>. These use another workspace path.
PROJECT_PATHS = {
    "emacs": "config",
    "oracle-of-secrets": "hobby/oracle-of-secrets",
    "yams": "hobby/yams",
    "yaze": "hobby/yaze",
}

DEFAULT_SOURCES = {
    "barista": ["modules", "components", "scripts/barista-verify.sh"],
    "emacs": ["emacs/modules"],
    "relay": ["Sources/Relay", "Scripts"],
    "yams": ["src/yams"],
    "oracle-of-secrets": [
        "Scripts/Agents",
        "Scripts/Build",
        "Scripts/QA",
        "Items",
        "Core",
        "Dungeons",
        "Overworld",
        "Sprites",
        "Masks",
    ],
    "yaze": ["src/app/editor", "src/cli/handlers", "scripts/agents"],
}


def git_common(folder: Path) -> Path:
    result = subprocess.run(
        [
            "git",
            "-C",
            str(folder),
            "rev-parse",
            "--path-format=absolute",
            "--git-common-dir",
        ],
        capture_output=True,
        text=True,
        check=True,
        timeout=10,
    )
    return Path(result.stdout.strip()).resolve(strict=True)


def command(
    workspace: Path,
    project: str,
    task: str,
    *,
    qwen: bool = False,
    auto: bool = False,
    example: bool = False,
    checkout: Path | None = None,
    sources: list[str] | None = None,
    for_answer: bool = False,
) -> list[str]:
    primary = workspace / PROJECT_PATHS.get(project, f"lab/{project}")
    folder = primary
    if checkout is not None:
        if git_common(folder) != git_common(checkout):
            raise ValueError("Checkout does not belong to the selected project")
        folder = checkout.resolve(strict=True)
    args = [
        str(workspace / "runtime/afs/scripts/afs"),
        "context",
        "packet",
        "--path",
        str(folder),
    ]
    # Worktrees and ad hoc scopes should not leave obsolete indexes.
    if not sources and not example and folder.resolve() == primary.resolve():
        args.append("--incremental")
    selection = sources or []
    example_source = CASES[project][2] if example else None
    if example_source:
        selection = [example_source]
    elif (
        not selection
        and project in DEFAULT_SOURCES
        and not any(
            (folder / d / "local-context.json").is_file() for d in ("docs", "Docs")
        )
    ):
        # Shared checkout may predate its profile. Never narrow real questions to the test case.
        selection = DEFAULT_SOURCES[project]
    for source in selection:
        args += ["--source", source]
    if qwen:
        args.append("--local-qwen")
    elif auto:
        args.append("--auto")
    if for_answer:
        args += ["--chars", "4000"]
    return args + ["--json", "--", task]


def plan(data: dict, work: str) -> dict:
    """Describe a possible next worker. Never forward the question or file contents."""
    worker, gate = "mac", "none"
    if not data["entries"]:
        gate = "narrow or change the local source selection"
    elif work == "large-review":
        worker, gate = (
            "mm",
            "explicit approval per GPU job and verified model availability",
        )
    elif work == "public-ci":
        worker, gate = (
            "cloud-codex",
            "review public repository scope and authorize this dispatch",
        )
    return {
        "retrieval": data["mode"],
        "reason": data["routing"]["reason"],
        "next_worker": worker,
        "requires": gate,
        "dispatched": False,
        "evidence": [
            {k: e[k] for k in ("path", "start", "end")} for e in data["entries"]
        ],
    }


def host_state():
    # Relay loads this file with runpy from its own bundle under isolated Python.
    return runpy.run_path(str(Path(__file__).with_name("host_pressure.py")))[
        "snapshot"
    ]()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, default=Path.home() / "src")
    route = parser.add_mutually_exclusive_group()
    route.add_argument("--local-qwen", action="store_true")
    route.add_argument("--files-only", action="store_true")
    route.add_argument(
        "--auto",
        action="store_true",
        help="Default for normal requests. Rerank weak matches locally.",
    )
    parser.add_argument(
        "--source",
        action="append",
        help="Override the profile with tracked source paths.",
    )
    parser.add_argument(
        "--checkout",
        type=Path,
        help="Use this linked worktree for the selected repository.",
    )
    output_mode = parser.add_mutually_exclusive_group()
    output_mode.add_argument(
        "--ask-local",
        metavar="MODEL",
        help="Ask an installed loopback Ollama model and check its citations. Defaults to file retrieval.",
    )
    output_mode.add_argument(
        "--plan",
        choices=["lookup", "large-review", "public-ci"],
        help="Print a local routing decision with references only. Never dispatch.",
    )
    output_mode.add_argument(
        "--check",
        action="store_true",
        help="Test the local project examples. Show ranks only.",
    )
    parser.add_argument("project", nargs="?", choices=CASES)
    parser.add_argument("task", nargs="?")
    args = parser.parse_args()
    if args.ask_local is not None and (args.files_only or args.auto or args.local_qwen):
        parser.error(
            "--ask-local cannot be combined with another model route or --files-only"
        )
    if args.plan and (args.auto or args.local_qwen):
        parser.error("--plan performs only a file lookup")
    if args.ask_local is not None:
        if not args.ask_local.strip():
            parser.error("--ask-local requires an installed model tag")
        # Relay imports the lookup policy in isolation without this optional worker.
        from importlib import import_module

        local_answer = (
            import_module(".local_answer", __package__)
            if __package__
            else import_module("local_answer")
        )
    if args.check and (
        args.project or args.task or args.checkout or args.source or args.plan
    ):
        parser.error("--check takes no project or task")
    if not args.check and not (args.project and args.task):
        parser.error("Choose one project and a task, or use --check")
    automatic = args.auto or not (
        args.files_only or args.check or args.ask_local or args.plan or args.local_qwen
    )
    if automatic or args.local_qwen:
        status = host_state()
        if status["mode"] == "files" or (automatic and status["mode"] != "normal"):
            automatic = False
            args.local_qwen = False
            print(status["reason"] + " Using files only.", file=sys.stderr)
    failed = False
    for name in CASES if args.check else [args.project]:
        sample, expected, _ = CASES[name]
        try:
            cmd = command(
                args.workspace,
                name,
                args.task or sample,
                qwen=args.local_qwen,
                auto=automatic,
                example=args.check,
                checkout=args.checkout,
                sources=args.source,
                for_answer=bool(args.ask_local),
            )
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            parser.error(str(exc))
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
        elif args.plan:
            print(json.dumps(plan(data, args.plan), indent=2))
        elif args.ask_local:
            root = Path(cmd[cmd.index("--path") + 1]).resolve()
            result = local_answer.ask(root, data, args.task, args.ask_local)
            print(json.dumps({"project": name, **result}, indent=2, ensure_ascii=False))
            failed = result["status"] != "cited"
        else:
            print(data["packet"])
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
