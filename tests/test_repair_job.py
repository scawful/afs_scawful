"""Exercise real AFS storage in a private temporary repository."""

from __future__ import annotations

import json

import pytest
import afs.agent_jobs as agent_jobs
from afs.agent_job_worker import run_agent_job_worker

from afs_scawful import local_patch as p
from afs_scawful.repair_job import reserve
from afs_scawful.syntax_repair import AGENT, SCOPE


@pytest.fixture
def project(tmp_path):
    root = tmp_path.resolve() / "fixture"
    (root / ".context/items").mkdir(parents=True)
    p.git(root, "init", "-q")
    p.git(
        root,
        "-c",
        "user.name=Fixture",
        "-c",
        "user.email=fixture@example.invalid",
        "-c",
        "commit.gpgSign=false",
        "commit",
        "--allow-empty",
        "-qm",
        "initial",
    )
    spec = tmp_path / "case.json"
    spec.write_text(
        json.dumps(
            dict(
                root=str(root),
                head=p.git(root, "rev-parse", "HEAD").decode().strip(),
                prompt="Preserve the first entry on export.",
            )
        )
    )
    return root, spec


def test_reserved_job_never_enters_worker_queue(project, monkeypatch):
    root, spec = project
    ctx = root / ".context"
    store = p.WorkClaimStore(ctx)
    queue = p.AgentJobQueue(ctx)
    writes = []
    publish = agent_jobs._atomic_write_text

    def observe(path, content):
        writes.append(path.parent.name)
        claim = store.get("agent_job", path.stem)
        assert claim.status == "claimed" and claim.claimant == AGENT
        publish(path, content)

    monkeypatch.setattr(agent_jobs, "_atomic_write_text", observe)
    result = reserve(root, spec, "test-operator")
    assert writes == ["running"]
    assert result["agent"] == AGENT and result["scope"] == SCOPE
    job = p.owner(root, result["id"], agent=AGENT)
    assert job.created_by == "test-operator"
    assert job.prompt == json.loads(spec.read_text())["prompt"]
    assert result["lease_until"] == store.get("agent_job", job.id).lease_until
    assert queue.list(status="queue") == []
    assert (
        run_agent_job_worker(
            ctx, agent_name="local-worker", command="", workspace=root, dry_run=True
        )
        == []
    )
    with pytest.raises(ValueError, match="Cannot claim"):
        queue.claim(job.id, "local-worker")
    assert queue.get(job.id) == job


@pytest.mark.parametrize("installed", [False, True])
def test_publish_failure_preserves_only_visible_claims(project, monkeypatch, installed):
    root, spec = project
    ctx = root / ".context"
    store = p.WorkClaimStore(ctx)
    publish = agent_jobs._atomic_write_text

    def fail(path, content):
        if installed:
            publish(path, content)
        raise agent_jobs.AgentJobPublishError(
            "disk fault", path=path, installed=installed
        )

    monkeypatch.setattr(agent_jobs, "_atomic_write_text", fail)
    if installed:
        job = reserve(root, spec, "fixture")
        assert p.owner(root, job["id"], agent=AGENT).status == "running"
    else:
        with pytest.raises(ValueError, match="disk fault"):
            reserve(root, spec, "fixture")
        assert not store.list_claimed()
        assert p.AgentJobQueue(ctx).list() == []


def test_stale_spec_does_not_claim(project):
    root, spec = project
    spec.write_text(json.dumps(dict(json.loads(spec.read_text()), head="stale")))
    with pytest.raises(ValueError, match="stale revision"):
        reserve(root, spec, "fixture")
    assert not (root / ".context/items/agent_jobs").exists()
    assert not (root / ".context/.afs/work_claims.sqlite3").exists()


def test_reservation_conflict_does_not_release_competing_lease(project, monkeypatch):
    root, spec = project
    ctx = root / ".context"
    claim = p.WorkClaimStore.claim_work

    def compete(store, agent, kind, key, **kwargs):
        claim(store, "local-worker", kind, key, **kwargs)
        return claim(store, agent, kind, key, **kwargs)

    monkeypatch.setattr(p.WorkClaimStore, "claim_work", compete)
    with pytest.raises(ValueError, match="already claimed"):
        reserve(root, spec, "fixture")
    assert [c.claimant for c in p.WorkClaimStore(ctx).list_claimed()] == [
        "local-worker"
    ]
    assert p.AgentJobQueue(ctx).list() == []
