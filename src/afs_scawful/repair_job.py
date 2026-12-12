"""Reserve specialized repairs without publishing work to general agents."""

from __future__ import annotations

import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path

from afs.agent_jobs import AgentJob, AgentJobPublishError
from afs.agents.guardrails import file_lock

from . import local_patch as p
from .syntax_repair import AGENT, SCOPE


def reserve(
    root: Path, spec_path: Path, created_by: str, *, team=False, native=False
) -> dict[str, str]:
    """Lease a fresh ID first. The only visible Markdown state is running."""
    agent, scope = AGENT, SCOPE
    if team:
        from .team_repair import TEAM_AGENT, TEAM_SCOPE

        agent, scope = TEAM_AGENT, TEAM_SCOPE
        if native:
            from .team_cpp import SCOPE as native_scope

            scope = native_scope
    root = Path(root).resolve(strict=True)
    spec_path = Path(spec_path)
    spec = p.read(spec_path)
    p.require(
        spec["root"] == str(root)
        and Path(p.git(root, "rev-parse", "--show-toplevel").decode().strip()) == root
        and spec["head"] == p.git(root, "rev-parse", "HEAD").decode().strip(),
        "wrong repair checkout or stale revision",
    )
    prompt = spec["prompt"]
    p.require(
        isinstance(prompt, str)
        and 5 <= len(prompt) <= 1200
        and prompt.strip() == prompt
        and isinstance(created_by, str)
        and created_by
        and spec_path.stem.isprintable()
        and root.name.isprintable()
        and created_by.isprintable()
        and created_by.strip() == created_by,
        "invalid repair prompt or creator",
    )
    ctx = p.project_context(root)
    queue = p.AgentJobQueue(ctx)
    store = p.WorkClaimStore(ctx)
    now = datetime.now(timezone.utc)
    job = AgentJob(
        id=f"{now:%Y%m%dT%H%M%S}-{uuid.uuid4().hex}",
        title=f"Local team {spec_path.stem} {root.name}"
        if team
        else f"Matched local repair {spec_path.stem} {root.name}",
        prompt=prompt,
        status="running",
        assigned_to=agent,
        created_by=created_by,
        scope=scope,
        expected_output="Isolated local model proposals and audit. No checkout writes.",
        created_at=now.isoformat(),
        updated_at=now.isoformat(),
        durable_publish=True,
    )

    # Core create() always advertises a queue item. Its generic worker can
    # claim that Markdown directly, regardless of any SQLite lease. Reuse
    # the core writer and its lock, without a transient queued state.
    queue._ensure_durable()
    p.require(
        queue.get(job.id) is None and store.get("agent_job", job.id) is None,
        "repair ID collision",
    )
    claim = None
    try:
        claim = store.claim_work(agent, "agent_job", job.id, lease_seconds=7200)
        try:
            with file_lock(queue._lock_path()):
                p.require(
                    queue._get_unlocked(job.id) is None, "repair job ID collision"
                )
                queue._write(job, durable_publish=True)
        except AgentJobPublishError as exc:
            if not exc.installed:
                raise
            # The rename happened. Reconfirm durability before returning
            # a receipt, and never release the lease under a visible job.
            p.require(queue.confirm_durable(job.id) == job, "unconfirmed repair job")
        p.require(p.owner(root, job.id, agent=agent) == job, "repair owner drift")
    except (OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
        if (
            claim is not None
            and queue.get(job.id) is None
            and store.get("agent_job", job.id) == claim
        ):
            store.release("agent_job", job.id, agent=agent)
        raise ValueError(f"Check repair reservation {job.id}: {exc}") from exc
    return dict(
        id=job.id,
        agent=job.assigned_to,
        scope=job.scope,
        status=job.status,
        lease_until=claim.lease_until,
    )
