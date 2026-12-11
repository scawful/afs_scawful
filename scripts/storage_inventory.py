#!/usr/bin/env python3
"""Index local development assets and prior copy receipts without opening model data."""

from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import re
import subprocess
import sys
import tomllib

HOME = Path.home()
MM_ROOTS = (r"D:\models\OpenWeights\2026-12-11", r"F:\OpenWeights\2026-12-11")


def discover(home: Path):
    policy = home / "models/model-retention.toml"
    if policy.is_file():
        for item in tomllib.loads(policy.read_text())["artifacts"]:
            name = item["path"].removeprefix("~/")
            if Path(name).is_absolute() or ".." in Path(name).parts:
                raise ValueError("Expected a local path in model retention policy")
            project = (
                "scawfulbot"
                if "scawfulbot" in name
                else "oracle-of-secrets"
                if "oracle" in name.lower() or "oracle" in item["because"].lower()
                else "afs"
            )
            yield dict(
                project=project,
                kind="model",
                path=str(home / name),
                origin="retention",
                hold=item["because"],
                decision=item["decision"],
            )
    for root, kind, project, pattern in [
        ("models/qwen-retrieval", "model", "afs", "Qwen*"),
        ("src/training/runs", "run", "training", "*"),
        ("src/lab/scawfulbot/training/adapters", "run", "scawfulbot", "*"),
        ("src/hobby/oracle-of-secrets-scratch", "snapshot", "oracle-of-secrets", "*"),
        ("src/hobby/yaze-builds", "build", "yaze", "slot-*"),
        ("src/hobby/yaze", "build", "yaze", "build"),
        ("src/hobby/yaze-worktrees", "build", "yaze", "*/build"),
        (".yaze", "build", "yaze", "*/build-*"),
    ]:
        for p in sorted((home / root).glob(pattern)):
            if p.name.startswith(".") or not p.is_dir() or p.resolve() != p:
                continue
            row = dict(
                kind=kind,
                project=project,
                path=str(p),
                origin="discovery",
                hold="Owner review required",
            )
            manifest = p / "manifest.json"
            if (
                kind == "build"
                and manifest.is_file()
                and not manifest.is_symlink()
                and manifest.stat().st_size < 65536
            ):
                try:
                    revision = json.loads(manifest.read_text()).get("git_sha", "")
                    if isinstance(revision, str) and re.fullmatch(
                        "[a-f0-9]{7,64}", revision
                    ):
                        row["revision"] = revision
                except (ValueError, AttributeError, OSError):
                    pass
            yield row
    for root in (
        home / ".lmstudio/models",
        home / "src/lab/scawfulbot/training/adapters",
    ):
        for p in root.glob("*"):
            if p.is_symlink():
                target = p.resolve()
                if target.is_relative_to(home / "models"):
                    yield dict(
                        kind="model",
                        project="scawfulbot" if "scawfulbot" in p.name else "lmstudio",
                        path=str(p),
                        origin="link",
                        uses=[str(target)],
                        hold="Local model link",
                    )
    for name in ("Qwen3-Embedding-0.6B", "Qwen3-Reranker-0.6B"):
        p = home / "models/qwen-retrieval" / name
        if p.is_dir():
            yield dict(
                kind="model",
                project="afs",
                path=str(p),
                origin="retention",
                hold="Local CPU retrieval",
                decision="keep",
            )
    runtime = home / "src/runtime/afs/src/afs/qwen_retrieval.py"
    if runtime.is_file():
        yield dict(
            kind="build",
            project="afs",
            path=str(runtime),
            origin="runtime",
            uses=[
                str(home / "models/qwen-retrieval" / name)
                for name in ("Qwen3-Embedding-0.6B", "Qwen3-Reranker-0.6B")
            ],
            hold="Live retrieval runtime",
        )


def archives(receipts: Path, folder: str):
    """Only accept a matching local checksum list and a two-volume transfer receipt."""
    if not re.fullmatch(r"[0-9]{8}(-[a-z])?", folder):
        raise ValueError("Expected offload folder name")
    for line in (receipts / "SHA256SUMS").read_text().splitlines():
        sha, name = line.split("  ", 1)
        if not re.fullmatch(r"[a-f0-9]{64}", sha) or not re.fullmatch(
            r"[a-zA-Z0-9][A-Za-z0-9._-]*", name
        ):
            raise ValueError("Invalid archive manifest entry")
        receipt = receipts / (name + ".ok")
        data = json.loads(receipt.read_text())
        if (
            data["sha256"] != sha
            or sorted(data["verified"]) != ["D", "F"]
            or Path(data["source"]).name != name
        ):
            raise ValueError(f"Missing or inconsistent confirmation for {name}")
        project = (
            "scawfulbot"
            if name.startswith(("model-", "qwen3-repair", "gemma-"))
            else "afs"
        )
        original = data["source"]
        if name.endswith(".tar.zst") and name.startswith("20261207_"):
            project = "oracle-of-secrets"
            original = json.loads(
                (receipts / (name.removesuffix(".tar.zst") + ".json")).read_text()
            )["original"]["src"]
        elif name.startswith("training-"):
            project = "training"
        yield dict(
            kind="archive",
            project=project,
            path=f"mm://MacOffload/{folder}/{name}",
            source=original,
            sha256=sha,
            bytes=data["bytes"],
            origin="transfer",
            receipt=str(receipt),
            copies=[f"{v}:/MacOffload/{folder}/{name}" for v in "DF"],
            hold="Preserve restore copies",
        )


def mm_status(text: str):
    root = None
    for line in text.splitlines():
        if line.strip() in MM_ROOTS:
            root = line.strip().replace(chr(92), "/")
            continue
        m = re.fullmatch(
            r"([\w-]+)\s+(verified|partial|queued|check log)\s+([0-9.]+) /\s+([0-9.]+) GB",
            line.strip(),
        )
        if root and m:
            name, status, current, total = m.groups()
            yield dict(
                project="open-weights",
                kind="model",
                path=f"mm://{root}/plans/{name}.txt",
                origin="mm-status",
                status=status,
                observed_gb=float(current),
                planned_gb=float(total),
                remote=True,
                receipt=f"{root}/{name}.sha256" if status == "verified" else None,
                hold="Download status only. No new checksum performed.",
            )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--mm",
        action="store_true",
        help="Read MM download status over SSH. No inference.",
    )
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    rows = list(discover(HOME))
    source = HOME / "src/scratch/mac-offload-20261211"
    for receipt, folder in [(source, "20261211"), (source / "pass2", "20261211-b")]:
        if (receipt / "SHA256SUMS").is_file():
            rows.extend(archives(receipt, folder))
    if args.mm:
        status = subprocess.run(
            [
                "ssh",
                "-T",
                "-o",
                "BatchMode=yes",
                "-o",
                "ConnectTimeout=6",
                "mm-lan",
                r"python D:\models\OpenWeights\2026-12-11\status.py --both",
            ],
            check=True,
            capture_output=True,
            text=True,
            timeout=40,
        )
        remote = list(mm_status(status.stdout))
        if not remote:
            raise RuntimeError("No readable MM status. Prior observations retained.")
        rows.extend(remote)
    if not args.dry_run:
        sys.path.insert(0, str(HOME / "src/runtime/afs/src"))
        from afs.storage_catalog import record_many

        record_many(rows)
    print(
        json.dumps(
            {
                "dry_run": args.dry_run,
                "by_kind": dict(Counter(r["kind"] for r in rows)),
                "records": len(rows),
            }
        )
    )


if __name__ == "__main__":
    main()
