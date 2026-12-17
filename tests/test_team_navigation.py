"""Offline coverage for source navigation, recovery feedback and transport limits."""

import json
import re
import subprocess
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest

from afs_scawful import (
    local_patch as p,
    syntax_repair as s,
    team_navigation as nav,
    team_repair as t,
)


def test_index_preserves_ids_and_omits_defaults_bodies_and_test_files():
    files = {
        "a.py": """
@decorate('private_decorator')
def load(a: list['private_type'], /, b: 'private_name' = 'private_default',
         *items, kind: module.Kind = construct(), **options) -> list[int]:
    return 'private_body'

class Store:
    def open(self): return load([])

def run(): return Store().open()
""",
        "b.py": "def more(): return 1",
        "hidden.py": "def private_support(): return 7",
        p.REGRESSION: "def test_private(): assert False",
    }
    spec = dict(prompt="Fix loading.", sources=["b.py", "a.py"], protocol_team=2)
    funcs = s.functions(files, spec["sources"])
    body = nav.initial(spec, files)
    assert body == nav.index(spec["prompt"], funcs)
    assert "private" not in body and "construct" not in body
    assert "hidden.py" not in body and p.REGRESSION not in body
    assert "1 load(a:list, b, items, kind:Kind, options) -> list" in body
    # Functions keep their source IDs even when rows are sorted by line.
    assert re.findall(r"^(\d+) ", body, re.M) == ["1", "3", "2", "4"]
    assert "3 Store.open(self) calls=1" in body
    assert s.selection(["3", "2"], funcs) == ["3", "2"]
    legacy = dict(spec, protocol_team=1)
    assert (
        nav.initial(legacy, files)
        == s.context(
            legacy["prompt"],
            files,
            legacy["sources"],
            [],
            "Locate the affected functions.",
        )[0]
    )


def test_edges_are_local_unambiguous_and_exclude_nested_code():
    files = {
        "a.py": """
def entry():
    def inside(): return hidden()
    local = lambda: hidden()
    external.run()
    duplicate()
    return run() + run()
def run(): return 2
def hidden(): pass
def duplicate(): pass
def duplicate(): pass
class Handler:
    def first(self): return self.next()
    @classmethod
    def next(cls): return cls.last()
    async def last(self): return run()
""",
        "b.py": "def run(): pass",
    }
    funcs = s.functions(files, files)
    graph = nav.graph(funcs)
    assert graph["1"]["calls"] == ["2"]
    assert graph["2"]["callers"] == ["1", "8"]
    assert graph["6"]["calls"] == ["7"]
    assert graph["7"]["calls"] == ["8"]
    assert graph["8"]["near"] == ["7"] and not graph["9"]["near"]
    assert "callers: 6 Handler.first" in nav.related(funcs, "7")
    assert not graph["9"]["callers"]


def test_bounded_index_falls_back_without_dropping_rows():
    files = {
        "m.py": "".join(f"def item{i}({'argument' * 16}): pass\n" for i in range(340))
    }
    funcs = s.functions(files, files)
    text = nav.index("test", funcs)
    assert len(text) <= s.LIMIT - 1600
    assert re.findall(r"^(\d+) ", text, re.M) == list(funcs)
    assert "argument" * 8 not in text
    with pytest.raises(ValueError, match="budget"):
        nav.index("x" * s.LIMIT, funcs)


def test_alternatives_prefer_parallel_scope_and_limit_suggestions():
    files = {
        "a.py": "def read(): return lookup()\ndef lookup(): return 1",
        "b.py": "def read(): return 0",
        "c.py": "".join(f"def lookup{i}(): return 1\n" for i in range(15)),
    }
    funcs = s.functions(files, files)
    suggestions = nav.alternatives(funcs, [{"key": "1"}], ["2"], "lookup")
    assert suggestions.split(": ")[-1].split(", ")[0] == "3 read"
    assert len(suggestions.split(": ")[-1].split(", ")) == 8
    assert "1 read" not in suggestions and " 2 lookup" not in suggestions
    assert nav.alternatives(funcs, [], [], "unrelated") == ""


