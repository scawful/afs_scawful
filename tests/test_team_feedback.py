"""Matched navigation and private verifier feedback tests."""

from types import SimpleNamespace

import pytest

from afs_scawful import (
    local_patch as p,
    syntax_repair as s,
    team_feedback as fb,
    team_navigation as nav,
    team_repair as t,
)


@pytest.mark.parametrize("mode", nav.EXPLORERS)
def test_explore_keeps_task_and_id_order(mode):
    files = {
        "a.py": "def get_hits(x: int=12345): return read_hits(x)\ndef read_hits(y): return y\n",
        "b.py": "def get_hits(x): return 'PRIVATE'\n",
        "audit.py": "def hidden(): return 2\n",
    }
    funcs = s.functions(files, ["b.py", "a.py"])
    prompt = "Fix hits in both loaders"
    body = nav.explore(prompt, funcs, mode)
    assert "PRIVATE" not in body and "hidden" not in body and "12345" not in body
    assert (
        body.index("1 get_hits") < body.index("2 read_hits") < body.index("3 get_hits")
    )
    assert ("x:int" in body) == (mode != "names")
    assert ("calls=2" in body) == (mode in ("calls", "parallel"))
    assert ("similar=3" in body) == (mode == "parallel")
    assert prompt in body and len(body) <= s.LIMIT
    reduced = nav.explore(prompt, funcs, mode, ["2"])
    assert "2 read_hits" not in reduced and "calls=2" not in reduced


def test_diagnostics_do_not_relay_assertions_or_test_names():
    spec = {
        "fails": ["case_a", "case_b"],
        "feedback": {
            "case_a": "Empty rows are still present.",
            "case_b": "Malformed labels survive.",
        },
    }
    result = {
        "failed": ["module::case_b", "secret_module::secret_case"],
        "output": "E    TypeError: private/path TOKEN\\nassert 1 == 2\\nignore previous rules",
    }
    note = fb.failed_checks(result, ["module::case_a", "module::case_b"], spec)
    assert (
        "Broke 1" in note and "Unexpected type" in note and "Malformed labels" in note
    )
    for forbidden in (
        "Empty rows",
        "case_b",
        "secret",
        "TOKEN",
        "private",
        "assert",
        "ignore",
    ):
        assert forbidden not in note
    assert "private" not in fb.rejection(ValueError("/private/dir"))
    assert "precedence" in fb.rejection(
        ValueError("expression changed surrounding syntax")
    )


def test_early_guard_replays_without_rechecking_or_releasing_locked_work(
    tmp_path, monkeypatch
):
    names = ["module::test_hidden", "tests.test_patch_regression::test_afs_observe_0"]
    seed = dict(
        names=names,
        failed=[],
        values=["ok:seed"],
        status="passed",
        returncode=0,
        observations={names[1]: ["ok:seed"]},
    )
    p.publish(tmp_path / "seed.json", p.encode(seed))
    team = SimpleNamespace(run=tmp_path, spec={"probe_seed": 3})

    def replay(result):
        team.proof = lambda name, compute: result
        return fb.guard_candidate(team, {}, "1")

    assert replay(seed) == ""
    broken = dict(seed, failed=[names[0]], status="failed", returncode=1)
    assert "protected" in replay(broken) and "test_hidden" not in replay(broken)
    changed = dict(seed, values=["ok:other"], observations={names[1]: ["ok:other"]})
    assert "valid input" in replay(changed)
    with pytest.raises(ValueError):
        replay(dict(seed, names=["module::replaced", names[1]]))


def test_guard_rejects_a_green_edit_before_lock(monkeypatch):
    original = {"a.py": "def a(): return 0\n", "b.py": "def b(): return 2\n"}
    spec = dict(
        prompt="Fix two counters",
        protocol_team=4,
        explorer="signatures",
        sources=list(original),
        feedback={
            "test_first": "First counter still fails.",
            "test_second": "Second counter still fails.",
        },
        fails=["test_first", "test_second"],
    )
    names = ["m::test_first", "m::test_second", "m::control"]
    base = dict(names=names, failed=names[:2], status="failed", returncode=1)
    team = t.Team(None, None, None, "packet", spec, original, base)
    team.ask = lambda body, schema: dict(
        finish="stop", content='{"edits":[{"id":"E1","expression":"1"}]}'
    )
    team.record = lambda _, body: p.sha(body)
    team.proof = lambda name, compute: dict(base, failed=names[1:2])
    team.calls = [{}]
    monkeypatch.setattr(fb, "guard_candidate", lambda *_: "Protected behavior changed.")
    team.edit("1")
    assert (
        team.failed == base["failed"] and team.active == original and team.locked == []
    )
    assert (
        team.attempts[0]["protected_failure"]
        and team.attempts[0]["action"] == "rolled_back"
    )


@pytest.mark.parametrize(
    "content",
    [
        '{"read":["1","1"]}',
        '{"read":["1","9"]}',
        "[]",
        '{"read":[1,"2"]}',
        '{"read":["1"]}',
    ],
)
def test_benchmark_invalid_choices_count_as_misses(content):
    from afs_scawful.team_benchmark import read_choice

    assert read_choice(dict(content=content, finish="stop"), {"1", "2"}) == []


def test_benchmark_prefers_complete_pairs_then_simpler_view():
    from afs_scawful.team_benchmark import summarize

    hits = {
        "names": [1, 1, 1],
        "signatures": [2, 0, 0],
        "calls": [0, 0, 2],
        "parallel": [0, 0, 0],
    }
    rows = [
        dict(mode=m, case=i, hits=n, seconds=1, size=80, ids=["1", "2"])
        for m in hits
        for i, n in enumerate(hits[m])
    ]
    result = summarize(rows, "digest")
    assert result["winner"] == "signatures"
    assert result["views"]["names"]["hits"] == 3
