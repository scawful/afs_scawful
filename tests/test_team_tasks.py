"""Real-source utility queue with scripted completions and offline replay."""

from argparse import Namespace
import json
import sys

import pytest

from afs_scawful import (
    local_patch as p,
    syntax_repair as s,
    team_native as native,
    team_gate,
    team_repair as t,
    team_scorecard as score,
    team_tasks as tasks,
    team_utility as utility,
)


def test_native_hint_rejects_raw_compiler_output():
    result = dict(
        hints={
            "first": "Negative grid inputs still fail.",
            "second": "x.cc:3: /private/path\nstack",
        }
    )
    assert (
        tasks.diagnostics(result, ["first", "second"])
        == "Negative grid inputs still fail."
    )
    assert "/private" not in tasks.diagnostics(result, ["second"])


@pytest.mark.skipif(
    sys.platform != "darwin" or not native.YAZE.is_dir(),
    reason="requires Yaze and Mac toolchain",
)
@pytest.mark.parametrize(
    "lead,second_read", [(None, False), ("gemma12", False), ("gemma12", True)]
)
def test_utility_queue_uses_current_source(tmp_path, monkeypatch, lead, second_read):
    root = tmp_path.resolve() / "fixture"
    (root / ".context/items").mkdir(parents=True)
    for name in utility.BLOBS:
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(utility._blob(name))
    p.git(root, "init", "-q")
    p.git(root, "add", *utility.BLOBS)
    p.git(
        root,
        "-c",
        "user.name=Fixture",
        "-c",
        "user.email=fixture@example.invalid",
        "-c",
        "commit.gpgSign=false",
        "commit",
        "-qm",
        "fixture",
    )
    monkeypatch.setattr(native, "YAZE", root)
    monkeypatch.setattr(p, "STATE", tmp_path.resolve() / "state")
    monkeypatch.setattr(team_gate, "TOOLS", tmp_path.resolve() / "tools")
    team_gate.build()
    args = Namespace(
        phase="team-utility-prepare",
        case="Y2",
        lead=lead,
        second_read=second_read,
        job=None,
        created_by="fixture",
        project=root,
        hold="",
        allow_sandbox_checks=True,
        confirm_mm_gpu=True,
    )
    result = t.execute(args)
    assert result["seeded"] is False and result["failures"] == 2
    args.job = result["job"]
    args.packet_sha256 = args.after_sha256 = result["packet"]
    run = p.STATE / args.job
    spec = p.read(run / "manifest.json")["spec"]
    if lead:
        assert spec["second_read"] is second_read
    ids = {site["name"]: k for k, site in spec["symbols"].items()}
    first, second = [ids[name] for name in utility.CASES["Y2"]["fails"]]
    selection = ("devstral", dict(read=[first, second]))
    replies = iter(
        [selection] * (2 if second_read else 1)
        + [
            ("gemma12", dict(expression="1 + (action_count - 1) / column_count")),
            ("gemma12", dict(expression="1 + (item_count - 1) / columns")),
            ("granite", dict(inputs=[0, 1, 2, 31, 32, 33, 2147483647])),
        ]
    )

    def send(profile, body, job, check, *, schema, agent):
        check()
        actor, reply = next(replies)
        assert profile == actor and agent == t.TEAM_AGENT
        if profile == "granite":
            assert "2147483647" in body and "65535" not in body
        gpu = dict(cap_w=400, temp_c=37, free_mib=12000)
        return dict(
            profile=profile,
            model=s.MODELS[profile],
            host="medical-mechanica",
            finish="stop",
            activated=False,
            request=p.sha(p.encode(s.request(profile, body, schema))),
            before=gpu,
            after=gpu,
            content=json.dumps(reply),
            seconds=1,
        )

    monkeypatch.setattr(s, "send", send)
    args.phase = "team-step"
    args.stage = "locate"
    # Mutating the snapshot must block pickup before the first dispatch.
    path = root / utility.ACTIONS
    original = path.read_bytes()
    path.write_bytes(original + b"\n")
    with pytest.raises(ValueError, match="dirty or linked"):
        t.execute(args)
    assert not (run / "locate.start").exists()
    path.write_bytes(original)
    for phase in ("locate", "repair", "review"):
        args.stage = phase
        receipt = t.execute(args)
        args.after_sha256 = receipt["digest"]
    assert (
        receipt["review"]["seeded"] is False
        and not receipt["review"]["probe_mismatches"]
    )
    args.phase = "team-close"
    assert t.execute(args)["status"] == "verified"

    def unexpected(*args, **kw):
        pytest.fail("offline replay tried to rebuild or send a model request")

    monkeypatch.setattr(utility, "verify", unexpected)
    monkeypatch.setattr(utility, "catalog", unexpected)
    monkeypatch.setattr(s, "send", unexpected)
    cohort = [dict(id="Y2", project=str(root), team=args.job)]
    result = score.scorecard(cohort)
    assert result["totals"]["verified"] == 1 and "qualification" not in result
    if lead:
        assert result["rows"][0]["second_read"] is second_read
    assert path.read_bytes() == original