@pytest.mark.parametrize(
    "bad",
    [
        {"left": "Missing right."},
        {"left": "extra", "right": "entry", "other": "surplus"},
        {"left": "traceback\nprint()", "right": "safe"},
        {"left": "tests/private.py", "right": "safe"},
        {"left": "Report left", "right": "safe"},
        {"left": "x" * 181, "right": "safe"},
        {"left": 4, "right": "safe"},
    ],
)
def test_symptoms_reject_partial_or_untrusted_data(bad):
    with pytest.raises(ValueError, match="plain symptom"):
        nav.feedback({"fails": ["left", "right"], "feedback": bad})
    assert nav.symptoms({}, ["private::field"]) == ""


@pytest.fixture
def team():
    files = {
        "a.py": "def first(): return 1\ndef second(): return 2\ndef skip(): pass",
        "b.py": "def fourth(): return 4\ndef fifth(): return 5",
        p.REGRESSION: "def test_private(): assert False",
    }
    spec = dict(
        protocol_team=2,
        sources=["a.py", "b.py"],
        prompt="Repair the counters.",
        fails=["test_fixed", "test_pending"],
        feedback={"test_fixed": "Count is low.", "test_pending": "Total is high."},
    )
    obj = t.Team(
        None, None, None, "", spec, files, {"failed": ["private::test_pending"]}
    )
    obj.calls = []
    return obj


def _script(team, *replies):
    responses = iter(replies)

    def ask(prompt, schema):
        assert len(prompt) <= s.LIMIT
        assert "test_pending" not in prompt and "private" not in prompt
        team.calls.append((prompt, schema))
        return dict(content=json.dumps(next(responses)), finish="stop")

    team.ask = ask


@pytest.mark.parametrize(
    "bad", [["first", "second"], [1, 2], ["1", "1"], ["1"], ["0", "2"]]
)
def test_locator_retries_malformed_ids_once(team, bad):
    _script(team, {"read": bad}, {"read": ["5", "1"]})
    team.locate(False)
    assert team.selected == ["5", "1"] and len(team.calls) == 2
    schema = team.calls[0][1]["properties"]["read"]
    assert (schema["minItems"], schema["maxItems"]) == (2, 4)
    assert schema["items"]["enum"] == ["1", "2", "3", "4", "5"]


@pytest.mark.parametrize("bad", [["1"], ["2", "3", "4", "5"]])
def test_recovery_rejects_locked_or_excess_choices(team, bad):
    team.locked = ["1"]
    team.attempts = [dict(key="1", action="retained")]
    _script(team, {"read": bad})
    team.locate(True)
    assert team.selected == [] and len(team.calls) == 1
    prompt, schema = team.calls[0]
    options = schema["properties"]["read"]
    assert (options["minItems"], options["maxItems"]) == (1, 3)
    assert options["items"]["enum"] == ["2", "3", "4", "5"]
    assert "Total is high." in prompt and "Count is low." not in prompt
    assert "\n1 first" not in prompt


def test_recovery_falls_back_to_unlocked_choice_and_sanitizes_hints(team):
    team.locked = ["1"]
    team.selected = ["1", "3", "2"]  # skip the locked and uneditable functions
    _script(
        team,
        {"read": ["1"]},
        {"edits": [{"id": "E1", "expression": "private("}]},
        {"edits": [{"id": "E1", "expression": "private_helper()"}]},
        {"edits": [{"id": "E999", "expression": "2"}]},
    )
    team.repair(True)
    assert len(team.calls) == 4 and team.active == team.original
    assert [a["key"] for a in team.attempts] == ["2", "2", "2"]
    for prompt, schema in team.calls[1:]:
        assert "def second()" in prompt and "def first()" not in prompt
        assert "Total is high." in prompt and "Count is low." not in prompt
        assert schema["properties"]["edits"]["items"]["properties"]["id"]["enum"] == [
            "E1"
        ]
    assert "Invalid Python expression" in team.calls[2][0]
    assert "new call was blocked" in team.calls[3][0]
    assert "E numbers" in team.attempts[-1]["hint"]
    assert "private" not in nav.hint(ValueError("private compiler message"))


def _failure(code):
    return subprocess.CalledProcessError(code, "offline")


