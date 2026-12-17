#!/usr/bin/env python3
"""Prepare a verifiable, isolated AFS wheel on an owned Windows or Linux host.

Only the explicit activation step replaces a launcher. A marker and the exact
launcher bytes let the owner undo that replacement without losing later edits.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile
import venv

HOME = Path.home()
BASE = HOME / ".local/share/afs"
WINDOWS = os.name == "nt"


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def validate(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def publish(path: Path, value: bytes, previous: bytes | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    validate(not path.is_symlink(), f"Unexpected link at {path}")
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        tmp = Path(handle.name)
        handle.write(value)
        handle.flush()
        os.fsync(handle.fileno())
    try:
        if not WINDOWS:
            tmp.chmod(0o700 if path.name == "afs" else 0o600)
        if previous is None:
            # Create a new directory entry without replacing an existing file.
            os.link(tmp, path)
        else:
            validate(path.read_bytes() == previous, f"Changed since review: {path}")
            os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def pin_windows_editable(launcher: bytes, release: Path) -> bytes:
    r"""Recognize only the managed C:\afs shim. Do not assume a D: workspace."""
    editable = (
        "@echo off\r\n"
        "rem Managed launcher for the C:\\afs editable environment\r\n"
        '"C:\\afs\\.venv\\Scripts\\afs.exe" %*\r\n'
    ).encode()
    validate(
        launcher == editable,
        "Preserve custom Windows launchers. Review the current pin.",
    )
    validate(
        not any(token in str(release) for token in ("%", "!", '"', "\r", "\n")),
        "Release path contains cmd.exe expansion characters.",
    )
    return (
        "@echo off\r\n"
        "setlocal DisableDelayedExpansion\r\n"
        f'if not defined AFS_ROOT set "AFS_ROOT={release}"\r\n'
        f'if /i "%AFS_ROOT:/=\\%"=="C:\\afs" set "AFS_ROOT={release}"\r\n'
        f'"{release}\\.venv\\Scripts\\afs.exe" %*\r\n'
        "exit /b %errorlevel%\r\n"
    ).encode()


def replace_windows_root(launcher: bytes, old: Path, new: Path) -> bytes:
    r"""Preserve the host's manifest and overrides, including a legacy C:\afs mapping."""
    text = launcher.decode("utf-8")
    original, replacement = str(old), str(new)
    validate(text.count(original) == 3, "Expected the pinned shared launcher.")
    lines = text.splitlines(keepends=True)
    mapped = [
        i
        for i, line in enumerate(lines)
        if line.lower().startswith('if /i "%afs_root:/=\\%"')
    ]
    fallback = [
        i
        for i, line in enumerate(lines)
        if line.lower().startswith("if not defined afs_root ")
    ]
    validate(len(mapped) == len(fallback) == 1, "Review the AFS_ROOT handling.")
    # cmd.exe cannot expand the path substitution on an undefined variable.
    if mapped[0] < fallback[0]:
        lines[mapped[0]], lines[fallback[0]] = lines[fallback[0]], lines[mapped[0]]
    return "".join(lines).replace(original, replacement).encode("utf-8")


def command_paths(release: Path) -> tuple[Path, Path]:
    folder = release / ".venv" / ("Scripts" if WINDOWS else "bin")
    return folder / ("python.exe" if WINDOWS else "python"), folder / (
        "afs.exe" if WINDOWS else "afs"
    )


