"""Guard the real Yaze utility catalog and its native verifier."""

from pathlib import Path
import sys

import pytest

from afs_scawful import team_cpp as cpp, team_cpp_cases as c, team_tasks


@pytest.fixture(scope="module")
def snapshot():
    if sys.platform != "darwin" or not (c.YAZE / ".git").exists():
        pytest.skip("requires pinned local Mac Yaze sources")
    if not Path(c.n.CLANG).is_file() or not Path(c.n.GTEST).is_dir():
        pytest.skip("requires Clang and the local GoogleTest headers")
    return {path: c._blob(path) for path in c.HEADERS}, c._blob(".clang-format")


def test_disjoint_targets_and_independent_backends():
    assert set(c.CASES) == {"Y3", "Y4", "Y5", "Y6"}
    targets = []
    for name, spec in c.CASES.items():
        assert team_tasks.backend_for(name) is c
        assert len(spec["fails"]) == 2
        targets.extend(spec["fails"])
    assert len(targets) == len(set(targets)) == 8
    assert set(targets) == set(c.SITES)
    assert not set(c.SITES) & c.u.SITES.keys()
    assert not set(c.HEADERS) & set(c.u.HEADERS)
    assert team_tasks.backend_for("Y2") is c.u
    with pytest.raises(ValueError):
        team_tasks.backend_for("Y7")


@pytest.mark.parametrize(
    "expr",
    [
        "",
        " ",
        "pc; 0",
        "pc++",
        "--pc",
        "pc+0//",
        "pc/*text*/",
        "pc\n",
        "pc()",
        "(pc)(0)",
        "int(pc)",
        "pc = 0",
        "pc ? 1",
        "pc : 2",
        "pc & other",
        "*pc",
        "0x100000000",
        "4294967296u",
        "1ll",
        "1.0",
        "01",
        "pc +",
        "pc + 0" * 80,
    ],
)
def test_denies_statements_calls_and_unknown_names(expr):
    with pytest.raises(ValueError, match="invalid expression"):
        c.validate_expression(expr, c.SITES["IsValidBank00PatternPc"][1])


def test_only_the_approved_parameters_are_visible():
    params = c.SITES["IsValidBank00PatternPc"][1]
    c.validate_expression("(pc >> 1) & 0xffffffffu", params)
    c.validate_expression("pc ? pc + 7 : 8", params)
    with pytest.raises(ValueError):
        c.validate_expression("pc", ["pc", "foreign"])
    with pytest.raises(ValueError):
        c.validate_expression("delta", params)


def test_compiled_slices_preserve_definitions_and_lexical_offsets(snapshot):
    original, style = snapshot
    source, offsets = c._translation(original)
    sites = c.catalog(original, style)
    assert len(sites) == 8
    for name, site in sites.items():
        path = site["path"]
        start, end = c._function(path, name)
        assert offsets[name][0] == start
        assert source.count(original[path][start:end]) == 1
        assert original[path][site["start"] : site["end"]] == site["expression"]
        assert name in site["signature"]
        assert start < site["start"] < site["end"] < end
    assert sites["StepFrameIndex"]["expression"] == "current + delta"
    assert sites["StepScratchPageIndex"]["expression"] == "current_idx + delta"
    changed = cpp.replace(original, sites["StepFrameIndex"], "current", c)
    assert c.catalog(changed, style)["StepFrameIndex"]["expression"] == "current"
    assert "std::clamp(current, 0, frame_count - 1)" in c._translation(changed)[0]
    assert c.catalog(original, style) == sites


def test_rejects_surrounding_and_unrelated_changes(snapshot):
    original, style = snapshot
    site = c.catalog(original, style)["StepFrameIndex"]
    path = site["path"]
    for candidate in (
        {**original, "extra.cc": ""},
        {**original, path: "\n" + original[path]},
        {**original, c.ROOM: original[c.ROOM] + "\n"},
        {
            **original,
            path: original[path][: site["start"]]
            + "current, 9"
            + original[path][site["end"] :],
        },
    ):
        with pytest.raises(ValueError):
            c.catalog(candidate, style)
    with pytest.raises(ValueError):
        c.catalog(original, style + "\n")
    with pytest.raises(ValueError):
        c.verify({**original, path: ""}, original, style, [], "Y3")


@pytest.mark.parametrize("case", sorted(c.CASES))
def test_probe_domain_is_inclusive_and_integer_only(snapshot, case):
    original, style = snapshot
    spec = c.CASES[case]
    for invalid in (
        [True],
        [1.5],
        [spec["minimum"] - 1],
        [spec["maximum"] + 1],
        [0] * 257,
    ):
        with pytest.raises(ValueError, match="invalid probes"):
            c.verify(original, original, style, invalid, case)


@pytest.mark.parametrize(
    ("case", "extra"),
    [
        ("Y3", [-1, 1]),
        ("Y4", [0, 99]),
        ("Y5", [0xFFFFFFFE, 0x1008000]),
        ("Y6", [144, 65536]),
    ],
)
def test_two_original_failures_and_six_live_controls(snapshot, case, extra):
    original, style = snapshot
    spec = c.CASES[case]
    probes = [spec["minimum"], spec["maximum"], *extra]
    result = c.verify(original, original, style, probes, case)
    assert result["names"] == sorted(c.SITES)
    assert result["failed"] == sorted(spec["fails"])
    assert set(extra) <= set(result["probes"]) <= set(probes)
    assert set(result["hints"]) == set(spec["fails"])
    assert result["returncode"] == 1


def test_missing_native_output_is_not_a_pass(snapshot, monkeypatch):
    original, style = snapshot

    def silent(*args):
        return c.subprocess.CompletedProcess([], 0, "", "")

    monkeypatch.setattr(c, "_run_sandbox", silent)
    with pytest.raises(ValueError, match="incomplete sandboxed"):
        c.verify(original, original, style, [], "Y3")
