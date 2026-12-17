"""Refresh primary AFS text indexes, find byte duplicates, and audit MM copies."""

from __future__ import annotations
import argparse
import collections
import contextlib
import datetime
import fcntl
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

if __package__:
    from . import local_context, storage_inventory, storage_review
else:
    import local_context
    import storage_inventory
    import storage_review

HOME = Path.home()
STATE = HOME / ".local/state/afs/maintenance"
ROOTS = (
    "models",
    "src/training/runs",
    "src/lab/scawfulbot/training/adapters",
    "src/lab/scawfulbot/models",
    ".cache/huggingface/hub",
    "src/scratch",
)
TYPES = {
    ".gguf",
    ".safetensors",
    ".pt",
    ".pth",
    ".onnx",
    ".tar",
    ".zst",
    ".zip",
    ".bin",
    ".npz",
}


def duplicates(roots, db_path, minimum=64 * 1024 * 1024):
    by_size = collections.defaultdict(list)
    inodes = set()
    for root in roots:
        if not root.is_dir() or root.resolve() != root:
            continue
        for folder, dirs, files in os.walk(root, followlinks=False):
            dirs[:] = [
                n
                for n in dirs
                if n not in {".git", ".context", "node_modules", ".venv"}
            ]
            for name in files:
                p = Path(folder) / name
                if p.suffix.lower() not in TYPES and p.parent.name != "blobs":
                    continue
                if p.is_symlink() or not p.is_file():
                    continue
                s = p.stat()
                key = s.st_dev, s.st_ino
                if s.st_size < minimum or key in inodes:
                    continue
                inodes.add(key)
                by_size[s.st_size].append(p)

    def signature(p):
        s = p.lstat()
        return str((s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns))

    groups = collections.defaultdict(list)
    hashed = reused = 0
    with contextlib.closing(sqlite3.connect(db_path)) as db, db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS hashes(path TEXT PRIMARY KEY,sig TEXT,digest TEXT)"
        )
        db.execute("CREATE TEMP TABLE seen(path TEXT PRIMARY KEY)")
        for size, paths in by_size.items():
            if len(paths) < 2:
                continue
            for p in paths:
                if p.resolve() != p:
                    continue
                sig = signature(p)
                old = db.execute(
                    "SELECT digest FROM hashes WHERE path=? AND sig=?", (str(p), sig)
                ).fetchone()
                if old:
                    sha = old[0]
                    reused += 1
                else:
                    with p.open("rb") as fp:
                        sha = hashlib.file_digest(fp, "sha256").hexdigest()
                    if signature(p) != sig:
                        raise RuntimeError(f"Changed while hashing {p}")
                    hashed += 1
                    db.execute(
                        "INSERT OR REPLACE INTO hashes VALUES (?,?,?)",
                        (str(p), sig, sha),
                    )
                db.execute("INSERT INTO seen VALUES (?)", (str(p),))
                groups[size, sha].append(str(p))
        db.execute("DELETE FROM hashes WHERE path NOT IN (SELECT path FROM seen)")
    private = storage_review.private_size_reader()
    return dict(
        hashed=hashed,
        reused=reused,
        groups=[
            dict(
                bytes=size,
                sha256=sha,
                paths=paths,
                private_bytes=[private(p) for p in paths] if private else None,
            )
            for (size, sha), paths in groups.items()
            if len(paths) > 1
        ],
    )


# The remote checks are read-only. Each run rotates through one full payload on
# both drives, or checks every hash if the operator requests a full audit.
REMOTE = r"""
import ctypes, hashlib, json, sys
from pathlib import Path
rows=json.loads(sys.stdin.readline())
checked=0
for drive,expected in [('D',0x343EAD7E),('F',0x013A9989)]:
    serial=ctypes.c_ulong()
    if not ctypes.windll.kernel32.GetVolumeInformationW(drive+':\\',None,0,ctypes.byref(serial),None,None,None,0) or serial.value!=expected:
        raise RuntimeError('Unexpected volume '+drive)
    for r in rows:
        p=Path(drive+':/MacOffload')/r['folder']/r['name']
        if not p.is_file() or p.resolve()!=p or p.stat().st_size!=r['bytes']:
            raise RuntimeError('Missing, redirected or wrong size '+str(p))
        if r['verify']:
            with p.open('rb') as f:
                if hashlib.file_digest(f,'sha256').hexdigest()!=r['sha256']:
                    raise RuntimeError('Hash mismatch '+str(p))
            checked+=1
print(json.dumps(dict(copies=len(rows)*2,hashes=checked)))
"""