def stage(
    release: Path, wheel: Path, expected: str, checker: Path, check_hash: str
) -> None:
    validate(
        wheel.is_file() and digest(wheel.read_bytes()) == expected,
        "Wheel digest mismatch",
    )
    validate(
        checker.is_file() and digest(checker.read_bytes()) == check_hash,
        "Checker digest mismatch",
    )
    marker = release / "wheel.sha256"
    if release.exists():
        validate(
            marker.read_text().strip() == expected,
            "Release directory belongs to another build.",
        )
    else:
        release.mkdir(parents=True, mode=0o700)
        publish(marker, (expected + "\n").encode())
    validate(release.resolve() == release, "Release must be an independent directory.")
    python, cli = command_paths(release)
    if not python.exists():
        venv.EnvBuilder(with_pip=WINDOWS).create(release / ".venv")
    pip = (
        [str(python), "-m", "pip"]
        if WINDOWS
        else [sys.executable, "-m", "pip", "--python", str(python)]
    )
    subprocess.run(
        [
            *pip,
            "--disable-pip-version-check",
            "install",
            "--quiet",
            "--only-binary=:all:",
            "--no-input",
            str(wheel),
        ],
        check=True,
        timeout=360,
    )
    subprocess.run(
        [*pip, "--disable-pip-version-check", "check"], check=True, timeout=60
    )
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith("AFS_") and k != "PYTHONPATH"
    }
    env["PYTHONUTF8"] = "1"
    subprocess.run(
        [str(python), str(checker), "--afs", str(cli)], check=True, env=env, timeout=200
    )
    # Flush a new SQLite-sized file through the actual installed code. A
    # read-only descriptor fails at this step on Windows even with NTFS.
    test = """from afs.index_storage import fsync_file
from pathlib import Path
from tempfile import TemporaryDirectory
with TemporaryDirectory() as folder:
    data = Path(folder)/'sample.db'
    value = bytes(range(256))*16
    data.write_bytes(value)
    fsync_file(data)
    assert data.read_bytes()==value
"""
    subprocess.run([str(python), "-c", test], check=True, env=env, timeout=60)
    stamp = json.dumps(
        {
            "wheel_sha256": expected,
            "checker_sha256": check_hash,
            "cli_sha256": digest(cli.read_bytes()),
        },
        sort_keys=True,
    ).encode()
    receipt = release / "packet-verified.json"
    if receipt.exists():
        validate(
            receipt.read_bytes() == stamp, "Different verification already present."
        )
    else:
        publish(receipt, stamp)
    print("Stage verified", release)


def target() -> Path:
    return HOME / ".local/bin" / ("afs.cmd" if WINDOWS else "afs")


def reviewed(path: Path, expected: str) -> bytes | None:
    validate(not path.is_symlink(), "Review the linked launcher separately.")
    if expected == "absent":
        validate(not path.exists(), "A launcher has appeared since review.")
        return None
    data = path.read_bytes()
    validate(digest(data) == expected, "Launcher has changed since review.")
    return data


def candidate(release: Path, old: Path | None, previous: bytes | None) -> bytes:
    if WINDOWS:
        if previous is not None and old is None:
            return pin_windows_editable(previous, release)
        validate(
            previous is not None and old is not None,
            "Supply the current pinned release.",
        )
        return replace_windows_root(previous, old, release)
    if old is None:
        validate(previous is None, "Preserve existing custom launchers.")
    else:
        validate(
            old != release and previous == posix_launcher(old),
            "Expected the exact previous managed launcher.",
        )
    return posix_launcher(release)


def posix_launcher(release: Path) -> bytes:
    _, cli = command_paths(release)
    return (
        "#!/bin/sh\n"
        'if [ -z "$AFS_ROOT" ]; then\n'
        f"    export AFS_ROOT={shlex.quote(str(release))}\n"
        "fi\n"
        f'exec {shlex.quote(str(cli))} "$@"\n'
    ).encode()


def preflight(release: Path, expected: str, checker: Path) -> None:
    validate(release.resolve(strict=True) == release, "Review the release location.")
    stamp = json.loads((release / "packet-verified.json").read_bytes())
    _, cli = command_paths(release)
    validate(
        (release / "wheel.sha256").read_text().strip()
        == stamp["wheel_sha256"]
        == expected
        and stamp["cli_sha256"] == digest(cli.read_bytes())
        and stamp["checker_sha256"] == digest(checker.read_bytes()),
        "Stage and verify this wheel and checker first.",
    )


def exercise(release: Path, command: Path, checker: Path) -> None:
    python, _ = command_paths(release)
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith("AFS_") and k != "PYTHONPATH"
    }
    env["PYTHONUTF8"] = "1"
    subprocess.run(
        [str(python), str(checker), "--afs", str(command)],
        env=env,
        check=True,
        timeout=200,
    )


