import json
import shutil
import subprocess
from pathlib import PureWindowsPath

import pytest

from scripts import afs_release as release


@pytest.fixture
def staged(tmp_path, monkeypatch):
    monkeypatch.setattr(release, "HOME", tmp_path)
    monkeypatch.setattr(release, "BASE", tmp_path / ".local/share/afs")
    monkeypatch.setattr(release, "WINDOWS", False)
    folder = release.location("0123456789ab")
    _, cli = release.command_paths(folder)
    cli.parent.mkdir(parents=True)
    cli.write_bytes(b"fixture")
    cli.chmod(0o700)
    checker = tmp_path / "check.py"
    checker.write_bytes(b"probe")
    wheel = "0" * 64
    (folder / "wheel.sha256").write_text(wheel + "\n")
    (folder / "packet-verified.json").write_text(
        json.dumps(
            {
                "wheel_sha256": wheel,
                "cli_sha256": release.digest(cli.read_bytes()),
                "checker_sha256": release.digest(checker.read_bytes()),
            }
        )
    )
    return folder, wheel, checker


def test_windows_pins_and_caller_overrides():
    old = PureWindowsPath(r"C:\Users\me\.local\share\afs\releases\0123456789ab")
    new = old.with_name("abcd1234abcd")
    lines = [
        f'if /i "%AFS_ROOT:/=\\%"=="C:\\afs" set "AFS_ROOT={old}"',
        f'if not defined AFS_ROOT set "AFS_ROOT={old}"',
        r'if not defined AFS_CONTEXT_ROOT set "AFS_CONTEXT_ROOT=D:\.context"',
        f'"{old}\\.venv\\Scripts\\afs.exe" %*',
        "exit /b %errorlevel%",
    ]
    data = ("\r\n".join(lines) + "\r\n").encode()
    result = release.replace_windows_root(data, old, new)
    assert result.startswith(b"if not defined AFS_ROOT")
    assert b"\n" not in result.replace(b"\r\n", b"")
    assert result.count(str(new).encode()) == 3
    assert result.splitlines()[2] == lines[2].encode()
    assert result.endswith(b"exit /b %errorlevel%\r\n")
    with pytest.raises(ValueError):
        release.replace_windows_root(data, new, old)


def test_managed_editable_to_release_and_next_pin(monkeypatch):
    monkeypatch.setattr(release, "WINDOWS", True)
    editable = (
        b"@echo off\r\n"
        b"rem Managed launcher for the C:\\afs editable environment\r\n"
        b'"C:\\afs\\.venv\\Scripts\\afs.exe" %*\r\n'
    )
    path = PureWindowsPath(r"C:\Users\Full Name\.local\share\afs\releases\0123456789ab")
    pinned = release.candidate(path, None, editable)
    assert b'if not defined AFS_ROOT set "AFS_ROOT=' in pinned
    assert b'if /i "%AFS_ROOT:/=\\%"=="C:\\afs" set "AFS_ROOT=' in pinned
    assert b"AFS_CONTEXT_ROOT" not in pinned and b"D:" not in pinned
    assert pinned.count(str(path).encode()) == 3
    assert pinned.endswith(b'\\Scripts\\afs.exe" %*\r\nexit /b %errorlevel%\r\n')
    new = path.with_name("abcdef012345")
    assert release.candidate(new, path, pinned) == release.candidate(
        new, None, editable
    )
    for invalid in (pinned, editable + b"rem custom setup\r\n", b""):
        with pytest.raises(ValueError, match="custom Windows launchers"):
            release.candidate(path, None, invalid)
    with pytest.raises(ValueError, match="expansion"):
        release.candidate(path / "%TEMP%", None, editable)


def test_preview_install_and_rollback(staged, monkeypatch):
    checks = []

    def probe(root, command, checker):
        assert str(release.command_paths(root)[1]) in command.read_text()
        checks.append(command)

    monkeypatch.setattr(release, "exercise", probe)
    release.activate(*staged, "absent", preview=True)
    assert len(checks) == 1 and not release.target().exists()
    release.activate(*staged, "absent")
    assert len(checks) == 3 and checks[2] == release.target()
    assert release.target().read_text().endswith(' "$@"\n')
    assert release.target().stat().st_mode & 0o111
    release.rollback(staged[0])
    assert not release.target().exists()


