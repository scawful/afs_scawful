"""Reproduce discovery metrics from immutable inputs, AFS jobs and test receipts."""

import json
import math
import re
from pathlib import Path
from statistics import median

from . import local_patch as p
from . import patch_explore as e


def blob(path, digest):
    p.require(
        path.resolve() == path and p.sha(path.read_bytes().decode()) == digest,
        f"evidence mismatch: {path.name}",
    )
    return path.read_text()


def passed(base, result):
    p.require(
        result["names"] == base["names"]
        and (result["status"], result["returncode"])
        == (("failed", 1) if result["failed"] else ("passed", 0)),
        "inconsistent test result",
    )
    return not result["failed"]


def audit(root, job, run, session):
    manifest = p.read(run / "manifest.json")
    spec = manifest["spec"]
    p.require(
        job.scope == e.SCOPE
        and job.assigned_to == p.AGENT
        and not job.allow_destructive
        and job.id == session["job"] == manifest["job"]
        and spec["root"] == str(root)
        and manifest["context"] == str(p.project_context(root))
        and spec["prompt"] == job.prompt
        and session["packet"] == p.sha(p.encode(manifest))
        and session["applied"] is False
        and p.read(run / "dispatch.json") == dict(job=job.id, packet=session["packet"]),
        "wrong discovery job or inputs",
    )
    blob(run / "regression.py", manifest["inputs"][p.REGRESSION])
    base = p.read(run / "baseline.json")
    p.require(p.sha(p.encode(base)) == manifest["baseline"], "changed baseline")
    p.check_baseline(base, spec["fails"])
    p.require(re.fullmatch(r"[0-9a-f]{40,64}", spec["head"]), "invalid head")
    files = {
        k: p.git(root, "show", spec["head"] + ":" + k).decode() for k in spec["sources"]
    }
    p.require(
        all(p.sha(v) == manifest["inputs"][k] for k, v in files.items()), "wrong source"
    )
    items = e.catalog(files, spec["sources"])
    history = []
    opened = []
    visible = set()
    attempted = set()
    final = []
    symbols = set()
    seen = set()
    ok = False
    edits = tested = 0
    turns = session["turns"]
    p.require(
        1 <= len(turns) <= e.MAX_TURNS and len(list(run.glob("turn-*"))) == len(turns),
        "incomplete discovery history",
    )
    expected = blob(run / "prompt.txt", manifest["initial"])
    p.require(
        expected
        == e.request(
            job.prompt,
            items,
            [],
            "Start by locating the relevant functions.",
            e.MAX_TURNS,
            spec.get("protocol", 1),
        ),
        "unexpected initial prompt",
    )
    for number, digest in enumerate(turns, 1):
        p.require(not ok and edits < e.MAX_EDITS, "unexpected extra turn")
        folder = run / f"turn-{number}"
        turn = p.read(folder / "turn.json")
        raw = p.read(folder / "response.json")
        e.identity(raw)
        p.require(
            p.sha(p.encode(turn)) == digest
            and p.sha(p.encode(raw)) == turn["response"]
            and turn["visible"] == opened
            and blob(folder / "prompt.txt", turn["prompt"]) == expected,
            "changed turn",
        )
        op, arg = e.action(raw["content"], items, opened, spec.get("protocol", 1))
        p.require(op == turn["action"], "action mismatch")
        time = raw["request_seconds"]
        p.require(math.isfinite(time) and time >= 0, "invalid time")
        visible.update(items[k].path + ":" + items[k].name for k in opened)
        if op == "edit":
            edits += 1
            checked = []

            def evaluate(changed, diff):
                p.require(
                    blob(folder / "proposal.diff", turn["patch"]) == diff,
                    "diff mismatch",
                )
                candidate = p.read(folder / "candidate.json")
                p.require(
                    p.sha(p.encode(candidate)) == turn["candidate"],
                    "test record mismatch",
                )
                passed(base, candidate)
                checked.extend(changed)
                return candidate

            ok, note = e.assess(
                files, items, opened, arg, seen, base, evaluate, spec.get("protocol", 1)
            )
            attempted.update(checked)
            if checked:
                tested += 1
            p.require(
                bool(checked) == ("patch" in turn) == ("candidate" in turn)
                and bool(checked)
                == (folder / "proposal.diff").exists()
                == (folder / "candidate.json").exists()
                and note == turn["feedback"],
                "inconsistent edit history",
            )
            if ok:
                final = sorted(checked)
                anchors = {int(row.partition("|")[0]) for row in arg.splitlines()}
                symbols = {
                    items[k].path + ":" + items[k].name
                    for k in opened
                    if anchors.intersection(items[k].numbered())
                }
                p.require(
                    session["patch"] == turn["patch"]
                    and session["proposal"] == str(folder / "proposal.diff"),
                    "stale pass",
                )
        else:
            p.require(
                e.inspect(items, opened, op, arg) == turn["feedback"],
                "discovery mismatch",
            )
        p.require(turn["opened"] == opened, "read history mismatch")
        history.append(
            dict(
                action=op,
                seconds=time,
                turn=number,
                artifacts=str(folder),
                outcome=(
                    "passed"
                    if ok
                    else "failed"
                    if "candidate" in turn
                    else "rejected"
                    if op == "edit"
                    else op
                ),
            )
        )
        if number < len(turns):
            expected = e.request(
                job.prompt,
                items,
                opened,
                turn["feedback"],
                e.MAX_TURNS - number,
                spec.get("protocol", 1),
            )
    p.require(
        (ok and session["status"] == "needs_review")
        or (
            not ok
            and session["status"] == "exhausted"
            and (len(turns) == e.MAX_TURNS or edits == e.MAX_EDITS)
        ),
        "missing terminal attempt",
    )
    return dict(
        protocol=spec.get("protocol", 1),
        history=history,
        read=sorted(visible),
        attempted=sorted(attempted),
        changed=final,
        edited_functions=sorted(symbols),
        head=spec["head"],
        tests=len(base["names"]),
        defects=len(base["failed"]),
        edits=edits,
        tested=tested,
        patch=session.get("proposal"),
        prompt=job.prompt,
    )