def remember(path: Path, data: bytes) -> None:
    validate(not path.is_symlink(), "Unexpected link in recovery data.")
    if path.exists():
        validate(path.read_bytes() == data, "Keep the existing recovery data.")
    else:
        publish(path, data)


def rollback(release: Path) -> None:
    validate(release.resolve(strict=True) == release, "Review the release location.")
    record = json.loads((release / "launcher.json").read_bytes())
    launcher = target()
    validate(record["path"] == str(launcher), "Wrong host or user.")
    active = reviewed(launcher, record["next"])
    validate(active is not None, "Expected an installed launcher.")
    if record["previous"] == "absent":
        launcher.unlink()
    else:
        backup = reviewed(release / "launcher.before", record["previous"])
        validate(backup is not None, "Expected backup.")
        publish(launcher, backup, active)
    reviewed(launcher, record["previous"])
    print("Previous launcher state restored", launcher)


def verify_previous(old: Path, current: str) -> None:
    """Keep a verified, runnable rollback target before moving a managed pin."""
    validate(old.resolve(strict=True) == old, "Review the previous release location.")
    record = json.loads((old / "launcher.json").read_bytes())
    stamp = json.loads((old / "packet-verified.json").read_bytes())
    _, cli = command_paths(old)
    validate(
        record.get("path") == str(target())
        and record.get("next") == current
        and record.get("wheel_sha256")
        == stamp.get("wheel_sha256")
        == (old / "wheel.sha256").read_text().strip()
        and stamp.get("cli_sha256") == digest(cli.read_bytes())
        and os.access(cli, os.X_OK),
        "Verify the previous release and launcher before upgrading.",
    )


def activate(
    release: Path,
    expected: str,
    checker: Path,
    current: str,
    old: Path | None = None,
    *,
    preview: bool = False,
) -> None:
    preflight(release, expected, checker)
    launcher = target()
    previous = reviewed(launcher, current)
    value = candidate(release, old, previous)
    if old is not None and not WINDOWS:
        verify_previous(old, current)
    with tempfile.TemporaryDirectory(dir=release, prefix="check-") as tmp:
        check = Path(tmp) / launcher.name
        publish(check, value)
        exercise(release, check, checker)
    if preview:
        print("Candidate verified", launcher, digest(value))
        return
    provenance = {
        "path": str(launcher),
        "previous": current,
        "next": digest(value),
        "wheel_sha256": expected,
    }
    if previous is not None:
        remember(release / "launcher.before", previous)
    remember(release / "launcher.json", json.dumps(provenance, sort_keys=True).encode())
    publish(launcher, value, previous)
    try:
        reviewed(launcher, digest(value))
        exercise(release, launcher, checker)
    except BaseException:
        rollback(release)
        raise
    print("Installed and verified", launcher, digest(value))


def location(rev: str) -> Path:
    validate(
        re.fullmatch(r"[0-9a-f]{12,40}", rev) is not None, "Use an exact revision."
    )
    return BASE / "releases" / rev[:12]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("revision", type=location)
    commands = parser.add_subparsers(dest="action", required=True)
    prepare = commands.add_parser("stage")
    prepare.add_argument("wheel", type=Path)
    prepare.add_argument("--sha256", required=True)
    prepare.add_argument("--checker", type=Path, required=True)
    prepare.add_argument("--checker-sha256", required=True)
    use = commands.add_parser("activate")
    use.add_argument("--sha256", required=True)
    use.add_argument("--checker", type=Path, required=True)
    use.add_argument(
        "--current", required=True, help="Reviewed launcher SHA-256 or absent."
    )
    use.add_argument(
        "--previous-revision",
        type=location,
        help=r"Current managed release. Omit for first install or the exact managed C:\afs editable shim.",
    )
    use.add_argument("--preview", action="store_true")
    commands.add_parser("rollback")
    args = parser.parse_args()
    if args.action == "stage":
        stage(args.revision, args.wheel, args.sha256, args.checker, args.checker_sha256)
    elif args.action == "activate":
        activate(
            args.revision,
            args.sha256,
            args.checker,
            args.current,
            args.previous_revision,
            preview=args.preview,
        )
    elif args.action == "rollback":
        rollback(args.revision)


if __name__ == "__main__":
    main()
