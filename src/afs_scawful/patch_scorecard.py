"""Build an offline coding scorecard from an explicit set of AFS jobs."""

from __future__ import annotations

import json
import math
import re
from pathlib import Path
from statistics import median

from . import local_patch as p


def inspect_attempt(root, job_id):
    p.require(
        isinstance(job_id, str)
        and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", job_id),
        "invalid job id",
    )
    run = p.STATE / job_id
    p.require(run.resolve() == run, "linked state directory")
    job = p.AgentJobQueue(p.project_context(root)).get(job_id)
    p.require(
        job and job.assigned_to == p.AGENT and not job.allow_destructive,
        "unknown or unrelated job",
    )
    plan = p.read(run / "manifest.json")
    if "context" in plan:
        p.require(plan["context"] == str(p.project_context(root)), "context mismatch")
    p.require(
        (plan["checkout"], plan["job_id"], plan["source"], plan["agent"])
        == (str(root), job_id, job.scope, p.AGENT),
        "wrong checkout or job",
    )
    packet = p.sha(p.encode(plan))
    p.require(
        p.read(run / "dispatch.json") == dict(agent=p.AGENT, packet_sha256=packet),
        "dispatch mismatch",
    )
    p.require(
        not (run / "prompt.txt").is_symlink()
        and not (run / "regression.py").is_symlink()
        and p.sha((run / "prompt.txt").read_bytes().decode()) == plan["prompt_sha256"]
        and p.sha((run / "regression.py").read_bytes().decode())
        == plan["files"][p.REGRESSION],
        "changed inputs",
    )
    baseline = p.read(run / "baseline.json")
    p.check_baseline(baseline, plan["plan"]["fails"])
    row = dict(
        job=job_id,
        created_at=job.created_at,
        title=job.title,
        source=job.scope,
        head=plan["head"],
        artifacts=str(run),
        status=job.status,
        baseline_tests=len(baseline["names"]),
        baseline_failed=len(baseline["failed"]),
        held_out_sha256=plan["files"][p.REGRESSION],
        inputs_sha256=p.sha(
            p.encode(
                [
                    plan["files"],
                    plan["plan"]["test"],
                    baseline["names"],
                    baseline["failed"],
                ]
            )
        ),
    )
    if (run / "response.json").exists():
        raw = p.read(run / "response.json")
        p.require(
            (raw["host"], raw["profile"], raw["model_key"])
            == ("medical-mechanica", p.PROFILE, p.MODEL),
            "model mismatch",
        )
        row["model"] = raw["model_key"]
        if "request_seconds" in raw:
            t = raw["request_seconds"]
            p.require(
                type(t) in (int, float) and math.isfinite(t) and t >= 0,
                "invalid request time",
            )
            row["request_seconds"] = t
    if (run / "proposal.diff").exists():
        patch = run / "proposal.diff"
        p.require(not patch.is_symlink(), "linked diff")
        row.update(patch_sha256=p.sha(patch.read_bytes().decode()), diff=str(patch))
    if job.status == "failed":
        row["reason"] = job.result
        row["stage"] = (
            "candidate" if "diff" in row else "format" if "model" in row else "dispatch"
        )
    if job.status != "done":
        p.require(job.status in ("running", "failed"), "unexpected job state")
        return row
    result = json.loads(job.result, object_pairs_hook=p.unique)
    name = result["verification"]
    p.require(
        re.fullmatch(r"check-[a-zA-Z0-9_-]+", name) and not (run / name).is_symlink(),
        "bad receipt path",
    )
    receipt = p.read(run / name / "verified.json")
    p.require(
        receipt == result
        and result["status"] == "verified_proposal"
        and result["applied"] is False,
        "unverified job",
    )
    p.require(
        row.get("model") == p.MODEL
        and result["response_sha256"] == p.sha(p.encode(raw))
        and result["patch_sha256"] == row["patch_sha256"]
        and result["packet_sha256"] == packet
        and result["before_sha256"] == plan["files"][job.scope]
        and (
            result["model"],
            result["job"],
            result["head"],
            result["source"],
            result["artifacts"],
        )
        == (p.MODEL, job_id, plan["head"], job.scope, str(run)),
        "receipt mismatch",
    )
    before = p.read(run / name / "reproduced.json")
    after = p.read(run / name / "candidate.json")
    p.check_baseline(before, plan["plan"]["fails"])
    p.require(
        before["names"] == after["names"] == baseline["names"]
        and before["failed"] == result["baseline_failures"]
        and after["failed"] == []
        and after["status"] == "passed"
        and after["returncode"] == 0
        and len(after["names"]) == result["passed"]
        and result["requests"] == [before["request_hash"], after["request_hash"]],
        "inconsistent test evidence",
    )
    row.update(
        status=result["status"],
        passed=result["passed"],
        receipt=str(run / name / "verified.json"),
        pytest_seconds=round(before["duration_seconds"] + after["duration_seconds"], 4),
    )
    return row