@pytest.mark.parametrize("succeeds", [True, False])
def test_retry_only_transport_loss_with_bounded_backoff(monkeypatch, succeeds):
    sleep = Mock()
    monkeypatch.setattr(s.time, "sleep", sleep)
    read = Mock(
        side_effect=[_failure(255), _failure(255), "OK" if succeeds else _failure(255)]
    )
    if succeeds:
        assert s._read_mm(read, "metadata") == "OK"
    else:
        with pytest.raises(subprocess.CalledProcessError) as raised:
            s._read_mm(read, "metadata")
        assert raised.value.returncode == 255
    assert read.call_args_list == [call("metadata")] * 3
    assert sleep.call_args_list == [call(1), call(3)]


@pytest.mark.parametrize(
    "failure", [_failure(1), _failure(28), TimeoutError(), ValueError()]
)
def test_non_transport_errors_propagate_immediately(monkeypatch, failure):
    sleep = Mock()
    monkeypatch.setattr(s.time, "sleep", sleep)
    read = Mock(side_effect=failure)
    with pytest.raises(type(failure)) as raised:
        s._read_mm(read)
    assert raised.value is failure
    read.assert_called_once_with()
    sleep.assert_not_called()


@pytest.mark.parametrize("loaded", [False, True])
def test_send_retries_metadata_but_never_resubmits_a_post(monkeypatch, loaded):
    profile = "gemma12"
    models = dict(
        models=[
            dict(key=s.MODELS[profile], loaded_instances=[{"id": "afs-" + profile}])
        ]
    )
    lease = Mock()
    lease.acquire.return_value = {"token": "fixture"}
    sleep = Mock()
    gpu = Mock(side_effect=[_failure(255), dict(free_mib=16000)])
    remote = Mock(
        side_effect=[
            _failure(255),
            json.dumps({profile: dict(available=True, loaded=loaded)}),
            json.dumps(models if loaded else {"models": []}),
            *([json.dumps(models)] if loaded else []),
            _failure(255),
        ]
    )
    monkeypatch.setattr(s, "leases", lease)
    monkeypatch.setattr(s.time, "sleep", sleep)
    monkeypatch.setattr(p, "gpu", gpu)
    monkeypatch.setattr(p, "remote", remote)
    with pytest.raises(subprocess.CalledProcessError) as raised:
        s.send(profile, "offline", SimpleNamespace(id="fixture"), lambda: None)
    assert raised.value.returncode == 255
    assert sleep.call_args_list == [call(1), call(1)]
    posts = [req.args for req in remote.call_args_list if len(req.args) == 2]
    assert len(posts) == 1
    assert posts[0][0].endswith("/chat/completions" if loaded else "/chat")
    lease.release.assert_called_once_with(
        lease.lease_path.return_value, token="fixture"
    )


def test_boundary_proof_blocks_false_pass_and_detects_drift(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from afs_scawful import team_scorecard as card

    root = tmp_path.resolve()
    team = SimpleNamespace(
        spec={"protocol_team": 2},
        root=root,
        run=root,
        tip="tip",
        packet="packet",
        active={"a": "new"},
        original={"a": "old"},
        receipts=[{"patch": "diff"}],
        job=SimpleNamespace(id="id"),
        next=lambda: ("close", "owner"),
        review={"status": "eligible"},
    )

    def check(root, files, only, phase):
        assert files[card.p.REGRESSION] == "secret" and only == card.p.REGRESSION
        return dict(names=["a", "b"], failed=["a"], status="failed", returncode=1)

    monkeypatch.setattr(card.p, "check", check)
    proof = card.boundary_review(team, tests="secret")
    with pytest.raises(ValueError, match="cannot omit"):
        card.outcome(team, "")
    with pytest.raises(ValueError, match="suite changed"):
        card.boundary_review(team, tests="replacement")
    assert card.boundary_review(team, tests="secret") == proof
    assert card.outcome(team, "", proof)["status"] == "held"
    assert card.outcome(team, "", dict(proof, after=["b"]))["status"] == "regression"
    assert card.outcome(team, "", dict(proof, after=[]))["status"] == "verified"
    monkeypatch.setattr(card.p, "check", None)
    assert proof == card.boundary_review(team, receipt=proof)
    (root / "boundary.json").write_text("{}")
    with pytest.raises(ValueError, match="evidence mismatch"):
        card.boundary_review(team, receipt=proof)
