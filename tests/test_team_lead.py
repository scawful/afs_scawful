"""Offline audit must fail closed before dispatching, even with malformed inputs."""

from types import SimpleNamespace

import pytest

from afs_scawful import local_patch as p, syntax_repair as s, team_lead as lead


def test_unique_repairs_are_counted_once():
    def success(name):
        return dict(
            case="A5",
            removed=[name],
            event={"hint": "Retained."},
            action="retained",
            seconds=1.0,
        )

    repeated = [success("first"), success("first")]
    assert lead._summarize(repeated)["fixed"] == 1
    assert lead._summarize(repeated)["pairs"] == 0
    assert lead._summarize([success("first"), success("second")])["pairs"] == 1


def test_rejects_wrong_digest_without_reading_jobs(tmp_path, monkeypatch):
    monkeypatch.setattr(
        lead, "restore", lambda _: pytest.fail("read an untrusted record")
    )
    (tmp_path / "plan.json").write_text("{}")
    with pytest.raises(ValueError, match="evidence mismatch"):
        lead.audit([dict(id="A1", team="t", project="p")], tmp_path, p.sha("moved"))


def test_lead_dispatch_pin_before_reply(tmp_path):
    run = tmp_path.resolve() / "devstral-A4-1-guided"
    run.mkdir()
    (run / "dispatch").write_text("another plan")
    record = dict(case="A4", slot=1, mode="guided", profile="devstral")
    with pytest.raises(ValueError, match="wrong benchmark dispatch"):
        lead._replay(tmp_path.resolve(), p.sha("plan"), None, record)


@pytest.mark.parametrize("bad", ["repeat", "omit", "swap", "unknown"])
def test_pairing_requires_identical_sites(tmp_path, monkeypatch, bad):
    source = SimpleNamespace(
        spec={"protocol_team": 4}, packet="pin", index=lambda: {"1": None, "2": None}
    )
    monkeypatch.setattr(lead, "restore", lambda item: (source, {}))
    monkeypatch.setattr(lead, "_replay", lambda *args: None)
    records = [
        dict(case="A5", slot=i, profile=a, mode=m, id=str(i), packet="pin")
        for i in (1, 2)
        for a, m in [
            ("devstral", "guided"),
            ("devstral", "plain"),
            ("gemma12", "guided"),
        ]
    ]
    if bad == "repeat":
        records.append(records[-1])
    if bad == "omit":
        records.pop()
    if bad == "swap":
        records[-1]["id"] = "1"
    if bad == "unknown":
        records[-1]["profile"] = "other"
    plan = p.encode(dict(models=s.MODELS, records=records))
    (tmp_path / "plan.json").write_text(plan)
    with pytest.raises(ValueError, match="lead (trial|comparison|selection)"):
        lead.audit([dict(id="A5", team="t", project="p")], tmp_path, p.sha(plan))


def test_retry_hint_only_exposes_safe_callee():
    import ast
    from afs_scawful import team_feedback as feedback

    for expr, visible in [
        ("math.isnan('private-input')", "isnan"),
        ("run('private-input')", "run"),
        ("f['private-input']()", None),
        ("a" * 64 + "()", None),
    ]:
        with pytest.raises(s.UnsupportedCall) as exc:
            s.guard(
                ast.parse("value", mode="eval").body, ast.parse(expr, mode="eval").body
            )
        original = feedback.rejection(exc.value)
        targeted = feedback.rejection(exc.value, name_helper=True)
        assert "private-input" not in targeted
        assert str(exc.value) == "new helper call"
        if visible:
            assert visible in targeted and visible not in original
        else:
            assert original == targeted
