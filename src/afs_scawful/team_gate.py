"""Compile on explicit request. The agent queue never supplies executable paths."""

import hashlib
import os
from pathlib import Path
import subprocess
import tempfile

from . import local_patch as p

SOURCE = Path(__file__).resolve().with_suffix(".cc")
TOOLS = Path.home() / ".local/state/afs/team-tools"


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def directory():
    return TOOLS / digest(SOURCE)


def build():
    # The rename publishes both files together. Competing builds never overwrite
    # a previously accepted binary.
    p.secure_mkdir(TOOLS)
    # Compile the exact bytes that determine the installation directory.
    source = SOURCE.read_bytes()
    dest = TOOLS / hashlib.sha256(source).hexdigest()
    if not dest.exists():
        with tempfile.TemporaryDirectory(dir=TOOLS) as td:
            stage = Path(td) / "stage"
            stage.mkdir(mode=0o700)
            exe = stage / "gate"
            subprocess.run(
                [
                    "/usr/bin/clang++",
                    "-std=c++17",
                    "-Wall",
                    "-Wextra",
                    "-Werror",
                    "-pedantic",
                    "-x",
                    "c++",
                    "-",
                    "-o",
                    str(exe),
                ],
                input=source,
                timeout=90,
                check=True,
            )
            exe.chmod(0o500)
            p.publish(
                stage / "build.json",
                p.encode(dict(source=dest.name, binary=digest(exe))),
            )
            if not dest.exists():
                stage.rename(dest)
    return _installed(dest)


def installed():
    return _installed(directory())


def _installed(dest):
    exe = dest / "gate"
    p.require(
        exe.is_file()
        and exe.resolve() == exe
        and exe.stat().st_uid == os.getuid()
        and not exe.stat().st_mode & 0o022,
        "build the local team gate first",
    )
    info = p.read(dest / "build.json")
    p.require(info == dict(source=dest.name, binary=digest(exe)), "team gate changed")
    return info


# Only the original pinned checker can replay pre-role packets. Never use a
# path supplied by a receipt, or pass a role change to an old checker.
_LEGACY = "91bc27f7dbc965f697624343bb599650e916cb8d837b19ea846ad9ae0660ed6a"


def next_assignment(packet, receipts, pin, *, lead=None):
    legacy = pin.get("source") == _LEGACY
    p.require(
        lead is None or (not legacy and lead in ("devstral", "gemma12")),
        "invalid team lead",
    )
    dest = TOOLS / _LEGACY if legacy else directory()
    p.require(_installed(dest) == pin, "wrong native gate")
    lines = [packet] if legacy else [packet, lead or "gemma12"]
    for r in receipts:
        lines.append(
            " ".join(
                map(
                    str,
                    (
                        r["stage"],
                        r["actor"],
                        r["parent"],
                        p.sha(p.encode(r)),
                        r["before"],
                        r["after"],
                        len(r["calls"]),
                    ),
                )
            )
        )
    result = subprocess.run(
        [str(dest / "gate")],
        input="\n".join(lines) + "\n",
        capture_output=True,
        text=True,
        timeout=5,
    )
    p.require(result.returncode == 0, "invalid team handoff chain")
    stage, actor = result.stdout.split()
    return stage, actor