def test_rollback_refuses_new_edits(staged, monkeypatch):
    monkeypatch.setattr(release, "exercise", lambda *args: None)
    release.activate(*staged, "absent")
    release.target().write_text("changed after activation")
    with pytest.raises(ValueError, match="changed"):
        release.rollback(staged[0])
    assert release.target().read_text() == "changed after activation"


def test_activation_failure_restores_absence(staged, monkeypatch):
    def probe(root, command, checker):
        if command == release.target():
            raise subprocess.TimeoutExpired(str(command), 1)

    monkeypatch.setattr(release, "exercise", probe)
    with pytest.raises(subprocess.TimeoutExpired):
        release.activate(*staged, "absent")
    assert not release.target().exists()


def test_tampered_checker_is_never_run(staged):
    staged[2].write_text("changed after review")
    with pytest.raises(ValueError, match="verify this wheel"):
        release.activate(*staged, "absent")
    assert not release.target().exists()


def test_existing_launcher_and_link_are_preserved(staged):
    path = release.target()
    path.parent.mkdir()
    path.symlink_to(staged[2])
    with pytest.raises(ValueError, match="linked"):
        release.activate(*staged, "absent")
    path.unlink()
    path.write_text("keep")
    with pytest.raises(ValueError, match="appeared"):
        release.activate(*staged, "absent")
    assert path.read_text() == "keep"


def test_mismatch_does_not_clobber_recent_changes(tmp_path):
    original = tmp_path / "afs"
    release.publish(original, b"updated")
    with pytest.raises(ValueError, match="Changed"):
        release.publish(original, b"mine", b"earlier")
    assert original.read_bytes() == b"updated"


def test_windows_recover_original_bytes(staged, monkeypatch):
    folder = staged[0]
    monkeypatch.setattr(release, "WINDOWS", True)
    path = release.target()
    previous = b"@echo off\r\nrem initial\r\n"
    active = b"@echo off\r\nrem activated\r\n"
    release.publish(path, active)
    release.publish(folder / "launcher.before", previous)
    record = {
        "previous": release.digest(previous),
        "next": release.digest(active),
        "path": str(path),
    }
    (folder / "launcher.json").write_text(json.dumps(record))
    release.rollback(folder)
    assert path.read_bytes() == previous


@pytest.fixture
def managed(staged, monkeypatch):
    monkeypatch.setattr(release, "exercise", lambda *args: None)
    old = staged[0].with_name("abcdef012345")
    shutil.copytree(staged[0], old)
    release.activate(old, *staged[1:], "absent")
    return old, release.target().read_bytes()


def test_posix_upgrade_preview_and_rollback(staged, managed):
    old, previous = managed
    current = release.digest(previous)
    release.activate(*staged, current, old, preview=True)
    assert release.target().read_bytes() == previous
    assert not (staged[0] / "launcher.json").exists()
    release.activate(*staged, current, old)
    assert release.target().read_bytes() == release.candidate(staged[0], None, None)
    release.rollback(staged[0])
    assert release.target().read_bytes() == previous
    release.rollback(old)
    assert not release.target().exists()


def test_posix_requires_exact_previous_pin(staged, managed):
    old, previous = managed
    for pin, data in (
        (None, previous),
        (staged[0], previous),
        (old, previous + b"# custom\n"),
        (old, b"#!/bin/sh\nexit 0\n"),
        (old, None),
    ):
        with pytest.raises(ValueError):
            release.candidate(staged[0], pin, data)


def test_posix_requires_prior_verification(staged, managed):
    old, previous = managed
    (old / "launcher.json").write_text("{}")
    with pytest.raises(ValueError, match="previous"):
        release.activate(*staged, release.digest(previous), old)
    assert release.target().read_bytes() == previous


def test_posix_failed_upgrade_restores_pin(staged, managed, monkeypatch):
    old, previous = managed

    def probe(root, command, checker):
        if command == release.target():
            raise subprocess.TimeoutExpired(str(command), 1)

    monkeypatch.setattr(release, "exercise", probe)
    with pytest.raises(subprocess.TimeoutExpired):
        release.activate(*staged, release.digest(previous), old)
    assert release.target().read_bytes() == previous


def test_posix_refuses_damaged_rollback_cli(staged, managed):
    old, previous = managed
    _, cli = release.command_paths(old)
    cli.write_bytes(b"changed")
    with pytest.raises(ValueError, match="previous"):
        release.activate(*staged, release.digest(previous), old)
    assert release.target().read_bytes() == previous
