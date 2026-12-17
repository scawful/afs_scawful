"""Offline discovery tests with real Git, AFS claims, Mac sandbox and replay."""

import argparse
import json
from pathlib import Path

import pytest

from afs_scawful import (
    local_patch as p,
    patch_explore as e,
    explore_scorecard as scores,
)

FILES = {
    "a.py": "def first():\n    return 0\n",
    "b.py": "def second():\n    return 0\n",
    "c.py": "def other():\n    return 'hidden decoy'\n",
}
FIX = "2|return 1\n4|return 2"


def test_discovery_only_shows_requested_bodies():
    items = e.catalog(FILES, list(FILES))
    opened = []
    assert "hidden decoy" not in e.request("case", items, opened, "", 8)
    assert "3 other" in e.inspect(items, opened, "search", "decoy")
    assert not opened
    e.inspect(items, opened, "read", "1 2")
    e.inspect(items, opened, "read", "3 ../../outside")
    assert opened == ["1", "2"]
    assert "hidden decoy" not in e.request("case", items, opened, "", 6)
    changed, diff = e.build(FILES, items, opened, FIX)
    assert changed == {
        "a.py": "def first():\n    return 1\n",
        "b.py": "def second():\n    return 2\n",
    }
    assert "c.py" not in diff


@pytest.mark.parametrize(
    "bad",
    [
        "6|return 0",
        "2|return 0",
        "2|return secret()",
        "2|import os",
        "2|return obj.__class__",
        "2|   :",
        "2|return 1\nnot a line",
        "-2|return 1",
    ],
)
def test_numbered_edit_screen(bad):
    with pytest.raises(p.RejectedEdit):
        e.build(FILES, e.catalog(FILES, FILES), ["1", "2"], bad)


def test_same_line_text_only_changes_visible_copy():
    files = {
        "a.py": FILES["a.py"] + FILES["b.py"] + FILES["a.py"].replace("first", "last")
    }
    items = e.catalog(files, files)
    with pytest.raises(p.RejectedEdit):
        e.build(files, items, ["1"], "2|return 3")
    changed, _ = e.build(files, items, ["1", "2"], "4|return 3")
    assert changed["a.py"].splitlines()[1::2] == [
        "    return 0",
        "    return 3",
        "    return 0",
    ]


@pytest.fixture
def discovery(monkeypatch, tmp_path):
    root = tmp_path / "project"
    ctx = root / ".context"
    (ctx / "items").mkdir(parents=True)
    for name, body in FILES.items():
        (root / name).write_text(body)
    for cmd in [
        ["init", "-q"],
        ["add", *FILES],
        [
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=f@example.invalid",
            "-c",
            "commit.gpgSign=false",
            "commit",
            "-qm",
            "baseline",
        ],
    ]:
        p.git(root, *cmd)
    head = p.git(root, "rev-parse", "HEAD").decode().strip()
    queue = p.AgentJobQueue(ctx)
    job = queue.create("Exploration", "Fix two values", scope=e.SCOPE)
    p.WorkClaimStore(ctx).claim_work(p.AGENT, "agent_job", job.id)
    job = queue.claim(job.id, p.AGENT)
    monkeypatch.setattr(p, "STATE", tmp_path / "state")
    monkeypatch.setattr(e.leases, "lease_path", lambda _: tmp_path / "gpu.lock")
    original_check = p.check
    monkeypatch.setattr(
        p,
        "check",
        lambda root, *args: original_check(Path(__file__).resolve().parents[1], *args),
    )
    reg = tmp_path / "reg.py"
    reg.write_text(
        "import a,b\ndef test_secret(): assert (a.first(),b.second()) == (1,2)\ndef test_control(): assert True\n"
    )
    spec = tmp_path / "case.json"
    spec.write_text(
        p.encode(
            dict(
                head=head,
                root=str(root),
                sources=list(FILES),
                tests=[],
                include=[],
                prompt=job.prompt,
                fails=["test_secret"],
                why="owner confidential",
            )
        )
    )
    run = p.STATE / job.id
    meta = e.survey(argparse.Namespace(spec=spec, regression=reg), root, job, run)
    args = argparse.Namespace(
        packet_sha256=meta["packet_sha256"],
        confirm_mm_gpu=True,
        allow_sandbox_checks=True,
    )
    replies = []

    def respond(body):
        assert not any(
            v in body
            for v in ["test_secret", "owner confidential", "hidden decoy", str(root)]
        )
        op, data = replies.pop(0)
        return dict(
            host="medical-mechanica",
            profile=p.PROFILE,
            model_key=p.MODEL,
            request_seconds=1.0,
            content=json.dumps(dict(old=op, new=data)),
        )

    monkeypatch.setattr(p, "infer", respond)
    return args, root, job, run, replies


