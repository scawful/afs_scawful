"""Exercise the real sandbox and the offline verifier with deterministic model turns."""

import ast
import json
from pathlib import Path

import pytest

from afs_scawful import local_patch as p, syntax_repair as s, repair_review as r

FILES = {
    "a.py": "def first():\n    return 0\n",
    "b.py": "def second():\n    return 0\n",
    "c.py": "def other():\n    return 'unopened'\n",
}
CHECKS = """from a import first
from b import second
def test_first():
    assert first() == 1
def test_second():
    assert second() == 2
def test_control():
    assert second() >= 0
"""
ROOT = Path(__file__).resolve().parents[1]


def response(profile, data, body):
    gpu = dict(cap_w=400, temp_c=40, free_mib=20000)
    return dict(
        profile=profile,
        model=s.MODELS[profile],
        host="medical-mechanica",
        finish="stop",
        activated=False,
        request=p.sha(p.encode(s.request(profile, body))),
        before=gpu,
        after=gpu,
        content=json.dumps(data),
        seconds=1.0,
    )


def test_incremental_repair(monkeypatch, tmp_path):
    files = {**FILES, p.REGRESSION: CHECKS}
    spec = dict(sources=list(FILES), prompt="Fix both counters.", tests=[])
    base = p.check(ROOT, files, p.REGRESSION, "baseline")
    p.check_baseline(base, ["test_first", "test_second"])
    replies = iter(
        [
            {"read": [1, 2]},
            {"id": "E1", "expression": "1"},
            {"id": "E2", "expression": "-1"},
            {"id": "E2", "expression": "2"},
        ]
    )

    def fake(profile, body, job, check):
        assert "test_first" not in body and "unopened" not in body
        return response(profile, next(replies), body)

    monkeypatch.setattr(s, "send", fake)
    args = (ROOT, spec, files, base, tmp_path, "gemma12", None)
    summary, changed, diff = actual = s.trial(*args, check=lambda: None)
    assert [step["action"] for step in summary["steps"]] == [
        "read",
        "retained",
        "rolled_back",
        "retained",
    ]
    assert summary["failed"] == [] and len(changed) == 2 and "return -1" not in diff
    assert s.trial(*args) == actual
    (tmp_path / "turn-3/prompt.txt").write_text("tampered")
    with pytest.raises(ValueError, match="transcript"):
        s.trial(*args)


def test_sites_and_stale():
    src = """@decorate(key=secret())
def f(value=make(option=9)):
    def nested():
        return 3
    label = 'é'
    return {'é': value + 1}
"""
    fn = ast.parse(src).body[0]
    slots = list(s.sites(fn))
    assert [role for role, _ in slots] == ["value", "return", "field é"]
    site = s.Site("a.py", "f", slots[-1][1], "field")
    assert "'é': 4" in s.replace(src, site, "4")
    with pytest.raises(ValueError, match="stale"):
        s.replace(src.replace("+ 1", "+ 2"), site, "4")


@pytest.mark.parametrize(
    "expr",
    [
        "x.__class__",
        "foo()",
        "open('file')",
        "(x:=4)",
        "__import__('sys')",
        "x.append(1)",
    ],
)
def test_reject(expr):
    with pytest.raises(ValueError):
        s.guard(ast.parse("x", mode="eval").body, ast.parse(expr, mode="eval").body)


def test_single_function():
    _, refs, _ = s.context("fix", FILES, FILES, ["1", "2"], "")
    with pytest.raises(ValueError, match="one function"):
        s.edits(FILES, refs, {"edits": {"E1": "1", "E2": "2"}})


def test_independent_control_data():
    name = "__import__('os').system('false')"
    inputs = dict(
        audit="def test_owner(): assert True",
        probe="def observe(value): return str(value)",
    )
    got = r.controls(ROOT, FILES, inputs, [name])
    r.validate_controls(got, 1)
    assert got["values"] == ["ok:" + p.sha(json.dumps(name))]
    raw = {"finish": "stop", "content": json.dumps({"inputs": [name, name, 1, 2, 3]})}
    assert r.extend([1], raw) == [1, name, 2, 3]
    assert r.extend([1], dict(raw, finish="length")) == [1]
    valid = dict(names=["owner"], failed=[], values=["ok:x"] * 6)
    diff = dict(valid, values=["ok:x"] * 5 + ["error"])
    assert r.decide({"remaining": 0}, valid, diff, {})["status"] == "regression"
    assert r.decide({"remaining": 0}, diff, diff, {})["status"] == "hold"


def test_edit_ambiguity_and_receiver():
    src = "def run(x):\n    return parser(load(x))\n"
    old = ast.parse(src).body[0].body[0].value
    s.guard(old, ast.parse("parser(load(x.strip()))", mode="eval").body)
    with pytest.raises(ValueError):
        s.guard(old, ast.parse("parser(fetch(x))", mode="eval").body)
    files = {"a.py": src, "b.py": src}
    _, refs, funcs = s.context("fix", files, files, ["1", "2"], "")
    with pytest.raises(ValueError, match="ambiguous"):
        s.selection(["run", "2"], funcs)
    with pytest.raises(ValueError, match="overlapping"):
        s.edits(files, refs, {"edits": {"E1": "1", "E2": "2"}})


