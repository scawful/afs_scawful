"""Replay team decisions and rebind each closed result to its original AFS job."""

import json
from pathlib import Path
import re
from statistics import median

from . import local_patch as p, syntax_repair as s, repair_review as review
from .explore_scorecard import blob
from .team_repair import TEAM_AGENT, TEAM_SCOPE, Team, schedule_rows


def outcome(team, hold):
    p.require(
        team.next() == ("close", "owner") and team.review is not None, "review required"
    )
    p.require(isinstance(hold, str) and len(hold) <= 500, "invalid owner decision")
    status = team.review["status"]
    if status == "eligible":
        status = "held" if hold else "verified"
    return dict(
        job=team.job.id,
        packet=team.packet,
        review=team.tip,
        patch=team.receipts[-1]["patch"],
        status=status,
        hold=hold,
        applied=False,
    )


def restore(entry):
    root = Path(entry["project"]).resolve(strict=True)
    job_id = entry["team"]
    p.require(
        re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", job_id), "invalid job ID"
    )
    run = p.STATE / job_id
    p.require(run.resolve() == run, "linked run directory")
    ctx = p.project_context(root)
    job = p.AgentJobQueue(ctx).get(job_id)
    final = p.read(run / "outcome.json")
    manifest = p.read(run / "manifest.json")
    spec = manifest["spec"]
    packet = p.sha(p.encode(manifest))
    p.require(
        job
        and job.status == "done"
        and not job.allow_destructive
        and job.assigned_to == manifest["agent"] == TEAM_AGENT
        and job.scope == TEAM_SCOPE
        and job.id == manifest["job"] == job_id
        and job.prompt == spec["prompt"]
        and final["packet"] == packet
        and job.result == json.dumps(final, sort_keys=True)
        and manifest["context"] == str(ctx)
        and spec["root"] == str(root)
        and re.fullmatch(r"[0-9a-f]{40,64}", spec["head"])
        and spec["protocol_team"] == 1
        and manifest["models"] == s.MODELS,
        "team job or manifest drift",
    )
    base = p.read(run / "baseline.json")
    seed = p.read(run / "seed.json")
    p.require(
        p.sha(p.encode(base)) == manifest["baseline"]
        and p.sha(p.encode(seed)) == manifest["seed"]
        and not seed["failed"]
        and len(base["failed"]) == len(set(spec["fails"])) == 2,
        "changed original checks",
    )
    p.check_baseline(base, spec["fails"])
    review.validate_controls(seed, 1)
    for name in ("regression", "audit", "probe"):
        blob(run / (name + ".py"), manifest["private"][name])
    files = {p.REGRESSION: (run / "regression.py").read_text()}
    for path in [*spec["sources"], *spec["include"], *spec["tests"]]:
        p.require(re.fullmatch(r"(?:[\w-]+/)*[\w-]+\.py", path), "invalid tracked path")
        files[path] = p.git(root, "show", spec["head"] + ":" + path).decode()
    p.require(
        manifest["inputs"] == {k: p.sha(v) for k, v in files.items()}
        and blob(run / "initial.txt", manifest["initial"])
        == s.context(
            job.prompt, files, spec["sources"], [], "Locate the affected functions."
        )[0],
        "frozen source changed",
    )
    team = Team(root, job, run, packet, spec, files, base)
    p.require(
        team.replay() == "close" and outcome(team, final["hold"]) == final,
        "unconfirmed team result",
    )
    return team, final


def assignment(entry):
    team, final = restore(entry)
    stages = {}
    for receipt in team.receipts:
        calls = receipt["calls"]
        attempts = receipt["attempts"]
        stages[receipt["stage"]] = dict(
            actor=receipt["actor"],
            requests=len(calls),
            activations=sum(c["activated"] for c in calls),
            seconds=round(sum(c["seconds"] for c in calls), 4),
            truncated=sum(c["finish"] == "length" for c in calls),
            edits=len(attempts),
            tested=sum("patch" in a for a in attempts),
            rolled_back=sum(a["action"] == "rolled_back" for a in attempts),
            repaired=receipt["before"].bit_count() - receipt["after"].bit_count(),
            retained=[a["symbol"] for a in attempts if a["action"] == "retained"],
            selected=receipt["symbols"],
            digest=p.sha(p.encode(receipt)),
        )
    return dict(
        id=entry["id"],
        team=team.job.id,
        project=str(team.root),
        head=team.spec["head"],
        packet=team.packet,
        artifacts=str(team.run),
        tests=len(team.base["names"]),
        status=final["status"],
        hold=final["hold"],
        remaining=team.failed,
        repaired=2 - len(team.failed),
        complete=not team.failed,
        review=team.review,
        review_sha256=team.tip,
        patch=final["patch"],
        stages=stages,
    )


def scorecard(cohort):
    schedule_rows(cohort)
    rows = [assignment(row) for row in cohort]
    prompts = {
        (r["project"], p.read(Path(r["artifacts"]) / "manifest.json")["initial"])
        for r in rows
    }
    p.require(len(prompts) == len(rows), "repeated assignment")
    stages = [stage for row in rows for stage in row["stages"].values()]
    totals = {
        k: sum(s[k] for s in stages)
        for k in (
            "requests",
            "activations",
            "truncated",
            "edits",
            "tested",
            "rolled_back",
            "repaired",
        )
    }
    totals.update(
        {
            k: sum(r["status"] == k for r in rows)
            for k in ("partial", "regression", "hold", "held", "verified", "unresolved")
        }
    )
    totals.update(
        complete=sum(r["complete"] for r in rows),
        generated=sum(r["review"]["generated_valid"] for r in rows),
        coverage=sum(r["review"]["covered"] for r in rows),
        tests=sum(r["tests"] for r in rows),
        failures=2 * len(rows),
        recovery_cases=sum("recover" in r["stages"] for r in rows),
        median_seconds=round(
            median(sum(s["seconds"] for s in r["stages"].values()) for r in rows), 4
        ),
    )
    by_actor = {
        actor: {
            k: sum(stage[k] for stage in stages if stage["actor"] == actor)
            for k in ("requests", "activations", "seconds", "tested", "repaired")
        }
        for actor in s.MODELS
    }
    return dict(
        assignments=len(rows),
        models=s.MODELS,
        actors=by_actor,
        totals=totals,
        rows=rows,
        applied=False,
    )
