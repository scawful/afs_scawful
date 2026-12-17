"""Validate a closed MM comparison without contacting MM or executing project code."""

from __future__ import annotations

import json
from pathlib import Path
import re
from statistics import median

from . import local_patch as p, syntax_repair as s, repair_review as review
from .explore_scorecard import blob


def verify(root, job, run, packet, reviewed, holds):
    manifest = p.read(run / "manifest.json")
    spec = manifest["spec"]
    p.require(
        job.id == manifest["job"] == run.name
        and job.assigned_to == manifest["agent"] == s.AGENT
        and job.scope == s.SCOPE
        and not job.allow_destructive
        and job.prompt == spec["prompt"]
        and manifest["context"] == str(p.project_context(root))
        and spec["root"] == str(root)
        and re.fullmatch(r"[0-9a-f]{40,64}", spec["head"])
        and manifest["models"] == s.MODELS
        and manifest["limits"] == [s.MAX_EDITS, s.MAX_TURNS, s.LIMIT]
        and p.sha(p.encode(manifest)) == packet
        and set(holds) == set(s.SOLVERS)
        and all(isinstance(v, str) and len(v) <= 500 for v in holds.values()),
        "wrong pair or packet",
    )
    for name in ("regression", "audit", "probe"):
        blob(run / (name + ".py"), manifest["private"][name])
    base = p.read(run / "baseline.json")
    seed = p.read(run / "seed.json")
    p.require(
        p.sha(p.encode(base)) == manifest["baseline"]
        and p.sha(p.encode(seed)) == manifest["seed"]
        and not seed["failed"]
        and seed["values"][0].startswith("ok:"),
        "changed control or baseline",
    )
    p.check_baseline(base, spec["fails"])
    review.validate_controls(seed, 1)
    files = {p.REGRESSION: (run / "regression.py").read_text()}
    for path in [*spec["sources"], *spec["tests"], *spec["include"]]:
        p.require(
            re.fullmatch(r"(?:[\w-]+/)*[\w-]+\.py", path), "unexpected source path"
        )
        files[path] = p.git(root, "show", spec["head"] + ":" + path).decode()
    p.require(
        {k: p.sha(v) for k, v in files.items()} == manifest["inputs"]
        and s.context(
            job.prompt, files, spec["sources"], [], "Locate the affected functions."
        )[0]
        == blob(run / "initial.txt", manifest["initial"]),
        "original inputs changed",
    )
    result = review.audit(root, job, run, spec, files, base)
    p.require(result["digest"] == reviewed, "wrong review digest")
    statuses = {}
    for k, v in result["results"].items():
        status = v["status"]
        if status == "eligible":
            status = "held" if holds[k] else "verified"
        statuses[k] = status
    return dict(
        job=job.id,
        packet=packet,
        review=reviewed,
        status="reviewed",
        results=statuses,
        holds=holds,
        applied=False,
    )


def finish(root, job, run, summary, *, interrupted=False):
    ctx = p.project_context(root)
    p.require(
        p.owner(root, job.id, agent=s.AGENT).updated_at == job.updated_at,
        "claim changed",
    )
    p.publish(run / "outcome.json", p.encode(summary))
    p.AgentJobQueue(ctx).move(
        job.id,
        "failed" if interrupted else "done",
        result=json.dumps(summary, sort_keys=True),
    )
    p.WorkClaimStore(ctx).release("agent_job", job.id, agent=s.AGENT)
    return summary


def close(root, job, run, args):
    holds = {k: getattr(args, "hold_" + k).strip() for k in s.SOLVERS}
    summary = verify(root, job, run, args.packet_sha256, args.reviewed_sha256, holds)
    s.pinned(root, job, run, args.packet_sha256)
    return finish(root, job, run, summary)