def check_loop_history(root, ids):
    """A reported automatic attempt must include its complete retry chain."""
    for index, job_id in enumerate(ids):
        folder = p.STATE / job_id
        parent = folder / "parent.json"
        if parent.exists():
            link = p.read(parent)
            p.require(
                index > 0 and link == dict(first=ids[0], previous=ids[index - 1]),
                "missing or reordered retry parent",
            )
        if (folder / "loop.json").exists():
            group = p.read(folder / "loop.json")
            p.require(
                index == 0
                and group["jobs"] == ids
                and group["project"] == str(root)
                and group["first"] == job_id
                and len(ids) <= group["max_attempts"],
                "incomplete automatic retry history",
            )
            for child in ids[1:]:
                p.require(
                    (p.STATE / child / "parent.json").is_file(), "missing retry parent"
                )


def scorecard(cohort):
    p.require(
        isinstance(cohort, list) and cohort, "expected a non-empty assignment list"
    )
    seen = set()
    tasks = set()
    rows = []
    for assignment in cohort:
        key = assignment["id"]
        ids = assignment["jobs"]
        p.require(
            key
            and isinstance(key, str)
            and isinstance(ids, list)
            and ids
            and key not in {r["id"] for r in rows},
            "invalid or repeated assignment",
        )
        root = Path(assignment["project"]).resolve(strict=True)
        holds = assignment.get("holds", {})
        p.require(
            isinstance(holds, dict)
            and set(holds) <= set(ids)
            and all(isinstance(v, str) and v.strip() for v in holds.values()),
            "invalid review holds",
        )
        attempts = []
        for job_id in ids:
            p.require(job_id not in seen, "repeated job")
            seen.add(job_id)
            attempt = inspect_attempt(root, job_id)
            if job_id in holds:
                p.require(
                    attempt["status"] == "verified_proposal",
                    "review hold requires passing tests",
                )
                attempt["review_hold"] = holds[job_id]
            if attempts:
                p.require(
                    (
                        attempts[-1]["status"] == "failed"
                        or "review_hold" in attempts[-1]
                    )
                    and attempt["created_at"] > attempts[-1]["created_at"]
                    and all(
                        attempt[k] == attempts[0][k]
                        for k in ("head", "source", "inputs_sha256")
                    ),
                    "retry must follow a failure or review hold on the same inputs",
                )
            attempts.append(attempt)
        check_loop_history(root, ids)
        identity = (root, attempts[0]["source"], attempts[0]["held_out_sha256"])
        p.require(identity not in tasks, "group retries under one assignment")
        tasks.add(identity)
        rows.append(dict(id=key, project=root.name, attempts=attempts))
    all_jobs = [j for r in rows for j in r["attempts"]]
    times = [j["request_seconds"] for j in all_jobs if "request_seconds" in j]
    successful = [
        r["attempts"][-1]
        for r in rows
        if r["attempts"][-1]["status"] == "verified_proposal"
    ]
    return dict(
        model=p.MODEL,
        assignments=len(rows),
        attempts=len(all_jobs),
        verified_first=sum(
            r["attempts"][0]["status"] == "verified_proposal" for r in rows
        ),
        verified=len(successful),
        review_holds=sum("review_hold" in j for j in all_jobs),
        latest_without_hold=sum("review_hold" not in j for j in successful),
        first_without_hold=sum(
            r["attempts"][0]["status"] == "verified_proposal"
            and "review_hold" not in r["attempts"][0]
            for r in rows
        ),
        pending=sum(j["status"] == "running" for j in all_jobs),
        timed_requests=len(times),
        total_request_seconds=round(sum(times), 4) if times else None,
        median_request_seconds=round(median(times), 4) if times else None,
        passing_test_executions=sum(j["passed"] for j in successful),
        rows=rows,
    )