def scorecard(cohort):
    p.require(isinstance(cohort, list) and 1 <= len(cohort) <= 100, "supply a cohort")
    rows = []
    seen = set()
    for entry in cohort:
        job_id = entry["job"]
        key = entry["id"]
        root = Path(entry["project"]).resolve(strict=True)
        p.require(
            re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", job_id)
            and job_id not in seen
            and key
            and key not in {r["id"] for r in rows},
            "invalid or repeated job",
        )
        seen.add(job_id)
        run = p.STATE / job_id
        p.require(run.resolve() == run, "linked state")
        job = p.AgentJobQueue(p.project_context(root)).get(job_id)
        outcome = p.read(run / "outcome.json")
        p.require(
            job and job.result == json.dumps(outcome, sort_keys=True),
            "unconfirmed outcome",
        )
        session = p.read(run / "session.json")
        row = audit(root, job, run, session)
        status = outcome["status"]
        if session["status"] == "needs_review":
            proof = json.loads(
                blob(run / "verified.json", outcome["review"]),
                object_pairs_hook=p.unique,
            )
            base = p.read(run / "baseline.json")
            p.require(
                job.status == "done"
                and status == ("held" if outcome["hold"] else "verified")
                and all(outcome[k] == v for k, v in session.items() if k != "status")
                and proof["before"]["names"] == base["names"]
                and proof["before"]["failed"] == base["failed"]
                and passed(base, proof["after"])
                and outcome["passed"] == row["tests"],
                "review mismatch",
            )
        else:
            p.require(
                job.status == "failed" and session == outcome, "incorrect failed job"
            )
        rows.append(
            dict(
                row,
                id=key,
                job=job_id,
                project=str(root),
                status=status,
                hold=outcome.get("hold", ""),
                artifacts=str(run),
            )
        )
    times = [t["seconds"] for r in rows for t in r["history"]]
    passed_rows = [r for r in rows if r["status"] in ("held", "verified")]
    return dict(
        model=p.MODEL,
        assignments=len(rows),
        requests=len(times),
        read_requests=sum(t["action"] == "read" for r in rows for t in r["history"]),
        searches=sum(t["action"] == "search" for r in rows for t in r["history"]),
        proposed=sum(r["edits"] for r in rows),
        tested=sum(r["tested"] for r in rows),
        first=sum(r["edits"] == 1 for r in passed_rows),
        passed=len(passed_rows),
        verified=sum(r["status"] == "verified" for r in rows),
        held=sum(r["status"] == "held" for r in rows),
        exhausted=len(rows) - len(passed_rows),
        baseline_checks=sum(r["tests"] for r in rows),
        failing_checks=sum(r["defects"] for r in rows),
        passed_checks=sum(r["tests"] for r in passed_rows),
        verified_checks=sum(
            r["tests"] for r in passed_rows if r["status"] == "verified"
        ),
        request_seconds=round(sum(times), 4),
        median_seconds=round(median(times), 4),
        rows=rows,
    )