@pytest.mark.parametrize("hold", [None, "Review concern"])
def test_discovery_lifecycle(discovery, hold):
    args, root, job, run, replies = discovery
    replies.extend(
        [("search", "first"), ("read", "1 2"), ("edit", "2|return 9"), ("edit", FIX)]
    )
    pending = e.explore(args, root, job, run)
    assert pending["status"] == "needs_review" and p.owner(root, job.id)
    args.reviewed_sha256 = "wrong"
    args.hold = hold
    with pytest.raises(ValueError, match="reviewed"):
        e.review(args, root, job, run)
    args.reviewed_sha256 = pending["patch"]
    e.review(args, root, job, run)
    cohort = [dict(id="A", job=job.id, project=str(root))]
    score = scores.scorecard(cohort)
    assert (score["first"], score["passed"], score["held"], score["requests"]) == (
        0,
        1,
        int(bool(hold)),
        4,
    )
    assert all((root / name).read_text() == v for name, v in FILES.items())
    with pytest.raises(ValueError, match="repeated"):
        scores.scorecard(cohort + cohort)
    (run / "turn-1" / "response.json").write_text("{}")
    with pytest.raises((ValueError, KeyError)):
        scores.scorecard(cohort)


def test_discovery_exhausted(discovery):
    args, root, job, run, replies = discovery
    replies.extend([("read", "1 2")] + [("edit", "6|return 3")] * 3)
    result = e.explore(args, root, job, run)
    assert result["status"] == "exhausted"
    score = scores.scorecard([dict(id="A", job=job.id, project=str(root))])
    assert score["exhausted"] == 1 and score["tested"] == 0
    assert not (run.parent.parent / "gpu.lock").exists()


def test_discovery_drift_stops_before_inference(discovery):
    args, root, job, run, _ = discovery
    (root / "c.py").write_text("def changed(): pass\n")
    with pytest.raises(ValueError, match="modified"):
        e.explore(args, root, job, run)
    assert not (run / "dispatch.json").exists()


def test_uncertain_dispatch_is_not_replayed_or_scored(discovery, monkeypatch):
    args, root, job, run, _ = discovery

    def offline(body):
        raise OSError("gateway unavailable")

    monkeypatch.setattr(p, "infer", offline)
    with pytest.raises(OSError):
        e.explore(args, root, job, run)
    assert p.read(run / "outcome.json")["status"] == "interrupted"
    assert p.AgentJobQueue(root / ".context").get(job.id).status == "failed"
    assert not (run / "session.json").exists()
    assert not (run.parent.parent / "gpu.lock").exists()
    with pytest.raises(ValueError):
        e.explore(args, root, job, run)


def test_symbol_selection_and_explicit_anchors():
    items = e.catalog(FILES, FILES)
    assert e.paired_action("second", "first", items, []) == ("read", "2 1")
    assert e.paired_action("absent", "first", items, [])[0] == "invalid"
    assert e.paired_action("other.py", "first", items, [])[0] == "invalid"
    assert e.paired_action(
        "wrong values", "2|    return 1\n4|    return 2", items, ["1", "2"]
    ) == ("edit", FIX)
    assert e.action('{"old":"first","new":"second"}') == ("invalid", "")
    assert e.action('{"old":"first","new":"second"}', items, [], 2) == ("read", "1 2")


def test_symbol_exchange_has_no_unselected_bodies(discovery):
    args, root, job, run, replies = discovery
    replies.extend(
        [("first", "second"), ("wrong values", "2|    return 1\n4|    return 2")]
    )
    pending = e.explore(args, root, job, run)
    args.reviewed_sha256 = pending["patch"]
    args.hold = None
    e.review(args, root, job, run)
    row = scores.scorecard([dict(id="A", job=job.id, project=str(root))])["rows"][0]
    assert row["protocol"] == 3
    assert row["edited_functions"] == ["a.py:first", "b.py:second"]


@pytest.mark.parametrize(
    "name",
    [
        "src/pkg/a.py:first",
        "pkg.a.first",
        "a.first",
        "src/pkg/a.py first",
        "src/pkg/a.py::first",
    ],
)
def test_qualified_symbol_resolution_is_catalog_only(name):
    items = e.catalog(
        {"src/pkg/a.py": FILES["a.py"], "b.py": FILES["b.py"]}, ["src/pkg/a.py", "b.py"]
    )
    assert e.paired_action(name, "second", items, [], 3) == ("read", "2 1")
    assert (
        e.paired_action("../other/a.py:first", "second", items, [], 3)[0] == "invalid"
    )
    assert (
        e.paired_action("src/pkg/a.py:second", "second", items, [], 3)[0] == "invalid"
    )


def test_noop_context_is_removed_but_insertions_survive():
    items = e.catalog(FILES, FILES)
    _, arg = e.paired_action(
        "patch",
        "2|    return 0\n4|    if ok:\n4|        return 2\n4|    return 0",
        items,
        ["1", "2"],
        3,
    )
    assert arg == "4|if ok:\n4|    return 2\n4|return 0"
    good, note = e.assess(
        FILES, items, ["1", "2"], "2|if True: return 1", set(), {}, None, 3
    )
    assert not good and "condition" in note


def test_compact_recovery_keeps_task_and_scope():
    items = e.catalog(FILES, FILES)
    assert e.request("case", items, [], "", 8, 4) == e.request(
        "case", items, [], "", 8, 3
    )
    body = e.request("case", items, ["1", "2"], "", 7, 4)
    assert "900" in body and "hidden decoy" not in body
    reply = json.dumps(dict(old="bug", new="X" * 901))
    assert e.action(reply, items, ["1", "2"], 4) == ("edit", "")
    ok, reason = e.assess(FILES, items, ["1", "2"], "", set(), {}, None, 4)
    assert not ok and "900" in reason
