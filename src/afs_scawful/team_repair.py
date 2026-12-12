"""One claimed AFS job, a shared candidate and a checked receipt at each handoff."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess

from . import (
    local_patch as p,
    patch_explore as e,
    syntax_repair as s,
    team_gate,
    team_feedback as feedback,
    team_navigation as nav,
)

TEAM_AGENT = "afs-local-team"
TEAM_SCOPE = "python-engineering-team"


def register_team(phases):
    for name, help_text in (
        (
            "team-exploration-audit",
            "Reproduce a matched Devstral navigation benchmark offline",
        ),
        (
            "team-lead-audit",
            "Replay preselected single-edit trials from two local coders offline",
        ),
    ):
        audit = phases.add_parser(name, help=help_text)
        audit.add_argument("--cohort", type=Path, required=True)
        audit.add_argument("--directory", type=Path, required=True)
        audit.add_argument("--plan-sha256", required=True)
    native = phases.add_parser(
        "team-cpp-prepare",
        help="Reserve a seeded qualification on isolated Yaze headers",
    )
    native.add_argument("--exercise", required=True, choices=["coordinates", "routing"])
    native.add_argument("--created-by", required=True)
    utility = phases.add_parser(
        "team-utility-prepare",
        help="Test one real Yaze utility assignment on unmodified headers",
    )
    utility.add_argument(
        "--case", required=True, choices=["Y1", "Y2", "Y3", "Y4", "Y5", "Y6"]
    )
    utility.add_argument("--created-by", required=True)
    for phase in ("team-plan", "team-run"):
        batch = phases.add_parser(
            phase, help="Check or advance one reviewed team cohort"
        )
        batch.add_argument("--cohort", type=Path, required=True)
        batch.add_argument(
            "--through",
            choices=["locate", "repair", "recover", "review"],
            default="review",
        )
        if phase == "team-run":
            batch.add_argument("--plan-sha256", required=True)
            batch.add_argument("--confirm-mm-gpu", action="store_true", required=True)
            batch.add_argument(
                "--allow-sandbox-checks", action="store_true", required=True
            )
    phases.add_parser("team-build", help="Install the local C++ handoff checker")
    reserve = phases.add_parser("team-reserve", help="Reserve a team assignment")
    reserve.add_argument("--spec", type=Path, required=True)
    reserve.add_argument("--created-by", required=True)
    prep = phases.add_parser(
        "team-prepare", help="Verify and pin two independent failures"
    )
    prep.add_argument(
        "--explorer",
        choices=nav.EXPLORERS,
        help="Use the measured exploration view with protected retry feedback",
    )
    for command in (prep, utility):
        command.add_argument(
            "--lead",
            choices=s.SOLVERS,
            help="Pin a lead coder and a separate recovery coder",
        )
        command.add_argument(
            "--second-read",
            action="store_true",
            help="Let the locator reconsider a valid first pair using source excerpts (guided jobs)",
        )
    prep.add_argument(
        "--helper-menu",
        action="store_true",
        help="Include the full permitted-call menu in Python edit prompts (requires --lead)",
    )
    for name in ("spec", "regression", "audit", "probe"):
        prep.add_argument("--" + name, type=Path, required=True)
    for phase in ("team-step", "team-close"):
        cmd = phases.add_parser(phase)
        cmd.add_argument("--packet-sha256", required=True)
        cmd.add_argument("--after-sha256", required=True)
        if phase == "team-step":
            cmd.add_argument(
                "--stage",
                choices=["locate", "repair", "recover", "review"],
                required=True,
            )
            cmd.add_argument("--confirm-mm-gpu", action="store_true", required=True)
            cmd.add_argument(
                "--allow-sandbox-checks", action="store_true", required=True
            )
        else:
            cmd.add_argument("--hold", default="")
            cmd.add_argument(
                "--boundary",
                type=Path,
                help="Run a separate owner-authored pytest suite in the sandbox",
            )


def fields(**properties):
    return dict(
        type="object",
        properties=properties,
        required=list(properties),
        additionalProperties=False,
    )


READ = fields(read=dict(type="array", items={"type": "string"}, minItems=1, maxItems=4))
EDIT = fields(
    edits=dict(
        type="array",
        items=fields(id={"type": "string"}, expression={"type": "string"}),
        minItems=1,
        maxItems=3,
    )
)


def mask(base, failed):
    p.require(
        set(failed) <= set(base["failed"]) and len(set(failed)) == len(failed),
        "unrecognized original failure",
    )
    return sum(1 << i for i, name in enumerate(base["failed"]) if name in failed)


def check_result(result, base):
    failed = result["failed"]
    p.require(
        result["names"] == base["names"]
        and failed == sorted(set(failed))
        and set(failed) <= set(base["names"])
        and (result["status"], result["returncode"])
        == (("failed", 1) if failed else ("passed", 0)),
        "test collection or result drift",
    )


class Team:
    """Regenerate all prompts, diffs, test decisions and handoffs on every pickup."""

    def __init__(self, root, job, run, packet, spec, files, base):
        self.root, self.job, self.run, self.packet = root, job, run, packet
        self.spec, self.original, self.base = spec, files, base
        self.active = files
        self.failed = base["failed"]
        self.receipts = []
        self.tip = packet
        self.selected = []
        self.locked = []
        self.attempts = []
        self.check = None
        self.review = None
        self.provisional = []
        self.guided = spec.get("protocol_team") in (6, 7)
        self.protected = spec.get("protocol_team") in (4, 6)
        self.navigate = self.protected or spec.get("protocol_team") == 2
        # Existing guided packets predate the switches and used both prompts.
        self.second_read = self.guided and spec.get("second_read", True)
        self.helper_menu = self.guided and spec.get("helper_menu", True)

    def next(self):
        if self.guided:
            p.require(self.spec.get("lead") in s.SOLVERS, "missing lead")
            return team_gate.next_assignment(
                self.packet, self.receipts, self.spec["gate"], lead=self.spec["lead"]
            )
        return team_gate.next_assignment(self.packet, self.receipts, self.spec["gate"])

    def record(self, name, value):
        path = self.folder / name
        body = value if isinstance(value, str) else p.encode(value)
        if self.check:
            p.publish(path, body)
        else:
            p.require(
                path.resolve() == path and path.read_bytes() == body.encode(),
                "changed team artifact: " + name,
            )
        return p.sha(body)

    def proof(self, name, compute):
        result = compute() if self.check else p.read(self.folder / name)
        self.proofs[name] = self.record(name, result)
        return result

    def ask(self, prompt, schema):
        idx = str(len(self.calls) + 1)
        self.record("prompt-" + idx + ".txt", prompt)
        name = "reply-" + idx + ".json"
        if self.check:
            raw = s.send(
                self.actor,
                prompt,
                self.job,
                self.check,
                schema=schema,
                agent=TEAM_AGENT,
            )
        else:
            raw = p.read(self.folder / name)
        s.validate_response(raw, self.actor, prompt, schema)
        response = self.record(name, raw)
        if self.check:
            self.check()
        self.calls.append(
            dict(
                request=raw["request"],
                response=response,
                finish=raw["finish"],
                seconds=raw["seconds"],
                activated=raw["activated"],
            )
        )
        return raw

    def index(self):
        return s.functions(self.active, self.spec["sources"])

    def symbol(self, key):
        path, name, _ = self.index()[key]
        return path + ":" + name

    def reconsider(self, catalog, schema, evidence):
        if len(self.calls) != 1 or len(self.selected) != 2:
            return
        self.provisional = list(self.selected)
        prompt = nav.reconsider(catalog, self.selected, evidence)
        raw = self.ask(prompt, schema)
        try:
            obj = s.decode(raw["content"])
            ids = obj["read"]
            allowed = schema["properties"]["read"]["items"]["enum"]
            if (
                raw["finish"] == "stop"
                and set(obj) == {"read"}
                and isinstance(ids, list)
                and len(ids) == 2
                and all(isinstance(k, str) and k in allowed for k in ids)
                and ids[0] != ids[1]
            ):
                self.selected = ids
        except (TypeError, ValueError, KeyError, RecursionError):
            return

    def locate(self, recovery):
        funcs = self.index()
        exclude = set(self.locked)
        available = {k: v for k, v in funcs.items() if k not in exclude}
        if self.protected:
            body = nav.explore(
                self.spec["prompt"], funcs, self.spec["explorer"], exclude
            )
            if recovery:
                body = body.replace(
                    "Choose exactly two distinct numeric IDs",
                    "Choose one or two distinct numeric IDs",
                )
        elif self.navigate:
            body = nav.index(self.spec["prompt"], funcs, exclude)
        else:
            body = nav.initial(self.spec, self.active)
        if recovery:
            body += (
                "\nRemaining failure count: "
                + str(len(self.failed))
                + (
                    ". Reassess the index. Pick one or two still relevant IDs. "
                    if self.protected
                    else ". Reassess the index. Pick up to three still relevant IDs. "
                )
            )
            body += (
                "Never change retained functions "
                + str(self.locked)
                + ". Prior attempts (ID, outcome): "
                + str([(e["key"], e["action"]) for e in self.attempts])
            )
            if self.navigate:
                body += "\nStill failing: " + nav.symptoms(self.spec, self.failed)
                body += nav.alternatives(
                    funcs,
                    self.attempts,
                    self.locked,
                    self.spec["prompt"] + " " + nav.symptoms(self.spec, self.failed),
                )
        schema = READ
        if self.navigate:
            schema = fields(
                read=dict(
                    type="array",
                    items=dict(type="string", enum=list(available)),
                    minItems=1 if recovery else 2,
                    maxItems=min(
                        2 if self.protected else (3 if recovery else 4), len(available)
                    ),
                )
            )
        for retry in range(2 if not recovery else 1):
            prompt = body + (
                (
                    "\nReturn exactly two distinct IDs as strings."
                    if self.protected
                    else "\nUse two or three different numeric IDs as strings. No paths."
                )
                if retry
                else ""
            )
            raw = self.ask(prompt, schema)
            try:
                reply = s.decode(raw["content"])
                p.require(
                    raw["finish"] == "stop"
                    and isinstance(reply, dict)
                    and set(reply) == {"read"},
                    "invalid read",
                )
                values = reply["read"]
                p.require(
                    isinstance(values, list)
                    and all(isinstance(k, str) for k in values),
                    "invalid symbol IDs",
                )
                if self.navigate:
                    p.require(
                        all(k in available for k in values)
                        and len(values) <= schema["properties"]["read"]["maxItems"],
                        "unavailable ID",
                    )
                picked = s.selection(values, available, minimum=1 if recovery else 2)
            except (TypeError, ValueError, RecursionError):
                continue
            self.selected = picked
            if self.second_read and not recovery and not retry:
                evidence = nav.second_read(funcs, picked, self.spec["prompt"])
                self.reconsider(body, schema, evidence)
            return
        self.selected = []

    def edit(self, key):
        symbol = self.symbol(key)
        previous = [a for a in self.attempts if a["key"] == key]
        note = "Fix this function's part of the report. All previously retained changes are locked."
        if previous:
            last = previous[-1]
            note += " Last attempt " + last["action"] + ". " + last["hint"]
            if self.protected:
                note += (
                    " Prior expression IDs: " + ", ".join(last.get("sites", [])) + "."
                )
        if self.navigate:
            note += "\nOpen behaviors: " + nav.symptoms(self.spec, self.failed)
        body, refs, _ = s.context(
            self.spec["prompt"],
            self.active,
            self.spec["sources"],
            [key],
            note,
            focus=True,
        )
        body = body.rsplit("You already selected this function.", 1)[0] + (
            "Change expressions in this function only. Keep existing guards. No statements, helpers or imports. "
            "Use one edit unless two or three are essential. Output JSON with an edits array. "
            'Each member is {"id":"E<number>","expression":"one replacement Python expression"}. '
            "Omit return, indentation and assignment. Use single quotes inside Python.\nVerifier: "
            + note
        )
        if self.guided:
            body = body.replace(
                "No statements, helpers or imports.",
                "No statements, new definitions or imports.",
            )
        if self.helper_menu:
            hints = feedback.helper_hints(refs)
            p.require(len(body) + len(hints) + 1 <= s.LIMIT, "hints exceed budget")
            body += "\n" + hints
        schema = EDIT
        if self.navigate:
            links = nav.related(self.index(), key)
            if links and len(body) + len(links) + 2 <= s.LIMIT:
                body += "\n" + links
            schema = fields(
                edits=dict(
                    type="array",
                    items=fields(
                        id=dict(type="string", enum=list(refs)),
                        expression=dict(type="string"),
                    ),
                    minItems=1,
                    maxItems=3,
                )
            )
        raw = self.ask(body, schema)
        event = dict(
            key=key,
            symbol=symbol,
            action="rejected",
            hint="Use an exact E ID and one new expression.",
        )
        self.attempts.append(event)
        try:
            reply = s.decode(raw["content"])
            p.require(
                raw["finish"] == "stop"
                and isinstance(reply, dict)
                and set(reply) == {"edits"}
                and isinstance(reply["edits"], list)
                and all(
                    isinstance(m, dict)
                    and set(m) == {"id", "expression"}
                    and isinstance(m["id"], str)
                    and isinstance(m["expression"], str)
                    for m in reply["edits"]
                ),
                "invalid edit",
            )
            values = p.unique([(m["id"], m["expression"]) for m in reply["edits"]])
            if self.protected:
                event["sites"] = [k for k in values if k in refs][:3]
            candidate, changed_symbol = s.edits(self.active, refs, dict(edits=values))
            p.require(changed_symbol == symbol, "wrong function")
            changed, diff = s.delta(self.original, candidate)
            digest = p.sha(diff)
            if not diff or any(e.get("patch") == digest for e in self.attempts):
                event["hint"] = "Already tested. Choose a different expression."
                return
        except (
            ValueError,
            TypeError,
            KeyError,
            SyntaxError,
            RecursionError,
            subprocess.CalledProcessError,
        ) as error:
            if self.navigate:
                event["hint"] = (
                    feedback.rejection(
                        error, name_helper=self.spec.get("name_helper", False)
                    )
                    if self.protected
                    else nav.hint(error)
                )
            return
        idx = str(len(self.calls))
        event["patch"] = self.record("candidate-" + idx + ".diff", diff)
        result = self.proof(
            "candidate-" + idx + ".json",
            lambda: e.check_patch(
                self.root, self.original, self.spec, self.base, changed, diff
            ),
        )
        check_result(result, self.base)
        failed = result["failed"]
        if set(failed) < set(self.failed):
            if self.protected:
                concern = feedback.guard_candidate(self, candidate, idx)
                if concern:
                    event.update(
                        action="rolled_back", hint=concern, protected_failure=True
                    )
                    return
            self.active, self.failed = candidate, failed
            self.locked.append(key)
            event.update(action="retained", hint="Retained.")
        else:
            event.update(
                action="rolled_back",
                hint=f"No net progress. {len(set(failed) - set(self.failed))} previously passing checks broke.",
            )

            if self.protected:
                event["hint"] = feedback.failed_checks(result, self.failed, self.spec)

    def edit_queue(self, recovery):
        """Try the recovery coder's picks, then untried leads before retries."""
        prior = [k for k in self.selected if k not in self.locked]
        if recovery or not prior:
            self.locate(True)
        backups = []
        if recovery and self.guided and self.spec.get("recover_provisional") is True:
            seen = set(self.locked).union(a["key"] for a in self.attempts)
            backups = [k for k in self.provisional if k not in seen]
        order = dict.fromkeys(self.selected + backups + prior)
        return [k for k in order if k not in self.locked]

    def repair(self, recovery):
        queue = self.edit_queue(recovery)
        if not queue:
            return
        # Reserve one retry for a failed edit. Never send a locked function.
        while self.failed and queue and len(self.calls) < 4:
            key = queue.pop(0)
            if key in self.locked:
                continue
            try:
                _, refs, _ = s.context(
                    self.spec["prompt"],
                    self.active,
                    self.spec["sources"],
                    [key],
                    " "
                    * (
                        2450
                        if self.helper_menu
                        else 1300
                        if self.protected
                        else 950
                        if self.navigate
                        else 500
                    ),
                    focus=True,
                )
                if self.navigate and not refs:
                    continue
            except ValueError:
                continue
            self.edit(key)
            if key not in self.locked and sum(
                a["key"] == key for a in self.attempts
            ) < (3 if recovery else 2):
                queue.append(key)

        if not self.calls:
            self.locate(True)

    def audit(self):
        from .team_review import audit

        return audit(self)

    def stage(self, check=None):
        phase, self.actor = self.next()
        p.require(phase != "close", "already reviewed")
        self.check = check
        marker = self.run / (phase + ".start")
        p.require(
            marker.resolve() == marker and marker.read_text() == self.tip,
            "changed dispatch reservation",
        )
        self.folder = self.run / phase
        self.calls = []
        self.proofs = {}
        start = len(self.attempts)
        before = mask(self.base, self.failed)
        if check:
            self.folder.mkdir(mode=0o700)
        dispatch = dict(
            job=self.job.id,
            packet=self.packet,
            parent=self.tip,
            stage=phase,
            actor=self.actor,
        )
        self.record("dispatch.json", dispatch)
        if phase == "locate":
            self.locate(False)
        elif phase in ("repair", "recover"):
            self.repair(phase == "recover")
        else:
            self.review = self.audit()
        changed, diff = s.delta(self.original, self.active)
        patch = self.record("proposal.diff", diff) if changed else None
        if not changed:
            p.require(not (self.folder / "proposal.diff").exists(), "unexpected patch")
        receipt = dict(
            **dispatch,
            before=before,
            after=mask(self.base, self.failed),
            calls=self.calls,
            proofs=self.proofs,
            attempts=self.attempts[start:],
            selection=self.selected,
            symbols=[self.symbol(k) for k in self.selected],
            locked=list(self.locked),
            remaining=self.failed,
            patch=patch,
            review=self.review,
        )
        if self.guided and phase == "locate":
            receipt["provisional"] = self.provisional
        self.receipts.append(receipt)
        next_stage, next_actor = self.next()
        if check:
            check()
        p.require(
            len(list(self.folder.glob("reply-*.json"))) == len(self.calls),
            "unexpected model replies",
        )
        self.tip = self.record("receipt.json", receipt)
        return dict(
            stage=phase,
            actor=self.actor,
            next_stage=next_stage,
            next_actor=next_actor,
            digest=self.tip,
            remaining=len(self.failed),
            requests=len(self.calls),
            review=self.review,
            patch=patch,
        )

    def replay(self):
        while True:
            stage, _ = self.next()
            if stage == "close" or not (self.run / stage / "receipt.json").is_file():
                completed = {r["stage"] for r in self.receipts}
                for name in {"locate", "repair", "recover", "review"} - completed:
                    p.require(
                        not (self.run / name).exists()
                        and not (self.run / (name + ".start")).exists(),
                        "unexpected or incomplete stage",
                    )
                return stage
            self.stage()