def assignment(entry):
    root = Path(entry["project"]).resolve(strict=True)
    job_id = entry["pair"]
    p.require(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", job_id), "invalid job")
    run = p.STATE / job_id
    p.require(run.resolve() == run, "linked artifacts")
    job = p.AgentJobQueue(p.project_context(root)).get(job_id)
    outcome = p.read(run / "outcome.json")
    p.require(
        job
        and job.status == "done"
        and job.result == json.dumps(outcome, sort_keys=True)
        and outcome
        == verify(
            root, job, run, outcome["packet"], outcome["review"], outcome["holds"]
        ),
        "unconfirmed outcome",
    )
    base = p.read(run / "baseline.json")
    info = p.read(run / "review/review.json")
    results = {}
    for k in s.SOLVERS:
        solver = p.read(run / k / "solver.json")
        proof = info["results"][k]
        history = solver["steps"]
        replies = [
            p.read(run / k / f"turn-{i}/response.json")
            for i in range(1, len(history) + 1)
        ]
        edits = [t for t in history if t["action"] not in ("read", "invalid")]
        results[k] = dict(
            status=outcome["results"][k],
            hold=outcome["holds"][k],
            reads=sum(t["action"] == "read" for t in history),
            proposals=solver["proposals"],
            tested=sum("verification" in t for t in history),
            rolled_back=sum(t["action"] == "rolled_back" for t in history),
            first_improved=bool(edits and edits[0]["action"] == "retained"),
            repaired=len(base["failed"]) - solver["remaining"],
            remaining=solver["failed"],
            complete=not solver["remaining"],
            retained=solver["accepted"],
            requests=len(history),
            duplicate_prompts=len(history) - len({t["prompt"] for t in history}),
            truncated=sum(r["finish"] == "length" for r in replies),
            invalid=sum(t["action"] == "invalid" for t in history),
            seconds=round(sum(t["seconds"] for t in history), 4),
            patch=solver["patch"],
            control=proof,
        )
    manifest = p.read(run / "manifest.json")
    return dict(
        id=entry["id"],
        mode="focus" if manifest["spec"].get("focus") else "standard",
        initial=manifest["initial"],
        project=str(root),
        pair=job.id,
        head=manifest["spec"]["head"],
        artifacts=str(run),
        tests=len(base["names"]),
        failures=len(base["failed"]),
        review_requests=len(info["calls"]),
        generated=info["results"][s.SOLVERS[0]]["generated_valid"],
        review=outcome["review"],
        solvers=results,
    )


def scorecard(cohort):
    p.require(
        isinstance(cohort, list)
        and 1 <= len(cohort) <= 100
        and all(
            set(row) == {"id", "project", "pair"}
            and isinstance(row["id"], str)
            and row["id"].strip()
            for row in cohort
        )
        and all(len({row[k] for row in cohort}) == len(cohort) for k in ("id", "pair")),
        "invalid or duplicate assignment",
    )
    rows = [assignment(row) for row in cohort]
    p.require(
        len({r["mode"] for r in rows}) == 1
        and len({(r["project"], r["head"], r["initial"]) for r in rows}) == len(rows),
        "separate protocol variants and repeated assignments",
    )
    totals = {}
    for k in s.SOLVERS:
        entries = [row["solvers"][k] for row in rows]
        totals[k] = dict(
            **{
                name: sum(e[name] for e in entries)
                for name in (
                    "requests",
                    "duplicate_prompts",
                    "truncated",
                    "invalid",
                    "reads",
                    "first_improved",
                    "proposals",
                    "tested",
                    "rolled_back",
                    "repaired",
                    "complete",
                )
            },
            **{
                label: sum(e["status"] == label for e in entries)
                for label in (
                    "unresolved",
                    "partial",
                    "regression",
                    "hold",
                    "held",
                    "verified",
                )
            },
            median_seconds=round(median(e["seconds"] for e in entries), 4),
        )
    return dict(
        mode=rows[0]["mode"],
        models=s.MODELS,
        assignments=len(rows),
        failures=sum(r["failures"] for r in rows),
        generated=sum(r["generated"] for r in rows),
        review_requests=sum(r["review_requests"] for r in rows),
        totals=totals,
        rows=rows,
        applied=False,
    )
