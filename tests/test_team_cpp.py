"""Full native queue, repair, independent checks and offline replay with scripted actors."""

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
)


@pytest.mark.skipif(
    sys.platform != "darwin" or not native.YAZE.is_dir(),
    reason="Mac header qualification",
)
def test_native_queue_and_offline_replay(tmp_path, monkeypatch):
    root = tmp_path.resolve() / "fixture"
    (root / ".context/items").mkdir(parents=True)
    for path in native.BLOBS:
        target = root / path
        target.parent.mkdir(exist_ok=True, parents=True)
        target.write_text(native._blob(path))
    p.git(root, "init", "-q")
    p.git(root, "add", *native.BLOBS)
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
    monkeypatch.setattr(team_gate, "TOOLS", tmp_path.resolve() / "tools")
    monkeypatch.setattr(p, "STATE", tmp_path.resolve() / "state")
    team_gate.build()
    args = Namespace(
        phase="team-cpp-prepare",
        exercise="coordinates",
        job=None,
        created_by="fixture",
        project=root,
        hold="",
        allow_sandbox_checks=True,
        confirm_mm_gpu=True,
    )
    result = t.execute(args)
    args.job = result["job"]
    args.packet_sha256 = args.after_sha256 = result["packet"]
    run = p.STATE / args.job
    spec = p.read(run / "manifest.json")["spec"]
    ids = {site["name"]: k for k, site in spec["symbols"].items()}
    x, y = ids["PotItemPixelX"], ids["PotItemPixelY"]
    replies = iter(
        [
            ("devstral", dict(read=[x, y])),
            ("gemma12", dict(expression="((word >> 1) & 63) * 8")),
            ("gemma12", dict(expression="throw;")),
            ("gemma12", dict(expression="word")),
            ("devstral", dict(read=[y])),
            ("devstral", dict(expression="((word >> 7) & 63) * 8")),
            ("granite", dict(inputs=[0, 1, 2, 511, 512, 32768, 65535])),
        ]
    )

    def send(profile, body, job, check, *, schema, agent):
        check()
        expected, reply = next(replies)
        assert profile == expected and agent == t.TEAM_AGENT
        if reply == {"read": [y]}:
            assert "PotItemPixelX" not in body
        gpu = dict(cap_w=400, temp_c=34, free_mib=12000)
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
    for stage, remaining in [
        ("locate", 2),
        ("repair", 1),
        ("recover", 0),
        ("review", 0),
    ]:
        args.stage = stage
        step = t.execute(args)
        assert step["remaining"] == remaining
        args.after_sha256 = step["digest"]
    assert step["review"]["comparisons"] == 458752
    args.phase = "team-close"
    assert t.execute(args)["status"] == "verified"
    cohort = [dict(id="Y1", team=args.job, project=str(root))]

    def unexpected(*a, **kw):
        pytest.fail("live work during offline replay")

    monkeypatch.setattr(native, "verify", unexpected)
    monkeypatch.setattr(native, "catalog", unexpected)
    monkeypatch.setattr(s, "send", unexpected)
    assert score.scorecard(cohort)["qualification"] == "seeded-cpp-headers"
    (run / "review/inputs.json").write_text("[]")
    with pytest.raises(ValueError, match="changed team artifact"):
        score.scorecard(cohort)
