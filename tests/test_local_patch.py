"""Offline AFS job, review, drift and isolated verification checks."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import shutil

import pytest

from afs_scawful import local_patch as patch


def proposal(old="value = 0", new="value = 1"):
    return json.dumps({"old": old, "new": new})


@pytest.mark.parametrize(
    ("source", "window", "body"),
    [
        ("value = 0\nvalue = 0\n", "1:1", proposal()),
        ("other = 0\nvalue = 0\n", "1:1", proposal()),
        ("value = 0\f\ny = 2\nvalue = 0\n", "1:1", proposal()),
        ("value = 0\n", "1:1", proposal("value = 2")),
        ("value = 0\n", "1:1", proposal(new="value = 0")),
        ("value = 0\n", "1:1", proposal(new="x\n" * 7)),
        ("value = 0\n", "1:1", '{"old":"value = 0","old":"value = 0","new":"x"}'),
        ("value = 0\n", "1:1", '{"old":"value = 0","new":"x","command":"true"}'),
        ("value = 0\n", "1:1", "[]"),
        ("value = 0\n", "1:1", proposal(new="if )")),
    ],
)
def test_refuse_unverified_edits(source, window, body):
    with pytest.raises((ValueError, SyntaxError)):
        patch.edit(source, "model.py", window, body)


@pytest.fixture
def queued(tmp_path, monkeypatch):
    return make_queued(tmp_path, monkeypatch)


def make_queued(tmp_path, monkeypatch):
    repo = tmp_path / "project"
    ctx = repo / ".context"
    (ctx / "items").mkdir(parents=True)
    (repo / "tests").mkdir()
    (repo / "value.py").write_text("value = 0\n")
    (repo / "tests/test_native.py").write_text("def test_native(): assert True\n")
    for args in [
        ["init", "-q"],
        ["add", "value.py", "tests/test_native.py"],
        [
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=tests@example.invalid",
            "-c",
            "commit.gpgSign=false",
            "commit",
            "-qm",
            "fixture",
        ],
    ]:
        patch.git(repo, *args)
    regression = tmp_path / "trusted.py"
    regression.write_text(
        "def test_value():\n    import value\n    assert value.value == 1\n"
    )
    queue = patch.AgentJobQueue(ctx)
    job = queue.create("Repair value", "Set the correct value", scope="value.py")
    patch.WorkClaimStore(ctx).claim_work(patch.AGENT, "agent_job", job.id)
    queue.claim(job.id, patch.AGENT)
    monkeypatch.setattr(patch, "STATE", tmp_path / "proof")
    parser = argparse.ArgumentParser()
    patch.register_parsers(parser.add_subparsers())

    def invoke(*argv):
        ns = parser.parse_args(
            ["local-patch", "--job", job.id, "--project", str(repo), *argv]
        )
        return ns.func(ns)

    def fake_check(root, files, test, phase):
        assert files[patch.REGRESSION] == regression.read_text()
        ok = files["value.py"] == "value = 1\n"
        failed = "tests.test_patch_regression::test_value"
        return dict(
            returncode=0 if ok else 1,
            names=["tests.test_native::test_native", failed],
            request_hash=phase,
            duration_seconds=0.2,
            failed=[] if ok else [failed],
            status="passed" if ok else "failed",
            output="fixture",
        )

    monkeypatch.setattr(patch, "check", fake_check)
    calls = []

    def fake_infer(body):
        calls.append(body)
        assert "test_value" not in body and job.id in body
        return dict(
            profile=patch.PROFILE,
            model_key=patch.MODEL,
            host="medical-mechanica",
            request_seconds=1.25,
            content=proposal(),
        )

    monkeypatch.setattr(patch, "infer", fake_infer)
    assert (
        invoke(
            "prepare",
            "--lines",
            "1:1",
            "--test",
            "tests/test_native.py",
            "--regression",
            str(regression),
            "--fails",
            "test_value",
        )
        == 0
    )
    run = patch.STATE / job.id
    digest = patch.sha((run / "manifest.json").read_text())
    return repo, queue, run, invoke, digest, calls


def test_end_to_end_review_and_close(queued):
    repo, queue, run, invoke, digest, calls = queued
    dispatch = ("propose", "--confirm-mm-gpu", "--packet-sha256", digest)
    assert invoke(*dispatch) == 0
    assert invoke(*dispatch) == 1
    assert len(calls) == 1
    diff = (run / "proposal.diff").read_text()
    assert "-value = 0\n+value = 1\n" in diff
    check = ("verify", "--packet-sha256", digest, "--reviewed-sha256")
    assert invoke(*check, "0" * 64, "--close") == 1
    assert (
        invoke(
            "verify", "--packet-sha256", "0" * 64, "--reviewed-sha256", patch.sha(diff)
        )
        == 1
    )
    assert queue.get(run.name).status == "running"
    assert invoke(*check, patch.sha(diff)) == 0
    assert queue.get(run.name).status == "running"
    assert invoke(*check, patch.sha(diff), "--close") == 0
    job = queue.get(run.name)
    assert job.status == "done" and json.loads(job.result)["applied"] is False
    assert (
        patch.WorkClaimStore(repo / ".context").get("agent_job", job.id).status
        == "open"
    )
    assert (repo / "value.py").read_text() == "value = 0\n"
    assert len(calls) == 1 and len(list(run.glob("check-*/verified.json"))) == 2


def test_scorecard_rechecks_closed_job_offline(queued):
    from afs_scawful.patch_scorecard import scorecard

    repo, _, run, invoke, digest, calls = queued
    assert invoke("propose", "--confirm-mm-gpu", "--packet-sha256", digest) == 0
    cohort = [dict(id="A", project=str(repo), jobs=[run.name])]
    open_report = scorecard(cohort)
    assert open_report["pending"] == 1 and not open_report["verified"]
    diff = run / "proposal.diff"
    assert (
        invoke(
            "verify",
            "--packet-sha256",
            digest,
            "--reviewed-sha256",
            patch.sha(diff.read_text()),
            "--close",
        )
        == 0
    )
    report = scorecard(cohort)
    assert report["verified_first"] == report["verified"] == 1
    assert report["median_request_seconds"] == 1.25
    assert report["passing_test_executions"] == 2
    assert report["rows"][0]["attempts"][0]["pytest_seconds"] == 0.4
    assert len(calls) == 1
    diff.write_text("different diff")
    with pytest.raises(ValueError, match="receipt mismatch"):
        scorecard(cohort)


@pytest.mark.parametrize(
    "change", ["source", "test", "prompt", "lease", "head", "link"]
)
def test_drift_before_dispatch(queued, change):
    repo, _, run, invoke, digest, calls = queued
    if change == "lease":
        patch.WorkClaimStore(repo / ".context").release(
            "agent_job", run.name, agent=patch.AGENT
        )
    elif change == "head":
        patch.git(
            repo,
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=tests@example.invalid",
            "-c",
            "commit.gpgSign=false",
            "commit",
            "--allow-empty",
            "-qm",
            "moved",
        )
    elif change == "link":
        (repo / "value.py").rename(repo / "previous.py")
        (repo / "value.py").symlink_to(repo / "previous.py")
    else:
        {
            "prompt": run / "prompt.txt",
            "test": repo / "tests/test_native.py",
            "source": repo / "value.py",
        }[change].write_text("changed\n")
    assert invoke("propose", "--confirm-mm-gpu", "--packet-sha256", digest) == 1
    assert calls == [] and not (run / "dispatch.json").exists()


def test_changes_after_dispatch_and_inference(queued, monkeypatch):
    repo, queue, run, invoke, digest, calls = queued
    real = patch.infer

    def altered(body):
        result = real(body)
        (repo / "value.py").write_text("value = 3\n")
        return result

    monkeypatch.setattr(patch, "infer", altered)
    assert invoke("propose", "--confirm-mm-gpu", "--packet-sha256", digest) == 1
    assert (run / "response.json").exists() and not (run / "proposal.diff").exists()
    assert queue.get(run.name).status == "running"


@pytest.mark.parametrize("fault", ["heat", "power", "busy", "drift", "model", "valid"])
def test_transport(monkeypatch, fault):
    sent = []

    def remote(command, payload=None):
        if command.startswith("nvidia-smi"):
            return {"power": b"40,450,20000", "heat": b"80,400,20000"}.get(
                fault, b"40,400,20000"
            )
        assert "--noproxy" in command and "127.0.0.1" in command
        if command.endswith("/health"):
            return json.dumps(
                {
                    "gemma12": dict(name="Gemma 4 12B", available=True, loaded=False),
                    "devstral": dict(loaded=fault == "busy"),
                }
            )
        if command.endswith("/patch"):
            sent.append(json.loads(payload))
            return json.dumps(
                dict(
                    model="other" if fault == "model" else "gemma12", content=proposal()
                )
            )
        assert command.endswith("18767/api/v1/models")
        return json.dumps(
            {
                "models": [
                    dict(
                        key="other" if fault == "drift" else patch.MODEL,
                        loaded_instances=[dict(id="afs-gemma12")],
                    )
                ]
            }
        )

    monkeypatch.setattr(patch, "remote", remote)
    if fault == "valid":
        assert patch.infer("hello")["model_key"] == patch.MODEL
    else:
        with pytest.raises(ValueError):
            patch.infer("hello")
    assert len(sent) == (0 if fault in ("heat", "busy", "power") else 1)


@pytest.mark.skipif(not shutil.which("sandbox-exec"), reason="Mac-only verifier")
def test_real_broker_confines_pytest():
    root = Path(__file__).resolve().parents[1]
    test = "tests/test_native.py"
    files = {
        test: """from pathlib import Path
