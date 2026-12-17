"""Audit matched exploration views against prior closed AFS jobs without inference."""

from __future__ import annotations

from pathlib import Path
import re

from . import local_patch as p, syntax_repair as s, team_navigation as nav
from .team_repair import fields, schedule_rows


def read_choice(reply, allowed):
    try:
        choice = s.decode(reply["content"])
        ids = choice["read"]
        p.require(
            reply["finish"] == "stop"
            and set(choice) == {"read"}
            and isinstance(ids, list)
            and len(ids) == len(set(ids)) == 2
            and all(value in allowed for value in ids),
            "invalid choices",
        )
        return ids
    except (ValueError, RecursionError, KeyError, TypeError):
        return []


def summarize(rows, digest):
    views = {}
    for mode in nav.EXPLORERS:
        samples = [row for row in rows if row["mode"] == mode]
        views[mode] = dict(
            both=sum(row["hits"] == 2 for row in samples),
            hits=sum(row["hits"] for row in samples),
            invalid=sum(not row["ids"] for row in samples),
            seconds=round(sum(row["seconds"] for row in samples), 2),
            chars=sum(row["size"] for row in samples),
        )
    winner = max(views, key=lambda mode: (views[mode]["both"], views[mode]["hits"]))
    return dict(
        model=s.MODELS["devstral"], digest=digest, views=views, winner=winner, rows=rows
    )


def audit(cohort, folder: Path, digest):
    from .team_scorecard import restore

    schedule_rows(cohort)
    folder = folder.resolve(strict=True)
    plan = p.read(folder / "plan.json")
    keys = {item["id"] for item in cohort}
    p.require(
        p.sha(p.encode(plan)) == digest
        and plan["model"] == s.MODELS["devstral"]
        and set(plan["pins"]) == set(plan["truth"]) == keys
        and len(plan["plan"]) == len(cohort) * len(nav.EXPLORERS),
        "benchmark plan drift",
    )
    rows = []
    packets = set()
    for i, item in enumerate(cohort):
        key = item["id"]
        p.require(re.fullmatch(r"[a-zA-Z0-9_-]{1,60}", key), "invalid case ID")
        team, _ = restore(item)
        p.require(
            team.spec.get("protocol_team") in (2, 4) and team.packet not in packets,
            "expected distinct Python navigation jobs",
        )
        packets.add(team.packet)
        funcs = s.functions(team.original, team.spec["sources"])
        names = {
            k: path[:-3].replace("/", ".") + "." + name
            for k, (path, name, _) in funcs.items()
        }
        targets = plan["truth"][key]
        p.require(
            plan["pins"][key]
            == dict(head=team.spec["head"], packet=team.packet, names=names)
            and isinstance(targets, list)
            and len(targets) == len(set(targets)) == 2
            and set(targets) <= set(names),
            "benchmark source or target drift",
        )
        schema = fields(
            read=dict(
                type="array",
                items=dict(type="string", enum=list(funcs)),
                minItems=2,
                maxItems=2,
            )
        )
        count = len(nav.EXPLORERS)
        for offset in range(count):
            mode = nav.EXPLORERS[(i + offset) % count]
            body = nav.explore(team.spec["prompt"], funcs, mode)
            stamp = folder / f"{key}-{mode}.start"
            proof = folder / f"{key}-{mode}.json"
            p.require(
                plan["plan"][i * count + offset]
                == dict(key=key, mode=mode, body=body, schema=schema)
                and stamp.resolve() == stamp
                and stamp.read_text() == digest
                and proof.resolve() == proof,
                "benchmark dispatch drift",
            )
            reply = p.read(proof)
            s.validate_response(reply, "devstral", body, schema)
            ids = read_choice(reply, names)
            rows.append(
                dict(
                    case=key,
                    mode=mode,
                    ids=ids,
                    truth=targets,
                    hits=len(set(ids) & set(targets)),
                    seconds=reply["seconds"],
                    size=len(body),
                    request=reply["request"],
                    digest=p.sha(p.encode(reply)),
                )
            )
    result = summarize(rows, digest)
    p.require(result == p.read(folder / "results.json"), "benchmark tally drift")
    return result