def finish(team, summary, failed=False):
    root, job, run = team.root, team.job, team.run
    p.require(
        p.owner(root, job.id, agent=TEAM_AGENT).updated_at == job.updated_at,
        "changed job",
    )
    ctx = p.project_context(root)
    p.publish(run / "outcome.json", p.encode(summary))
    p.AgentJobQueue(ctx).move(
        job.id,
        "failed" if failed else "done",
        result=json.dumps(summary, sort_keys=True),
    )
    p.WorkClaimStore(ctx).release("agent_job", job.id, agent=TEAM_AGENT)
    return summary


def schedule_rows(cohort):
    p.require(
        isinstance(cohort, list)
        and 1 <= len(cohort) <= 100
        and all(
            isinstance(row, dict)
            and set(row) == {"id", "project", "team"}
            and all(isinstance(value, str) and value.strip() for value in row.values())
            for row in cohort
        )
        and all(len({row[k] for row in cohort}) == len(cohort) for k in ("id", "team")),
        "invalid or duplicate team assignment",
    )


def pickup(root, job, run, packet):
    if job.scope == TEAM_SCOPE:

        def check():
            return s.pinned(root, job, run, packet, agent=TEAM_AGENT, scope=TEAM_SCOPE)

        return Team(root, job, run, packet, *check()), check
    from . import team_cpp

    p.require(job.scope == team_cpp.SCOPE, "wrong team job")

    def check_cpp():
        return team_cpp.pinned(root, job, run, packet)

    return team_cpp.NativeTeam(root, job, run, packet, *check_cpp()), check_cpp


