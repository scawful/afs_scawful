"""Bounded retries for a pinned, reviewed packet. Only a reviewer can close a pass."""

from __future__ import annotations

import ast
import json
from argparse import Namespace

from afs import leases

from . import local_patch as p

# Added calls are restricted before any automatic pytest execution. The sandbox
# remains necessary even for edits which pass these structural checks.
_FUNCTIONS = set(
    """
abs all any bool bytes chr dict enumerate float frozenset int isinstance issubclass
len list map max min next ord range repr reversed round set sorted str sum tuple type zip
ValueError TypeError KeyError RuntimeError
""".split()
)
_METHODS = set(
    """
append add get items values keys pop copy update sort startswith endswith strip lstrip rstrip split rsplit
splitlines replace casefold upper lower join partition removeprefix removesuffix match
fullmatch search sub find findall group groups loads dumps isdigit isdecimal isspace
isoformat fromisoformat astimezone strftime strptime timestamp total_seconds
is_file is_dir exists expanduser resolve as_posix relative_to is_absolute
""".split()
)


def screen(source, path, plan, content, *, index=None):
    changed, _ = p.edit(source, path, plan["lines"], content, index=index)
    edit = json.loads(content)
    lines = source.splitlines()
    if index is None:
        index = lines.index(edit["old"])
    new = edit["new"].splitlines()
    if any(line.rstrip() != line for line in new):
        raise p.RejectedEdit("Remove trailing whitespace on all replacement lines.")
    if (
        index + 2 < len(lines)
        and lines[index + 1].lstrip().startswith("if ")
        and new[-1].lstrip().startswith("raise ")
        and new[-1] == lines[index + 2]
    ):
        raise p.RejectedEdit(
            "The next guard already raises this error. Change the value reaching it instead of duplicating the guard."
        )
    if (index and new[0].strip() and new[0] == lines[index - 1]) or (
        index + 1 < len(lines) and new[-1].strip() and new[-1] == lines[index + 1]
    ):
        raise p.RejectedEdit(
            "Do not duplicate an adjacent original statement. It is already present."
        )
    original = ast.parse(source)
    proposed = ast.parse(changed)
    if ast.dump(original) == ast.dump(proposed):
        raise p.RejectedEdit("The proposal made no behavioral change.")
    calls = {
        ast.dump(node)
        for node in ast.walk(original)
        if isinstance(node, ast.Call) and node.lineno <= index + 1 <= node.end_lineno
    }
    # Allow the project's own exception constructors in a raise statement.
    known_errors = {
        stmt.exc.func.id
        for stmt in ast.walk(original)
        if isinstance(stmt, ast.Raise)
        and isinstance(stmt.exc, ast.Call)
        and isinstance(stmt.exc.func, ast.Name)
        and stmt.exc.func.id.endswith("Error")
    }
    raises = {stmt.exc for stmt in ast.walk(proposed) if isinstance(stmt, ast.Raise)}
    for node in ast.walk(proposed):
        if not index < getattr(node, "lineno", 0) <= index + len(new):
            continue
        if isinstance(
            node,
            (
                ast.Import,
                ast.ImportFrom,
                ast.Global,
                ast.Nonlocal,
                ast.ClassDef,
                ast.FunctionDef,
                ast.AsyncFunctionDef,
                ast.While,
                ast.With,
                ast.AsyncWith,
                ast.Try,
                ast.TryStar,
                ast.Delete,
                ast.Await,
                ast.Yield,
                ast.YieldFrom,
            ),
        ):
            raise p.RejectedEdit(
                "Use a local expression or guard without imports, definitions or control wrappers."
            )
        if isinstance(node, ast.Attribute) and node.attr.startswith("__"):
            raise p.RejectedEdit("Avoid accessing special object attributes.")
        if isinstance(node, ast.Call) and ast.dump(node) not in calls:
            f = node.func
            if not (
                (isinstance(f, ast.Name) and f.id in _FUNCTIONS)
                or (node in raises and isinstance(f, ast.Name) and f.id in known_errors)
                or (isinstance(f, ast.Attribute) and f.attr in _METHODS)
            ):
                raise p.RejectedEdit(
                    "Avoid introducing new helper calls. Use built-in value operations."
                )
    return p.sha(changed)


def feedback(original, raw, reason):
    # Only model output and a fixed diagnostic are allowed back to MM. Never
    # serialize exceptions, assertion text, test names, stdout or local paths.
    previous = ""
    try:
        data = json.loads(raw["content"], object_pairs_hook=p.unique)
        if isinstance(data, dict) and isinstance(data.get("new"), str):
            previous = data["new"]
    except (ValueError, TypeError, RecursionError):
        pass
    return (
        original
        + "\nIndependent verification rejected your last edit. "
        + reason
        + "\nRevise the ORIGINAL line. Keep neighboring lines unchanged. "
        "Return a minimal correction."
        + (
            " Prior replacement as quoted data: "
            + json.dumps(previous[:1600], ensure_ascii=True)
            if previous
            else ""
        )
    )


