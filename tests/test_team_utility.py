"""Read-only Yaze snapshots, scratch-only compilation, sandboxed checks."""

from pathlib import Path
import sys

import pytest

from afs_scawful import team_utility as u


@pytest.fixture(scope="module")
def snapshot():
    if sys.platform != "darwin" or not (u.YAZE / "ext/imgui").is_dir():
        pytest.skip("requires pinned Mac Yaze and ImGui sources")
    u.check_imgui(live=False)
    return {path: u._blob(path) for path in u.HEADERS}, u._blob(".clang-format")


@pytest.mark.parametrize(
    "expr",
    [
        "",
        " ",
        "pixel += 3",
        "pixel ++",
        "pixel--",
        "pixel/*x*/",
        "pixel\n#define Z",
        "pixel // 1",
        "pixel()",
        "(pixel)()",
        "pixel ? 1",
        "pixel : 1",
        "pixel :: foo",
        "pixel + other",
        "int(pixel)",
        "pixel=0",
        "pixel *",
        "pixel;0",
        "0xfffffffF",
        "2147483648",
        "08",
        "1e2",
        "1.2",
        "pixel ? (1 : 0)",
        "1" * 401,
    ],
)
def test_rejects_unapproved_syntax(expr):
    with pytest.raises(ValueError, match="invalid expression"):
        u.validate_expression(expr, "pixel")


def test_expression_site_scope_and_grammar():
    u.validate_expression("!(pixel == 0) ? -pixel : 0xA", "pixel")
    u.validate_expression(
        "pixel ? (grid_size == 1 ? pixel : 0) : pixel % grid_size",
        ["pixel", "grid_size"],
    )
    for names in (["custom"], ["grid_size"], ["pixel", "untrusted"]):
        with pytest.raises(ValueError, match="invalid expression"):
            u.validate_expression("0", names)
    with pytest.raises(ValueError):
        u.validate_expression("grid_size", "pixel")


def _replace(files, site, expression):
    path = site["path"]
    src = files[path]
    return {**files, path: src[: site["start"]] + expression + src[site["end"] :]}


def test_correct_offsets_and_expression_only_boundary(snapshot):
    original, style = snapshot
    sites = u.catalog(original, style)
    assert len(sites) == 6 and set(sites) == set(u.SITES)
    candidate = _replace(original, sites["SnapToTile"], "pixel")
    candidate = _replace(
        candidate, sites["ResolveAdaptiveSheetGridLayout"], "item_count"
    )
    for name, site in u.catalog(candidate, style).items():
        assert (
            candidate[site["path"]][site["start"] : site["end"]] == site["expression"]
        )
        assert name in site["signature"]
    for bad in (
        {**original, "../evil.h": "x"},
        {**original, u.SNAP: original[u.SNAP] + "\n"},
        {
            **original,
            u.ACTIONS: original[u.ACTIONS].replace(
                "column_count = 1;", "column_count = 2;"
            ),
        },
        _replace(original, sites["SnapToTile"], "pixel; return pixel"),
        _replace(
            original, sites["ResolveAdaptiveSheetGridLayout"], "another_function()"
        ),
    ):
        with pytest.raises(ValueError):
            u.catalog(bad, style)
    with pytest.raises(ValueError):
        u.catalog(original, style + " ")


def test_reject_wrong_reference_or_probes(snapshot):
    orig, style = snapshot
    with pytest.raises(ValueError):
        u.verify({}, orig, style, [], "Y1")
    with pytest.raises(ValueError):
        u.verify(orig, orig, style, [], "Y3")
    for ex, vals in [
        ("Y1", [-65536]),
        ("Y1", [65536]),
        ("Y2", [-1]),
        ("Y2", [2147483648]),
        ("Y2", [True]),
        ("Y1", [1.5]),
        ("Y1", ["2"]),
        ("Y1", [1] * 257),
    ]:
        with pytest.raises(ValueError, match="invalid probes"):
            u.verify(orig, orig, style, vals, ex)


@pytest.mark.parametrize(
    ("exercise", "probes", "failed"),
    [
        ("Y1", [-8, -1, 0, 1], [-8, -1]),
        ("Y2", [0, 7, 2147483647], [2147483647]),
    ],
)
def test_exact_unmodified_failures_in_sandbox(
    snapshot, monkeypatch, exercise, probes, failed
):
    orig, style = snapshot
    run = u.subprocess.run
    sandbox = []

    def guarded(cmd, *args, **kwargs):
        if cmd[0] == "/usr/bin/sandbox-exec":
            assert "(deny default)" in cmd[2]
            assert kwargs["cwd"] == "/"
            sandbox.append(cmd)
        else:
            assert Path(cmd[0]).name != "verify"
        return run(cmd, *args, **kwargs)

    monkeypatch.setattr(u.subprocess, "run", guarded)
    result = u.verify(orig, orig, style, probes, exercise)
    assert len(sandbox) == 1
    assert result["names"] == sorted(u.SITES)
    assert result["failed"] == u.CASES[exercise]["fails"] == sorted(result["hints"])
    assert result["probes"] == failed
    assert result["returncode"] == 1 and result["status"] == "failed"


def test_signed_overflow_trapped_after_both_sites_change(snapshot):
    orig, style = snapshot
    sites = u.catalog(orig, style)
    candidate = orig
    # Reparenthesizing the existing overflowing arithmetic cannot earn a pass.
    for name in u.CASES["Y2"]["fails"]:
        site = sites[name]
        candidate = _replace(candidate, site, "(" + site["expression"] + ")")
    with pytest.raises(ValueError, match="invalid expression"):
        u.verify(orig, candidate, style, [], "Y2")
