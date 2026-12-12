"""Replay team decisions and rebind each closed result to its original AFS job."""

import json
from pathlib import Path
import re
from statistics import median

from . import local_patch as p, syntax_repair as s, repair_review as review
from .explore_scorecard import blob
from .team_navigation import initial
from .team_repair import TEAM_AGENT, TEAM_SCOPE, Team, schedule_rows


def outcome(team, hold, boundary=None):
    p.require(
        team.next() == ("close", "owner") and team.review is not None, "review required"
    )
    p.require(isinstance(hold, str) and len(hold) <= 500, "invalid owner decision")
    if boundary is None:
        p.require(
            not (team.run / "boundary.json").exists(),
            "cannot omit an existing boundary review",
        )
    status = team.review["status"]
    if boundary and set(boundary["after"]) - set(boundary["before"]):
        status = "regression"
    if status == "eligible":
        status = "held" if hold or (boundary and boundary["after"]) else "verified"
    return dict(
        **({"boundary": boundary} if boundary else {}),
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
    if spec.get("protocol_team") in (3, 5, 7):
        from . import team_cpp

        p.require(
            job
            and job.id == job_id
            and job.status == "done"
            and not job.allow_destructive
            and job.result == json.dumps(final, sort_keys=True)
            and final["packet"] == packet,
            "C++ job or result drift",
        )
        team = team_cpp.NativeTeam(
            root, job, run, packet, *team_cpp.pinned(root, job, run, packet, live=False)
        )
        p.require(
            team.replay() == "close" and outcome(team, final["hold"]) == final,
            "incomplete native qualification",
        )
        return team, final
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
        and spec["protocol_team"] in (1, 2, 4, 6)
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
        and blob(run / "initial.txt", manifest["initial"]) == initial(spec, files),
        "frozen source changed",
    )
    team = Team(root, job, run, packet, spec, files, base)
    p.require(team.replay() == "close", "unreviewed team job")
    if spec["protocol_team"] == 6:
        p.require("boundary" in final, "missing guided boundary")
    boundary = (
        boundary_review(team, receipt=final["boundary"])
        if "boundary" in final
        else None
    )
    p.require(
        outcome(team, final["hold"], boundary) == final,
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
    detail = {}
    if team.spec["protocol_team"] in (4, 5, 6, 7):
        detail = dict(
            language="Python" if team.spec["protocol_team"] in (4, 6) else "C++",
            explorer=team.spec.get("explorer", "clang"),
            protected_rollbacks=sum(
                bool(a.get("protected_failure")) for a in team.attempts
            ),
        )
    if team.guided:
        detail["lead"] = team.spec["lead"]
        initial = team.receipts[0]["provisional"]
        detail["second_read"] = bool(initial)
        detail["provisional"] = [team.symbol(k) for k in initial]
        detail["reselected"] = bool(
            initial and set(initial) != set(team.receipts[0]["selection"])
        )
    return dict(
        **detail,
        **({"boundary": final["boundary"]} if "boundary" in final else {}),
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
    seeded = {row["review"].get("seeded", False) for row in rows}
    p.require(len(seeded) == 1, "report seeded qualifications separately")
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
    if all("language" in row for row in rows):
        totals["protected_rollbacks"] = sum(row["protected_rollbacks"] for row in rows)
        totals["by_language"] = {}
        for lang in sorted({row["language"] for row in rows}):
            part = [row for row in rows if row["language"] == lang]
            totals["by_language"][lang] = dict(
                assignments=len(part),
                failures=2 * len(part),
                repaired=sum(row["repaired"] for row in part),
                complete=sum(row["complete"] for row in part),
                verified=sum(row["status"] == "verified" for row in part),
            )
    if all("lead" in row for row in rows):
        totals["by_lead"] = {}
        for lead in s.SOLVERS:
            group = [r for r in rows if r["lead"] == lead]
            if group:
                totals["by_lead"][lead] = dict(
                    assignments=len(group),
                    initial=sum(r["stages"]["repair"]["repaired"] for r in group),
                    recovery=sum(
                        r["stages"].get("recover", {}).get("repaired", 0) for r in group
                    ),
                    verified=sum(r["status"] == "verified" for r in group),
                )
    by_actor = {
        actor: {
            k: sum(stage[k] for stage in stages if stage["actor"] == actor)
            for k in ("requests", "activations", "seconds", "tested", "repaired")
        }
        for actor in s.MODELS
    }
    return dict(
        **({"qualification": "seeded-cpp-headers"} if True in seeded else {}),
        assignments=len(rows),
        models=s.MODELS,
        actors=by_actor,
        totals=totals,
        rows=rows,
        applied=False,
    )


def boundary_review(team, *, tests=None, receipt=None):
    """Evaluate a final owner suite once. Offline scoring reads only the pinned proof."""
    from .team_repair import check_result

    p.require(
        team.spec["protocol_team"] in (2, 4, 6),
        "boundary checks require a Python navigation job",
    )
    path = team.run / "boundary.json"
    if tests is not None and path.exists():
        # A close can stop after publishing proof but before committing its outcome.
        # Allow pickup of the same suite only, then verify it by rerunning both snapshots.
        p.require(
            path.resolve() == path and p.read(path)["tests"] == tests,
            "boundary suite changed",
        )
    if tests is not None:
        p.require(0 < len(tests.encode()) <= 65536, "invalid boundary suite")

        def run(files, phase):
            return p.check(
                team.root, {**files, p.REGRESSION: tests}, p.REGRESSION, phase
            )

        data = dict(
            packet=team.packet,
            review=team.tip,
            tests=tests,
            original=run(team.original, "baseline"),
            candidate=run(team.active, "candidate"),
        )
    else:
        data = json.loads(blob(path, receipt["sha256"]), object_pairs_hook=p.unique)

    p.require(
        data["packet"] == team.packet and data["review"] == team.tip,
        "boundary input drift",
    )
    baseline = data["original"]
    result = data["candidate"]
    for item in (baseline, result):
        check_result(item, baseline)
    p.require(baseline["failed"], "boundary suite must detect the original defect")
    summary = dict(
        sha256=p.sha(p.encode(data)),
        tests=len(result["names"]),
        before=baseline["failed"],
        after=result["failed"],
    )
    if tests is not None:
        if path.exists():
            existing = p.read(path)
            for phase in ("original", "candidate"):
                for key in ("names", "failed", "status", "returncode"):
                    p.require(
                        data[phase][key] == existing[phase][key], "boundary rerun drift"
                    )
            p.require(existing["tests"] == tests, "boundary suite changed")
            summary["sha256"] = p.sha(p.encode(existing))
            return boundary_review(team, receipt=summary)
        p.publish(path, p.encode(data))
    else:
        p.require(summary == receipt, "boundary result drift")
    return summary