def next_attempt(root, initial, parent, run, pinned, names, reason, raw):
    context = p.project_context(root)
    queue = p.AgentJobQueue(context)
    claims = p.WorkClaimStore(context)
    prompt = feedback(initial.prompt, raw, reason)
    child = queue.create(
        initial.title,
        prompt,
        priority=initial.priority,
        created_by=initial.created_by,
        scope=initial.scope,
        expected_output=initial.expected_output,
    )
    claims.claim_work(p.AGENT, "agent_job", child.id, lease_seconds=3600)
    try:
        child = queue.claim(child.id, p.AGENT)
    except Exception:
        claims.release("agent_job", child.id, agent=p.AGENT)
        raise
    target = p.STATE / child.id
    try:
        p.require(
            target.resolve() == target and not target.exists(),
            "invalid retry directory",
        )
        plan = pinned["plan"]
        args = Namespace(**plan, regression=run / "regression.py")
        p.require(
            p.sha(args.regression.read_text()) == pinned["files"][p.REGRESSION],
            "regression changed",
        )
        manifest, _, _ = p.snapshot(root, child, plan, args.regression.read_text())
        for key in ("checkout", "head", "context", "source", "plan", "files", "agent"):
            p.require(pinned[key] == manifest[key], "retry input drift")
        packet = p.prepare(args, root, child, target)
        p.require(
            packet["packet_sha256"] == p.sha(p.encode(manifest))
            and p.read(target / "baseline.json")["names"] == names,
            "retry baseline changed",
        )
        p.publish(
            target / "parent.json", p.encode(dict(first=initial.id, previous=parent.id))
        )
        return child, target, packet["packet_sha256"]
    except Exception:
        queue.move(
            child.id, "failed", result="Retry preparation stopped before dispatch."
        )
        claims.release("agent_job", child.id, agent=p.AGENT)
        raise


def dispatch(root, job, run, packet):
    path = leases.lease_path("mm-gpu")
    try:
        lock = leases.acquire(
            path, owner=p.AGENT, task="AFS proposal " + job.id, wait_seconds=12
        )
    except leases.LeaseBusy as exc:
        raise ValueError("MM GPU lease busy. No request sent.") from exc
    try:
        p.owner(root, job.id)
        return p.propose(Namespace(packet_sha256=packet), root, job, run)
    finally:
        leases.release(path, token=lock["token"])


def run_loop(args, root, job, run):
    p.require(
        args.confirm_mm_gpu
        and args.allow_sandbox_checks
        and 1 <= args.max_attempts <= 4,
        "explicit bounded sandbox and GPU authorization required",
    )
    pinned, _, _ = p.refresh(root, job, run)
    packet = args.packet_sha256
    p.require(packet == p.sha(p.encode(pinned)), "wrong packet digest")
    p.require(
        not (run / "parent.json").exists() and not (run / "dispatch.json").exists(),
        "cannot restart an existing attempt",
    )
    initial = job
    origin = run
    baseline = p.read(run / "baseline.json")
    p.check_baseline(baseline, pinned["plan"]["fails"])
    jobs = []
    seen = set()
    result = dict(
        first=job.id,
        project=str(root),
        jobs=jobs,
        applied=False,
        max_attempts=args.max_attempts,
    )
    for number in range(1, args.max_attempts + 1):
        jobs.append(job.id)
        p.require(
            p.sha(p.encode(p.refresh(root, p.owner(root, job.id), run)[0])) == packet,
            "packet drift",
        )
        try:
            proposed = dispatch(root, job, run, packet)
            manifest, _, files = p.refresh(root, p.owner(root, job.id), run)
            raw = p.read(run / "response.json")
            fingerprint = screen(
                files[job.scope], job.scope, manifest["plan"], raw["content"]
            )
            if fingerprint in seen:
                raise p.RejectedEdit("Repeated a rejected patch. Change the logic.")
            seen.add(fingerprint)
            audit = Namespace(
                packet_sha256=packet,
                reviewed_sha256=proposed["patch_sha256"],
                close=False,
            )
            receipt = p.verify(audit, root, job, run, screen_only=True)
            result.update(
                status="needs_review",
                job=job.id,
                packet_sha256=packet,
                patch_sha256=proposed["patch_sha256"],
                patch=proposed["patch"],
                passed=receipt["passed"],
                verification=receipt["verification"],
            )
            break
        except p.RejectedEdit as exc:
            reason = str(exc)
            current = p.owner(root, job.id)
            p.require(
                p.sha(p.encode(p.refresh(root, current, run)[0])) == packet,
                "packet changed before retry",
            )
            raw = p.read(run / "response.json")
            p.require(
                (raw["host"], raw["profile"], raw["model_key"])
                == ("medical-mechanica", p.PROFILE, p.MODEL),
                "wrong worker",
            )
            p.publish(
                run / "feedback.json",
                p.encode(dict(reason=reason, attempt=number, first=initial.id)),
            )
            ctx = p.project_context(root)
            p.AgentJobQueue(ctx).move(job.id, "failed", result=reason)
            p.WorkClaimStore(ctx).release("agent_job", job.id, agent=p.AGENT)
            if number == args.max_attempts:
                result.update(status="exhausted", reason=reason)
                break
            job, run, packet = next_attempt(
                root, initial, job, run, pinned, baseline["names"], reason, raw
            )
    p.publish(origin / "loop.json", p.encode(result))
    return result