def audit(rows, full=False):
    if not rows:
        raise ValueError("No validated receipts")
    i = int(time.time() // 604800) % len(rows)
    selected = []
    for j, r in enumerate(rows):
        _, folder, name = r["path"].rsplit("/", 2)
        selected.append(
            dict(
                folder=folder,
                name=name,
                bytes=r["bytes"],
                sha256=r["sha256"],
                verify=full or i == j,
            )
        )
    import base64

    src = base64.b64encode(REMOTE.encode()).decode()
    cmd = [
        "ssh",
        "-T",
        "-o",
        "BatchMode=yes",
        "-o",
        "ConnectTimeout=7",
        "mm-lan",
        f'''python -c "import base64;exec(base64.b64decode('{src}'))"''',
    ]
    out = subprocess.run(
        cmd,
        input=json.dumps(selected) + "\n",
        capture_output=True,
        text=True,
        timeout=2400 if full else 540,
    )
    if out.returncode:
        raise RuntimeError(out.stderr[-400:])
    result = json.loads(out.stdout)
    if result != dict(copies=2 * len(rows), hashes=2 * len(rows) if full else 2):
        raise RuntimeError("Incomplete MM audit")
    return {**result, "verified": [r["name"] for r in selected if r["verify"]]}


def run(args):
    report = dict(
        at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        free_bytes=shutil.disk_usage(HOME).free,
        errors={},
    )

    def step(name, fn):
        try:
            report[name] = fn()
        except (
            OSError,
            ValueError,
            RuntimeError,
            subprocess.SubprocessError,
            sqlite3.Error,
        ) as exc:
            report["errors"][name] = str(exc)[:500]

    def refresh(mm):
        cmd = [sys.executable, str(Path(__file__).with_name("storage_inventory.py"))]
        if mm:
            cmd.append("--mm")
        return json.loads(subprocess.check_output(cmd, text=True, timeout=85))

    step("inventory", lambda: refresh(False))
    for project in local_context.CASES:

        def warm():
            cmd = local_context.command(HOME / "src", project, "project entry point")
            start = time.monotonic()
            result = json.loads(subprocess.check_output(cmd, text=True, timeout=180))
            return dict(**result["index"], seconds=round(time.monotonic() - start, 3))

        step(project, warm)
    if args.mm:
        step("mm_inventory", lambda: refresh(True))

        def verify():
            rows = list(storage_inventory.archive_rows(HOME))
            return audit(rows, args.full)

        step("mm_archive", verify)
    step(
        "duplicates",
        lambda: duplicates([HOME / r for r in ROOTS], STATE / "hashes.sqlite3"),
    )
    return report


def preflight(expected_gib, free_bytes, state):
    """Read the last observations without scanning trees or calling MM."""
    free_gib = free_bytes / 2**30
    result = dict(
        free_gib=round(free_gib, 2),
        expected_gib=expected_gib,
        reserve_gib=150,
        shortfall_gib=round(max(0, 150 + expected_gib - free_gib), 2),
    )
    for key in ("local", "mm", "full"):
        try:
            record = json.loads((state / (key + ".json")).read_text())
            result[key] = dict(
                observed=record["at"],
                errors=record["errors"],
                duplicate_groups=len(record.get("duplicates", {}).get("groups", [])),
                archive_hashes=record.get("mm_archive", {}).get("hashes"),
            )
        except (OSError, KeyError, TypeError, ValueError):
            result[key] = None
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--mm",
        action="store_true",
        help="Check both MM disks and refresh download status",
    )
    parser.add_argument(
        "--full", action="store_true", help="Read every archived byte on both MM drives"
    )
    parser.add_argument(
        "--preflight",
        type=int,
        metavar="GIB",
        help="Show free space after an estimated job, without scanning or dispatching",
    )
    args = parser.parse_args()
    if args.preflight is not None:
        if args.preflight < 0 or args.mm or args.full:
            parser.error("Use --preflight with a nonnegative GiB estimate only")
        report = preflight(args.preflight, shutil.disk_usage(HOME).free, STATE)
        report["host"] = local_context.host_state()
        print(json.dumps(report, indent=2))
        return 0
    if args.full and not args.mm:
        parser.error("--full requires --mm")
    # Only reduce this invocation and its children. Foreground lookups keep
    # their normal priority, and explicit full audits still run to completion.
    if hasattr(os, "nice"):
        try:
            os.nice(10)
        except OSError:
            pass
    os.umask(0o077)
    STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (STATE / "run.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        report = run(args)
        name = "full" if args.full else "mm" if args.mm else "local"
        tmp = STATE / (name + ".tmp")
        tmp.write_text(json.dumps(report, indent=2) + "\n")
        tmp.replace(STATE / (name + ".json"))
        print(
            json.dumps(
                {"report": str(STATE / (name + ".json")), "errors": report["errors"]}
            )
        )
        return int(bool(report["errors"]))


if __name__ == "__main__":
    raise SystemExit(main())
