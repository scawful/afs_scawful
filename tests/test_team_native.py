"""Offline header qualification. Never build or modify the Yaze checkout."""

import sys
from pathlib import Path

import pytest

from afs_scawful import team_native as native


@pytest.fixture(scope="module")
def snapshot():
    if sys.platform != "darwin" or not native.YAZE.is_dir():
        pytest.skip("requires the Mac Yaze fixture checkout")
    return {p: native._blob(p) for p in (native.POT, native.ROUTING)}, native._blob(
        ".clang-format"
    )


@pytest.mark.parametrize(
    "text",
    [
        "",
        "word = 2",
        "word",
        "++object_id",
        "object_id--",
        "object_id /* skip */",
        "sizeof(object_id)",
        "1; return 2",
        "#include <abc>",
        "other",
        "(0x10000)",
        "()",
        "(object_id",
        "object_id &&",
        "object_id==0x10 //",
        "object_id(9)",
        "0x1p+9",
        "object_id + 3.0",
        "object_id >> -D",
        "object_id?1:2",
    ],
)
def test_disallow_noninteger_syntax(text):
    with pytest.raises(ValueError, match="invalid expression"):
        native.validate_expression(text, "object_id")


def test_supported_expressions():
    native.validate_expression("((word >> 7) & 0x3f) * 8", "word")
    native.validate_expression("object_id == 0xFA8 || object_id == 0xFA9", "object_id")
    with pytest.raises(ValueError):
        native.validate_expression("payload + 1", "payload")


def test_catalog_includes_only_seven_return_sites(snapshot):
    original, style = snapshot
    files = {
        **original,
        native.POT: original[native.POT].replace("word >> 1", "word >> 12"),
    }
    entries = native.catalog(files, style)
    assert len(entries) == 7
    assert "EncodePotItemPosition" not in entries
    assert entries["PotItemPixelX"]["expression"] == "((word >> 12) & 63) * 8"
    assert entries["PotItemPixelY"]["expression"] == "((word >> 7) & 63) * 8"
    for name, info in entries.items():
        assert files[info["path"]][info["start"] : info["end"]] == info["expression"]
        assert name in info["signature"] and info["parameter"] in info["signature"]


def test_reject_changes_outside_pinned_sites(snapshot):
    original, style = snapshot
    for changed in [
        {**original, "../header.h": ""},
        {**original, native.POT: original[native.POT].replace("0xFFFF", "0xFFFE")},
        {**original, native.ROUTING: original[native.ROUTING] + "\n"},
        {
            **original,
            native.POT: original[native.POT].replace("word >> 7", "some_call(word)"),
        },
    ]:
        with pytest.raises(ValueError):
            native.catalog(changed, style)
    with pytest.raises(ValueError):
        native.catalog(original, style + "\n")
    with pytest.raises(ValueError):
        native.verify({}, original, style, [])
    for values in [[True], [2.5], [-1], [65536], ["3"]]:
        with pytest.raises(ValueError):
            native.verify(original, original, style, values)


def test_exhaustive_and_probe_results(snapshot, monkeypatch):
    original, style = snapshot
    before = native.subprocess.run
    sandbox_runs = []

    def checked(command, *args, **kwargs):
        if isinstance(command, list) and command[0] == "/usr/bin/sandbox-exec":
            sandbox_runs.append(command)
            assert "(deny default)" in command[2]
        elif isinstance(command, list):
            assert Path(command[0]).name != "verify"
        return before(command, *args, **kwargs)

    monkeypatch.setattr(native.subprocess, "run", checked)
    good = native.verify(original, original, style, [])
    assert good == dict(
        names=sorted(native.catalog(original, style)),
        status="passed",
        failed=[],
        probes=[],
        returncode=0,
    )
    modified = {
        native.POT: original[native.POT].replace(
            "((word >> 1) & 63) * 8", "((word >> 1) & 63) * 8 + (word == 65535)"
        ),
        native.ROUTING: original[native.ROUTING].replace("== 0xFA6 ||", "== 0xFA5 ||"),
    }
    bad = native.verify(original, modified, style, [0, 0xFA6, 0xFA7])
    assert bad == dict(
        good,
        status="failed",
        returncode=1,
        failed=["IsNorthMixedStraightInterroomObject", "PotItemPixelX"],
        probes=[0xFA6],
    )
    assert len(sandbox_runs) == 2
