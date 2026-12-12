"""Exercise real AFS job and claim transitions. Never contact MM."""

import subprocess

import pytest
from test_local_patch import make_queued, proposal


from afs_scawful import local_patch as p, patch_retry as loop, patch_scorecard as scores


@pytest.fixture
def series(monkeypatch, tmp_path):
    repo, queue, run, invoke, digest, calls = make_queued(tmp_path, monkeypatch)
    lease = tmp_path / "mm-gpu.lock"
    monkeypatch.setattr(loop.leases, "lease_path", lambda name: lease)

    def execute(replies, limit=3):
        def infer(body):
            calls.append(body)
            if not replies:
                raise AssertionError("unexpected GPU request")
            item = replies.pop(0)
            if isinstance(item, Exception):
                raise item
            return dict(
                profile=p.PROFILE,
                model_key=p.MODEL,
                host="medical-mechanica",
                content=item,
            )

        monkeypatch.setattr(p, "infer", infer)
        code = invoke(
            "loop",
            "--packet-sha256",
            digest,
            "--confirm-mm-gpu",
            "--allow-sandbox-checks",
            "--max-attempts",
            str(limit),
        )
        assert not lease.exists()
        return code

    return repo, queue, run, invoke, calls, execute


def test_auto_repair_requires_separate_final_review(series):
    root, queue, run, invoke, calls, execute = series
    assert execute([proposal(new="value = 2"), proposal()]) == 0
    report = p.read(run / "loop.json")
    assert len(calls) == len(report["jobs"]) == 2
    assert "original failures remain" in calls[1]
    assert "test_value" not in calls[1] and "test_patch_regression" not in calls[1]
    assert "fixture" not in calls[1]
    assert queue.get(run.name).status == "failed"
    assert queue.get(report["job"]).status == "running"
    assert (root / "value.py").read_text() == "value = 0\n"
    ctx = p.WorkClaimStore(root / ".context")
    assert ctx.get("agent_job", run.name).status == "open"
    last = run.parent / report["job"]
    assert (last / report["verification"] / "screened.json").exists()
    assert not list(last.glob("check-*/verified.json"))
    group = [dict(project=str(root), jobs=report["jobs"], id="X")]
    assert scores.scorecard(group)["verified"] == 0
    import argparse

    parser = argparse.ArgumentParser()
    p.register_parsers(parser.add_subparsers())
    args = parser.parse_args(
        [
            "local-patch",
            "--job",
            last.name,
            "--project",
            str(root),
            "verify",
            "--close",
            "--packet-sha256",
            report["packet_sha256"],
            "--reviewed-sha256",
            report["patch_sha256"],
        ]
    )
    assert args.func(args) == 0
    assert scores.scorecard(group)["verified"] == 1
    assert ctx.get("agent_job", last.name).status == "open"


def test_invalid_or_repeated_patch_stops_at_budget(series):
    root, queue, run, _, calls, execute = series
    assert (
        execute(
            [
                '{"old":"x","new":1}',
                proposal(new="value = 2"),
                proposal(new="value = 2"),
            ]
        )
        == 2
    )
    assert len(calls) == 3
    report = p.read(run / "loop.json")
    assert report["status"] == "exhausted" and "Repeated" in report["reason"]
    for jid in report["jobs"]:
        assert queue.get(jid).status == "failed"
        assert (
            p.WorkClaimStore(root / ".context").get("agent_job", jid).status == "open"
        )


def test_no_blind_retry_after_transport_failure(series):
    root, queue, run, _, calls, execute = series
    assert execute([subprocess.TimeoutExpired("MM", 1)]) == 1
    assert len(calls) == 1 and (run / "dispatch.json").exists()
    assert execute([]) == 1 and len(calls) == 1
    assert queue.get(run.name).status == "running"


@pytest.mark.parametrize(
    "candidate",
    [
        "import os",
        "value = open('x')",
        "value = 2 ",
        "value = exec('fake')",
        "x = 5\nother = 2",
        "value = value.__class__",
        "value = 0  # just a comment",
    ],
)
def test_automatic_review_rejects_untrusted_edit(candidate):
    with pytest.raises(p.RejectedEdit):
        loop.screen(
            "value = 0\nother = 2\n",
            "value.py",
            dict(lines="1:1"),
            proposal(new=candidate),
        )


def test_source_drift_aborts_before_feedback(series, monkeypatch):
    root, queue, run, _, calls, execute = series
    real = p.check

    def check(*args):
        result = real(*args)
        if args[-1] == "candidate":
            (root / "value.py").write_text("value = 6\n")
        return result

    monkeypatch.setattr(p, "check", check)
    assert execute([proposal(new="value = 2")]) == 1
    assert len(calls) == 1 and queue.get(run.name).status == "running"
    assert not (run / "feedback.json").exists()