@pytest.fixture
def pair(tmp_path, monkeypatch):
    import argparse

    root = tmp_path / "p"
    ctx = root / ".context"
    (ctx / "items").mkdir(parents=True)
    for name, body in FILES.items():
        (root / name).write_text(body)
    p.git(root, "init", "-q")
    p.git(root, "add", *FILES)
    p.git(
        root,
        "-c",
        "user.name=Fixture",
        "-c",
        "user.email=fixture@example.invalid",
        "-c",
        "commit.gpgSign=false",
        "commit",
        "-qm",
        "fixture",
    )
    head = p.git(root, "rev-parse", "HEAD").decode().strip()
    queue = p.AgentJobQueue(ctx)
    job = queue.create("Pair", "Fix both counters.", scope=s.SCOPE)
    p.WorkClaimStore(ctx).claim_work(s.AGENT, "agent_job", job.id)
    job = queue.claim(job.id, s.AGENT)
    monkeypatch.setattr(p, "STATE", tmp_path / "state")
    original = p.check
    monkeypatch.setattr(p, "check", lambda _, *a, **kw: original(ROOT, *a, **kw))
    args = argparse.Namespace(
        phase="syntax-prepare",
        job=job.id,
        spec=tmp_path / "spec.json",
        regression=tmp_path / "reg.py",
        audit=tmp_path / "audit.py",
        probe=tmp_path / "probe.py",
        confirm_mm_gpu=True,
        allow_sandbox_checks=True,
    )
    args.spec.write_text(
        p.encode(
            dict(
                head=head,
                root=str(root),
                prompt=job.prompt,
                sources=list(FILES),
                tests=[],
                include=[],
                fails=["test_first", "test_second"],
                probe_domain="one integer",
                probe_seed=0,
            )
        )
    )
    args.regression.write_text(CHECKS)
    args.audit.write_text(
        "from c import other\ndef test_reserved(): assert other() == 'unopened'\n"
    )
    args.probe.write_text("def observe(value): return value\n")
    args.packet_sha256 = s.execute(args, root)["packet"]
    args.phase = "syntax-run"
    args.profile = "gemma12"
    return root, queue, args


def test_pair_receipts(pair, monkeypatch):
    from afs_scawful import repair_scorecard as card

    root, queue, args = pair
    replies = iter(
        [
            {"read": [1, 2]},
            {"id": "E1", "expression": "1"},
            {"id": "E2", "expression": "2"},
        ]
        * 2
        + [{"inputs": [0, 1, 1, 2]}, {"inputs": [3, 4, 5]}]
    )

    def fake(profile, body, job, check):
        assert all(
            word not in body for word in ["test_first", "test_reserved", "unopened"]
        )
        if profile == s.REVIEWER:
            assert "one integer" in body and "gemma12" not in body
        else:
            assert "one integer" not in body
        return response(profile, next(replies), body)

    monkeypatch.setattr(s, "send", fake)
    assert s.execute(args, root)["remaining"] == 0
    with pytest.raises(FileExistsError):
        s.execute(args, root)
    args.phase = "syntax-audit"
    with pytest.raises(ValueError, match="both solvers"):
        s.execute(args, root)
    args.phase = "syntax-run"
    args.profile = "devstral"
    assert s.execute(args, root)["remaining"] == 0
    args.phase = "syntax-audit"
    result = s.execute(args, root)
    assert result["results"]["gemma12"]["status"] == "eligible"
    args.phase = "syntax-close"
    args.hold_gemma12 = "manual hold"
    args.hold_devstral = ""
    args.reviewed_sha256 = "0" * 64
    with pytest.raises(ValueError, match="wrong review"):
        s.execute(args, root)
    args.reviewed_sha256 = result["digest"]
    assert s.execute(args, root)["results"] == {
        "gemma12": "held",
        "devstral": "verified",
    }
    assert queue.get(args.job).status == "done"
    assert (root / "a.py").read_text() == FILES["a.py"]
    cohort = [dict(id="fixture", project=str(root), pair=args.job)]
    monkeypatch.setattr(
        p, "check", lambda *a, **kw: pytest.fail("offline verifier executed tests")
    )
    with pytest.raises(ValueError, match="duplicate"):
        card.scorecard(cohort * 2)
    totals = card.scorecard(cohort)
    assert totals["generated"] == 5 and totals["review_requests"] == 2
    assert totals["totals"]["devstral"]["verified"] == 1
    receipt = p.STATE / args.job / "review/response-1.json"
    receipt.write_text(p.encode({**p.read(receipt), "content": "{}"}))
    with pytest.raises(ValueError):
        card.scorecard(cohort)


def test_transport_ends_job(pair, monkeypatch):
    root, queue, args = pair

    def broken(*a):
        raise TimeoutError

    monkeypatch.setattr(s, "send", broken)
    with pytest.raises(TimeoutError):
        s.execute(args, root)
    assert queue.get(args.job).status == "failed"
    with pytest.raises(ValueError):
        s.execute(args, root)


def test_focus_retains_and_moves_on(monkeypatch, tmp_path):
    files = {**FILES, p.REGRESSION: CHECKS}
    spec = dict(sources=list(FILES), prompt="Fix both counters.", tests=[], focus=True)
    base = p.check(ROOT, files, p.REGRESSION, "baseline")
    replies = iter(
        [
            {"read": [1, 2]},
            {"id": "E1", "expression": "1"},
            {"read": [1, 2]},
            {"id": "E1", "expression": "2"},
        ]
    )

    def respond(profile, body, job, check):
        data = next(replies)
        if data.get("expression") == "2":
            assert "def second()" in body and "def first()" not in body
        return response(profile, data, body)

    monkeypatch.setattr(s, "send", respond)
    args = (ROOT, spec, files, base, tmp_path, "devstral", None)
    summary, changed, diff = actual = s.trial(*args, check=lambda: None)
    assert [step["action"] for step in summary["steps"]] == [
        "read",
        "retained",
        "invalid",
        "retained",
    ]
    assert summary["failed"] == [] and set(changed) == {"a.py", "b.py"}
    assert s.trial(*args) == actual