def schedule(args):
    """One preflight across the cohort. Recheck each pickup before dispatch."""
    import argparse
    import sys

    p.require(args.job is None, "supply a cohort, not a job")
    entries = p.read(args.cohort)
    schedule_rows(entries)
    plan = []
    seen = set()
    for row in entries:
        root = Path(row["project"]).resolve(strict=True)
        job = p.owner(root, row["team"], agent=TEAM_AGENT)
        run = p.STATE / job.id
        p.require(run.resolve() == run, "wrong team directory")
        manifest = p.read(run / "manifest.json")
        key = (str(root), manifest["initial"])
        p.require(key not in seen, "repeated team task")
        seen.add(key)
        packet = p.sha(p.encode(manifest))
        team, _ = pickup(root, job, run, packet)
        stage = team.replay()
        plan.append(
            dict(
                row,
                project=str(root),
                packet=packet,
                after=team.tip,
                next_stage=stage,
                remaining=len(team.failed),
                head=team.spec["head"],
            )
        )
    digest = p.sha(p.encode(dict(rows=plan, through=args.through)))
    if args.phase == "team-plan":
        return dict(rows=plan, through=args.through, digest=digest)
    p.require(
        args.plan_sha256 == digest
        and args.confirm_mm_gpu
        and args.allow_sandbox_checks,
        "team plan changed or not authorized",
    )
    history = []
    for stage in ("locate", "repair", "recover", "review"):
        for row in plan:
            if row["next_stage"] != stage:
                continue
            print(f"{row['id']} {stage} starting", file=sys.stderr, flush=True)
            step = execute(
                argparse.Namespace(
                    phase="team-step",
                    stage=stage,
                    project=Path(row["project"]),
                    job=row["team"],
                    packet_sha256=row["packet"],
                    after_sha256=row["after"],
                    confirm_mm_gpu=True,
                    allow_sandbox_checks=True,
                )
            )
            history.append(dict(step, id=row["id"]))
            row.update(
                after=step["digest"],
                remaining=step["remaining"],
                next_stage=step["next_stage"],
            )
            print(
                f"{row['id']} {stage} finished. {step['remaining']} open. Next {step['next_stage']}.",
                file=sys.stderr,
                flush=True,
            )
        if stage == args.through:
            break
    return dict(plan_sha256=digest, steps=history, rows=plan)