import pytest
def test_read_only():
    with pytest.raises(PermissionError):
        Path("model.py").write_text("overwrite")
""",
        patch.REGRESSION: "def test_result():\n    import model\n    assert model.value == 1\n",
        "model.py": "value = 0\n",
    }
    baseline = patch.check(root, files, test, "control")
    patch.check_baseline(baseline, ["test_result"])
    fixed = patch.check(root, {**files, "model.py": "value = 1\n"}, test, "candidate")
    assert fixed["names"] == baseline["names"] and fixed["status"] == "passed"


@pytest.mark.parametrize("problem", ["failed", "drop-test", "changed", "patch"])
def test_unverified_candidate_never_closes_the_job(queued, monkeypatch, problem):
    repo, queue, run, invoke, digest, calls = queued
    assert invoke("propose", "--confirm-mm-gpu", "--packet-sha256", digest) == 0
    diff = run / "proposal.diff"
    reviewed = patch.sha(diff.read_text())
    if problem == "patch":
        diff.write_text("other edit")
    original = patch.check

    def sabotaged(root, files, test, phase):
        result = original(root, files, test, phase)
        if phase == "candidate":
            if problem == "drop-test":
                result["names"].pop()
            if problem == "failed":
                result.update(returncode=1, status="failed")
            if problem == "changed":
                (repo / "value.py").write_text("value = 5\n")
        return result

    monkeypatch.setattr(patch, "check", sabotaged)
    assert (
        invoke(
            "verify",
            "--packet-sha256",
            digest,
            "--reviewed-sha256",
            reviewed,
            "--close",
        )
        == 1
    )
    assert not list(run.glob("check-*/verified.json"))
    assert queue.get(run.name).status == "running"
    assert len(calls) == 1


def test_personal_project_contexts_are_pinned(tmp_path, monkeypatch):
    bot = tmp_path / "lab/bot"
    bot.mkdir(parents=True)
    oracle = tmp_path / "oracle"
    oracle.mkdir()
    lab_ctx = bot.parent / ".context"
    lab_ctx.mkdir()
    trusted = tmp_path / ".context/projects/oracle-of-secrets"
    trusted.mkdir(parents=True)
    monkeypatch.setattr(patch, "BOT", bot)
    monkeypatch.setattr(patch, "ORACLE", oracle)
    monkeypatch.setenv("HOME", str(tmp_path))
    assert patch.project_context(bot) == lab_ctx
    (oracle / ".context").symlink_to(trusted)
    assert patch.project_context(oracle) == trusted
    (bot / ".context").symlink_to(trusted)
    with pytest.raises(ValueError):
        patch.project_context(bot)
    other = tmp_path / "elsewhere"
    other.mkdir()
    (other / ".context").symlink_to(lab_ctx)
    monkeypatch.setattr(patch, "ORACLE", other)
    with pytest.raises(ValueError):
        patch.project_context(other)


@pytest.mark.skipif(not shutil.which("sandbox-exec"), reason="Mac-only verifier")
@pytest.mark.parametrize(
    "test", ["Scripts/Generate/tests/test_name.py", "Tests/test_name.py"]
)
def test_nested_class_collection(test):
    root = Path(__file__).resolve().parents[1]
    files = {
        test: "import unittest\nclass Checks(unittest.TestCase):\n    def test_ok(self): assert True\n",
        patch.REGRESSION: "def test_regression(): assert False\n",
    }
    assert patch.is_test(test)
    result = patch.check(root, files, test, "class-methods")
    patch.check_baseline(result, ["test_regression"])
