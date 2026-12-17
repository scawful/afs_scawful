"""Model-safe verifier feedback. No raw test names, assertions or tracebacks."""

from __future__ import annotations

import ast
import re

from . import (
    local_patch as p,
    repair_review as r,
    syntax_repair as s,
    team_navigation as nav,
)

# Classify known exceptions locally. The payload after the colon may contain private data.
_ERRORS = {
    "TypeError": "Unexpected type or argument shape. Check the guard before conversion.",
    "ValueError": "Conversion rejected an input. Check accepted formats and bounds.",
    "IndexError": "Index outside the valid range. Check empty and end cases.",
    "KeyError": "A field was absent. Handle missing values before lookup.",
    "AttributeError": "An operation was applied to an incompatible value. Check type and order.",
    "NameError": "Unknown name. Use an existing local or parameter.",
    "ZeroDivisionError": "Guard zero before division.",
    "OverflowError": "An intermediate value exceeded its range.",
}


def rejection(error, *, name_helper=False):
    if name_helper and isinstance(error, s.UnsupportedCall) and error.name:
        return (
            f"New helper call blocked: {error.name}. Do not retry that call. "
            "Use a permitted operation on existing values, or keep the original call unchanged."
        )
    if isinstance(error, SyntaxError):
        return nav.hint(error)
    return {
        "one expression required": "Use one printable line of at most 700 characters.",
        "expression changed surrounding syntax": "Parenthesize the replacement to preserve surrounding precedence.",
        "no change or oversized": "Change the expression itself. Formatting alone has no effect. Keep it small.",
        "new helper call": "New helper call blocked. Keep existing calls intact or use simple operators and guards.",
        "invalid edit": "Provide just the requested edits array. No prose or markdown.",
    }.get(str(error), nav.hint(error))


def failed_checks(result, previous, spec):
    new = set(result["failed"]) - set(previous)
    remaining = [f for f in result["failed"] if f in previous]
    details = nav.symptoms(spec, remaining)
    errors = set(re.findall(r"(?m)^E\s+([A-Za-z]+Error):", result.get("output", "")))
    reason = next((hint for name, hint in _ERRORS.items() if name in errors), "")
    if new:
        status = f"Broke {len(new)} passing checks. Keep earlier valid behavior. Narrow the change."
    else:
        status = "No failure removed. Revisit the condition or the selected expression."
    return " ".join(part for part in (status, reason, details) if part)[:490]


def guard_candidate(team, candidate, index):
    """A promising edit must preserve the trusted audit and original seed before lock."""
    seed = p.read(team.run / "seed.json")
    controls = team.proof(
        "preserve-" + index + ".json",
        lambda: r.controls(
            team.root, candidate, s.read_inputs(team.run), [team.spec["probe_seed"]]
        ),
    )
    r.validate_controls(controls, 1)
    p.require(controls["names"] == seed["names"], "preservation collection changed")
    if controls["failed"]:
        return "A protected behavior failed. Keep unrelated branches and original guard conditions intact."
    if controls["values"] != seed["values"]:
        return "A valid input produced a different result. Narrow the change to the reported boundary."
    return ""


def helper_hints(refs):
    """Describe the same guard that will validate these expression replacements."""
    allowed, methods = s.permitted_calls()
    keep = {}
    for key, ref in refs.items():
        names = set()
        for node in ast.walk(ref.node):
            if isinstance(node, ast.Call):
                target = node.func
                if isinstance(target, ast.Name) and target.id not in allowed:
                    names.add(target.id)
                if isinstance(target, ast.Attribute) and target.attr not in methods:
                    names.add("." + target.attr)
        if names:
            keep[key] = ",".join(sorted(names))
    text = (
        "New calls are restricted. Functions: "
        + " ".join(sorted(allowed))
        + ". Methods on existing values: "
        + " ".join(sorted(methods))
        + ". Use only available names. Keep other calls unchanged at their original site."
    )
    # Never interpolate argument values, raw errors or hidden tests here.
    for key, names in keep.items():
        line = f" {key} preserve: {names}."
        if len(text) + len(line) <= 1080:
            text += line
    return text