def execute(args):
    from .repair_job import reserve
    from .team_review import probe_shape

    if args.phase in ("team-exploration-audit", "team-lead-audit"):
        if args.phase == "team-lead-audit":
            from .team_lead import audit
        else:
            from .team_benchmark import audit

        p.require(args.job is None, "supply a cohort")
        return audit(p.read(args.cohort), args.directory, args.plan_sha256)
    if args.phase in ("team-plan", "team-run"):
        return schedule(args)
    if args.phase == "team-build":
        p.require(args.job is None, "unexpected job")
        return team_gate.build()
    root = args.project.resolve(strict=True)
    if args.phase == "team-utility-prepare":
        from . import team_tasks

        p.require(args.job is None, "unexpected job")
        return team_tasks.prepare(
            root,
            args.case,
            args.created_by,
            lead=getattr(args, "lead", None),
            second_read=getattr(args, "second_read", False),
        )
    if args.phase == "team-cpp-prepare":
        from . import team_cpp

        p.require(args.job is None, "unexpected job")
        return team_cpp.prepare(root, args.exercise, args.created_by)
    if args.phase == "team-reserve":
        p.require(args.job is None, "unexpected job")
        return reserve(root, args.spec, args.created_by, team=True)
    p.require(args.job, "team job required")
    job = p.owner(root, args.job, agent=TEAM_AGENT)
    run = p.STATE / job.id
    p.require(run.resolve() == run, "wrong team directory")
    if args.phase == "team-prepare":
        p.require(job.scope == TEAM_SCOPE, "wrong team assignment")
        raw = p.read(args.spec)
        p.require(
            len(set(raw["fails"])) == len(raw["fails"]) == 2,
            "two independent failures required",
        )
        probe_shape(raw["probe_seed"])
        extra = dict(
            gate=team_gate.installed(), protocol_team=2, feedback=nav.feedback(raw)
        )
        if getattr(args, "explorer", None):
            p.require(
                extra["feedback"] and args.explorer in nav.EXPLORERS,
                "need a measured view and two symptoms",
            )
            extra.update(protocol_team=4, explorer=args.explorer)
        lead = getattr(args, "lead", None)
        second_read = getattr(args, "second_read", False)
        helper_menu = getattr(args, "helper_menu", False)
        p.require(
            lead or not (second_read or helper_menu), "prompt options require --lead"
        )
        if lead:
            p.require(
                extra["feedback"] and lead in s.SOLVERS,
                "two symptoms and a valid lead required",
            )
            extra.update(
                protocol_team=6,
                name_helper=True,
                recover_provisional=True,
                lead=lead,
                second_read=second_read,
                helper_menu=helper_menu,
                explorer=extra.get("explorer", "signatures"),
            )
        return s.prepare(
            args,
            root,
            job,
            run,
            scope=TEAM_SCOPE,
            raw=raw,
            extra=extra,
        )

    team, check = pickup(root, job, run, args.packet_sha256)
    stage = team.replay()
    p.require(team.tip == args.after_sha256, "stale handoff")
    if args.phase == "team-close":
        from .team_scorecard import boundary_review, outcome

        p.require(stage == "close", "incomplete handoff")
        check()
        suite = getattr(args, "boundary", None)
        if team.spec.get("protocol_team") == 6:
            p.require(
                suite is not None,
                "guided Python runs require independent boundary tests",
            )
        boundary = boundary_review(team, tests=suite.read_text()) if suite else None
        return finish(team, outcome(team, args.hold.strip(), boundary))
    p.require(
        args.stage == stage and args.confirm_mm_gpu and args.allow_sandbox_checks,
        "wrong phase or missing authorization",
    )
    # Atomic phase reservation precedes any inference. A second worker cannot
    # take over an uncertain request even after the lease has expired.
    p.publish(run / (stage + ".start"), team.tip)
    try:
        return team.stage(check)
    except (Exception, KeyboardInterrupt) as exc:
        finish(
            team,
            dict(
                job=job.id,
                packet=team.packet,
                stage=stage,
                error=type(exc).__name__,
                status="interrupted",
                applied=False,
            ),
            failed=True,
        )
        raise
