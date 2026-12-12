"""Offline replay of paired single-edit trials on previously closed jobs."""

from __future__ import annotations

from collections import Counter
from pathlib import Path
import re

from . import local_patch as p, syntax_repair as s
from .explore_scorecard import blob
from .team_cpp import NativeTeam
from .team_repair import Team, schedule_rows
from .team_scorecard import restore


def _candidate(base, mode, actor):
    # Every trial starts from the exact unedited snapshot, never the other
    # solver's candidate or the cumulative edits from the closed assignment.
    spec = dict(base.spec)
    args = (base.root, base.job, base.run, base.packet, spec, base.original, base.base)
    if isinstance(base, NativeTeam):
        return NativeTeam(*args, base.reference, base.style)
    if mode == "guided":
        spec.update(protocol_team=6, lead=actor)
    return Team(*args)


def _summarize(rows):
    hits = {}
    for row in rows:
        hits.setdefault(row["case"], set()).update(row["removed"])
    return dict(
        attempts=len(rows),
        fixed=sum(len(items) for items in hits.values()),
        pairs=sum(len(items) == 2 for items in hits.values()),
        blocked=sum("New helper call blocked" in row["event"]["hint"] for row in rows),
        seconds=round(sum(row["seconds"] for row in rows), 3),
        actions=dict(Counter(row["action"] for row in rows)),
    )


def _replay(folder, pin, job, record):
    actor, mode = record["profile"], record["mode"]
    key, slot = record["case"], record["slot"]
    label = f"{actor}-{key}-{slot}-{mode}"
    run = folder / label
    p.require(
        run.resolve() == run
        and (run / "dispatch").resolve() == run / "dispatch"
        and (run / "dispatch").read_text() == pin,
        "wrong benchmark dispatch",
    )
    raw = p.read(run / "reply.json")
    digest = p.sha(p.encode(raw))
    blob(run / "reply.json", digest)
    probe = _candidate(job, mode, actor)
    probe.folder = run
    probe.proofs = {}
    probe.calls = [{}]

    def recorded(prompt, schema):
        p.require(
            prompt == record["body"] and schema == record["schema"], "lead prompt drift"
        )
        s.validate_response(raw, actor, prompt, schema)
        return raw

    probe.ask = recorded
    probe.edit(record["id"])
    (event,) = probe.attempts
    removed = sorted(set(job.base["failed"]) - set(probe.failed))
    p.require(
        bool(removed) == (event["action"] == "retained"), "unexpected trial outcome"
    )
    row = dict(
        label=label,
        case=key,
        slot=slot,
        actor=actor,
        mode=mode,
        host=raw["host"],
        seconds=raw["seconds"],
        finish=raw["finish"],
        request=raw["request"],
        response=digest,
        proofs=probe.proofs,
        action=event["action"],
        event=event,
        removed=removed,
    )
    blob(run / "decision.json", p.sha(p.encode(row)))
    return row


def audit(cohort, folder: Path, pin):
    """Reconstruct all prompts, guarded edits, decisions and paired totals offline."""
    schedule_rows(cohort)
    folder = folder.resolve(strict=True)
    blob(folder / "plan.json", pin)
    plan = p.read(folder / "plan.json")
    p.require(plan["models"] == s.MODELS, "benchmark model drift")
    jobs = {}
    expected = set()
    for entry in cohort:
        key = entry["id"]
        p.require(re.fullmatch(r"[A-Za-z0-9_-]{1,60}", key), "invalid case ID")
        base, _ = restore(entry)
        p.require(base.spec["protocol_team"] in (4, 5), "unsupported comparison source")
        jobs[key] = base
        for slot in (1, 2):
            for actor in s.SOLVERS:
                expected.add((key, slot, actor, "guided"))
            if not isinstance(base, NativeTeam):
                expected.add((key, slot, "devstral", "plain"))
    p.require(
        len({job.packet for job in jobs.values()}) == len(cohort),
        "repeated benchmark job",
    )
    rows = []
    slots = {}
    for record in plan["records"]:
        key, slot = record["case"], record["slot"]
        trial = (key, slot, record["profile"], record["mode"])
        p.require(
            type(slot) is int and trial in expected, "duplicate or invalid lead trial"
        )
        expected.remove(trial)
        job = jobs[key]
        identifier = record["id"]
        p.require(
            record["packet"] == job.packet
            and identifier in job.index()
            and slots.setdefault((key, slot), identifier) == identifier,
            "lead selection drift",
        )
        rows.append(_replay(folder, pin, job, record))
    p.require(
        not expected and all(slots[k, 1] != slots[k, 2] for k in jobs),
        "incomplete lead comparison",
    )
    summary = {}
    for actor, mode in (
        ("devstral", "guided"),
        ("gemma12", "guided"),
        ("devstral", "plain"),
    ):
        group = [r for r in rows if (r["actor"], r["mode"]) == (actor, mode)]
        summary[actor + "-" + mode] = dict(
            total=_summarize(group),
            python=_summarize(
                [r for r in group if not isinstance(jobs[r["case"]], NativeTeam)]
            ),
            cpp=_summarize(
                [r for r in group if isinstance(jobs[r["case"]], NativeTeam)]
            ),
        )
    output = dict(pin=pin, summary=summary, rows=rows)
    blob(folder / "results.json", p.sha(p.encode(output)))
    return output
