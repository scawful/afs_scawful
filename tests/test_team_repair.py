"""Exercise the compiled handoff policy and the real sandbox with scripted replies."""

import json
from argparse import ArgumentParser, Namespace
from pathlib import Path

import pytest

from afs_scawful import (
    local_patch as p,
    syntax_repair as s,
    team_gate,
    team_repair as t,
)


@pytest.fixture(scope="module")
def gate(tmp_path_factory):
    tools = tmp_path_factory.mktemp("gate").resolve() / "tools"
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(team_gate, "TOOLS", tools)
        pin = t.execute(Namespace(phase="team-build", job=None))
        assert team_gate.installed() == pin
        yield pin


def test_native_transitions_and_rejections(gate):
    packet = p.sha("fixture")

    def assignment(*receipts):
        return team_gate.next_assignment(packet, receipts, gate)

    def step(parent, stage, actor, before, after):
        return dict(
            parent=p.sha(p.encode(parent)) if parent else packet,
            stage=stage,
            actor=actor,
            before=before,
            after=after,
            calls=[{}],
        )

    locate = step(None, "locate", "devstral", 3, 3)
    repair = step(locate, "repair", "gemma12", 3, 2)
    recovered = step(repair, "recover", "devstral", 2, 0)
    review = step(recovered, "review", "granite", 0, 0)
    assert assignment() == ("locate", "devstral")
    assert assignment(locate) == ("repair", "gemma12")
    assert assignment(locate, dict(repair, after=0)) == ("review", "granite")
    assert assignment(locate, repair) == ("recover", "devstral")
    assert assignment(locate, repair, recovered) == ("review", "granite")
    assert assignment(locate, repair, recovered, review) == ("close", "owner")
    for chain in [
        [dict(repair, parent=packet)],
        [dict(locate, after=1)],
        [locate, dict(repair, actor="devstral")],
        [locate, dict(repair, parent=packet)],
        [locate, dict(repair, calls=[{}] * 5)],
        [locate, repair, dict(recovered, after=1)],  # exchanged failures
        [locate, repair, dict(review, parent=p.sha(p.encode(repair)))],
        [locate, repair, recovered, review, review],
    ]:
        with pytest.raises(ValueError, match="invalid team handoff chain"):
            assignment(*chain)
    with pytest.raises(ValueError, match="wrong native gate"):
        team_gate.next_assignment(packet, [], dict(gate, binary=packet))


FILES = {
    "a.py": "def first():\n    return 0\n",
    "b.py": "def second():\n    return 0\n",
    "c.py": "def preserve():\n    return 7\n",
}
REGRESSION = """from a import first
from b import second
from c import preserve

def test_left_counter():
    assert first() == 1

def test_right_counter():
    assert second() == 2

def test_preservation():
    assert preserve() == 7
"""


@pytest.fixture
def prepared(gate, tmp_path, monkeypatch, request):
    root = tmp_path.resolve() / "project"
    (root / ".context/items").mkdir(parents=True)
    for name, source in FILES.items():
        (root / name).write_text(source)
    p.git(root, "init", "-q")
    p.git(root, "add", *FILES)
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
    # The sandbox permits the actual pytest venv directory, never a symlink.
    sandbox = p.check

    def run_sandbox(project, *a, **kw):
        assert project == root
        return sandbox(Path(__file__).resolve().parents[1], *a, **kw)

    monkeypatch.setattr(p, "check", run_sandbox)
    monkeypatch.setattr(p, "STATE", tmp_path.resolve() / "state")
    args = Namespace(
        project=root,
        phase="team-reserve",
        job=None,
        created_by="fixture",
        spec=tmp_path / "assignment.json",
        regression=tmp_path / "regression.py",
        audit=tmp_path / "audit.py",
        probe=tmp_path / "probe.py",
        hold="",
        allow_sandbox_checks=True,
        confirm_mm_gpu=True,
    )
    args.spec.write_text(
        p.encode(
            dict(
                root=str(root),
                head=p.git(root, "rev-parse", "HEAD").decode().strip(),
                prompt="Fix both counters.",
                sources=list(FILES),
                tests=[],
                include=[],
                fails=["test_left_counter", "test_right_counter"],
                probe_domain="integer between zero and ten",
                probe_seed=0,
            )
        )
    )
    if hasattr(request, "param"):
        args.lead = "devstral"
        args.second_read, args.helper_menu = request.param
        doc = p.read(args.spec)
        doc["feedback"] = {
            "test_left_counter": "Left count is incorrect.",
            "test_right_counter": "Right count is incorrect.",
        }
        args.spec.write_text(p.encode(doc))
    args.regression.write_text(REGRESSION)
    args.audit.write_text(
        "from c import preserve\ndef test_private(): assert preserve() == 7\n"
    )
    args.probe.write_text(
        "from c import preserve\ndef observe(value):\n"
        "    if not 0 <= value <= 10: raise ValueError\n"
        "    return preserve() + value\n"
    )
    job = t.execute(args)
    assert job["agent"] == t.TEAM_AGENT and job["scope"] == t.TEAM_SCOPE
    args.job = job["id"]
    args.phase = "team-prepare"
    prepared = t.execute(args)
    assert prepared["failures"] == 2
    args.packet_sha256 = args.after_sha256 = prepared["packet"]
    args.phase = "team-step"
    return args


@pytest.fixture
def scripted(prepared, monkeypatch):
    args = prepared
    calls = []

    def edit(expr):
        return {"edits": [{"id": "E1", "expression": expr}]}

    replies = iter(
        [
            ("devstral", {"read": ["1", "3"]}),  # wrong second symbol
            ("gemma12", edit("1")),
            ("gemma12", edit("-1")),  # breaks a passing check
            ("gemma12", edit("7")),  # no change
            ("devstral", {"read": ["2"]}),
            ("devstral", edit("2")),
            ("granite", {"inputs": [0, 1, 1, 2, 2, 55, 56]}),
            ("granite", {"inputs": [3, 4, 5, 6, 7, 8, 9]}),
        ]
    )

    def respond(profile, body, job, check, *, schema, agent):
        calls.append(profile)
        expected, reply = next(replies)
        assert job.id == args.job and agent == t.TEAM_AGENT
        assert profile == expected and schema["required"] == list(reply)
        assert "test_left_counter" not in body and "test_private" not in body
        if profile == "granite":
            assert "integer between zero and ten" in body
            assert "gemma12" not in body and "devstral" not in body
        else:
            assert "integer between zero and ten" not in body
        if reply == {"read": ["2"]}:
            assert "rolled_back" in body and "Remaining failure count: 1" in body
        if reply == edit("2"):
            assert "def second()" in body and "def first()" not in body
        gpu = dict(cap_w=400, temp_c=40, free_mib=20000)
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
            seconds=1.0,
        )

    monkeypatch.setattr(s, "send", respond)
    return calls


def test_recovery_and_replay(prepared, monkeypatch, scripted):
    from afs_scawful import team_scorecard as card

    args = prepared
    run = p.STATE / args.job
    ctx = args.project / ".context"
    queue = p.AgentJobQueue(ctx)
    store = p.WorkClaimStore(ctx)

    def advance(stage, expected_next):
        args.stage = stage
        result = t.execute(args)
        assert result["stage"] == stage and result["next_stage"] == expected_next
        assert result["digest"] == p.sha((run / stage / "receipt.json").read_text())
        args.after_sha256 = result["digest"]
        return result

    args.stage = "repair"
    with pytest.raises(ValueError, match="wrong phase"):
        t.execute(args)
    assert not (run / "repair.start").exists()
    locate = advance("locate", "repair")
    args.after_sha256 = args.packet_sha256
    args.stage = "repair"
    with pytest.raises(ValueError, match="stale handoff"):
        t.execute(args)
    assert not (run / "repair.start").exists()
    args.after_sha256 = locate["digest"]
    assert advance("repair", "recover")["remaining"] == 1
    receipt = p.read(run / "repair/receipt.json")
    assert [a["action"] for a in receipt["attempts"]] == [
        "retained",
        "rolled_back",
        "rejected",
    ]
    assert "return -1" in (run / "repair/candidate-2.diff").read_text()
    assert "c.py" not in (run / "repair/proposal.diff").read_text()
    args.stage = "recover"
    candidate = run / "repair/candidate-2.diff"
    original = candidate.read_bytes()
    candidate.write_bytes(original + b"changed")
    with pytest.raises(ValueError, match="changed team artifact"):
        t.execute(args)
    assert not (run / "recover.start").exists()
    candidate.write_bytes(original)
    assert advance("recover", "review")["remaining"] == 0
    assert p.read(run / "recover/receipt.json")["locked"] == ["1", "2"]
    reviewed = advance("review", "close")
    assert reviewed["requests"] == 2 and reviewed["review"]["status"] == "eligible"
    assert len(scripted) == 8
    args.phase = "team-close"
    final = t.execute(args)
    assert final["status"] == "verified" and not final["applied"]
    assert queue.get(args.job).status == "done" and not store.list_claimed()
    assert all(
        (args.project / name).read_text() == source for name, source in FILES.items()
    )

    cohort = [dict(id="A1", project=str(args.project), team=args.job)]
    monkeypatch.setattr(
        p, "check", lambda *a, **kw: pytest.fail("offline replay ran tests")
    )
    score = card.scorecard(cohort)
    assert score["assignments"] == score["totals"]["verified"] == 1
    assert score["totals"]["requests"] == 8
    assert score["totals"]["rolled_back"] == score["totals"]["recovery_cases"] == 1
    assert score["totals"]["generated"] == 9
    assert score["rows"][0]["stages"]["recover"]["retained"] == ["b.py:second"]
    assert score["rows"][0]["review_sha256"] == reviewed["digest"]
    with pytest.raises(ValueError, match="duplicate"):
        card.scorecard(cohort * 2)
    for artifact in [
        "repair/candidate-1.diff",
        "recover/dispatch.json",
        "recover/receipt.json",
        "review/prompt-1.txt",
        "review/proposal.diff",
        "review/inputs.json",
    ]:
        path = run / artifact
        original = path.read_bytes()
        path.write_bytes(original + b" ")
        with pytest.raises(ValueError, match="changed team artifact"):
            card.scorecard(cohort)
        path.write_bytes(original)
    assert card.scorecard(cohort) == score


def test_cohort_plan_resume_and_stop_before_close(prepared, scripted, tmp_path, capsys):
    parser = ArgumentParser()
    p.register_parsers(parser.add_subparsers())
    cohort = tmp_path / "cohort.json"
    row = dict(id="A1", project=str(prepared.project), team=prepared.job)
    run = p.STATE / prepared.job

    def invoke(through, digest=None, *, error=None):
        phase = "team-run" if digest else "team-plan"
        argv = ["local-patch", phase, "--cohort", str(cohort), "--through", through]
        if digest:
            argv.extend(
                ["--plan-sha256", digest, "--confirm-mm-gpu", "--allow-sandbox-checks"]
            )
        args = parser.parse_args(argv)
        status = args.func(args)
        output = capsys.readouterr()
        if error:
            assert status == 1 and error in output.err and not output.out
            return None
        assert status == 0, output.err
        return json.loads(output.out)

    cohort.write_text(p.encode([row, dict(row, id="A2")]))
    invoke("review", error="duplicate")
    cohort.write_text(p.encode([row]))
    first = invoke("locate")
    assert first["rows"][0]["after"] == prepared.packet_sha256
    assert first["rows"][0]["next_stage"] == "locate"
    assert first == invoke("locate")
    # Extending a previously approved stop point requires a fresh plan.
    invoke("review", first["digest"], error="team plan changed")
    assert not scripted and not (run / "locate.start").exists()
    started = invoke("locate", first["digest"])
    assert [step["stage"] for step in started["steps"]] == ["locate"]
    assert scripted == ["devstral"]
    invoke("locate", first["digest"], error="team plan changed")
    assert not (run / "repair.start").exists()

    resume = invoke("review")
    assert resume["rows"][0]["next_stage"] == "repair"
    assert resume["rows"][0]["after"] == started["steps"][0]["digest"]
    result = invoke("review", resume["digest"])
    assert [step["stage"] for step in result["steps"]] == [
        "repair",
        "recover",
        "review",
    ]
    assert result["rows"][0]["next_stage"] == "close"
    assert result["rows"][0]["remaining"] == 0
    assert result["rows"][0]["after"] == result["steps"][-1]["digest"]

    # A stale rerun must fail. Even a fresh plan must not dispatch the owner step.
    invoke("review", resume["digest"], error="team plan changed")
    pending = invoke("review")
    assert pending["rows"] == result["rows"]
    assert invoke("review", pending["digest"])["steps"] == []
    assert len(scripted) == 8
    assert not (run / "outcome.json").exists()
    assert (
        p.owner(prepared.project, prepared.job, agent=t.TEAM_AGENT).status == "running"
    )


@pytest.mark.parametrize(
    "prepared",
    [(False, False), (True, False), (False, True), (True, True)],
    indirect=True,
)
def test_guided_reselection_and_required_owner_checks(prepared, monkeypatch):
    from afs_scawful import team_scorecard as card

    args = prepared
    run = p.STATE / args.job
    spec = p.read(run / "manifest.json")["spec"]
    assert spec["second_read"] is args.second_read
    assert spec["helper_menu"] is args.helper_menu
    assert spec["name_helper"] is True
    selections = [{"read": ["2", "1"]}]
    if args.second_read:
        selections.insert(0, {"read": ["1", "3"]})
    replies = iter(
        [("devstral", reply) for reply in selections]
        + [
            (
                "devstral",
                {"edits": [{"id": "E1", "expression": "unknown('private value')"}]},
            ),
            ("devstral", {"edits": [{"id": "E1", "expression": "1"}]}),
            ("devstral", {"edits": [{"id": "E1", "expression": "2"}]}),
            ("granite", {"inputs": [1, 2, 3, 4, 5, 6, 7]}),
        ]
    )

    def send(profile, body, job, check, *, schema, agent):
        expected, reply = next(replies)
        assert profile == expected and len(body) <= s.LIMIT
        assert "test_private" not in body and "test_left_counter" not in body
        if args.second_read and reply.get("read") == ["2", "1"]:
            assert "First choice: 1, 3" in body and "ID 2 second" in body
        if "edits" in reply:
            assert ("New calls are restricted" in body) is args.helper_menu
            assert "No statements, new definitions or imports." in body
            retry = reply["edits"][0]["expression"] == "2"
            assert ("New helper call blocked: unknown." in body) is retry
            assert "private value" not in body
        gpu = dict(temp_c=38, cap_w=400)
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
    for phase in ("locate", "repair", "review"):
        args.stage = phase
        args.after_sha256 = t.execute(args)["digest"]
    location = p.read(run / "locate/receipt.json")
    assert location["selection"] == ["2", "1"]
    assert location["provisional"] == (["1", "3"] if args.second_read else [])
    assert len(location["calls"]) == len(selections)
    args.phase = "team-close"
    with pytest.raises(ValueError, match="independent boundary"):
        t.execute(args)
    args.boundary = run.parent / "heldout.py"
    args.boundary.write_text(
        "from a import first\nfrom b import second\ndef test_sum(): assert first()+second()==3\n"
    )
    assert t.execute(args)["status"] == "verified"
    cohort = [dict(id="A1", project=str(args.project), team=args.job)]
    score = card.scorecard(cohort)
    assert score["rows"][0]["reselected"] is args.second_read
    assert score["totals"]["by_lead"] == dict(
        devstral=dict(assignments=1, initial=2, recovery=0, verified=1)
    )
    prompt = run / "locate/prompt-1.txt"
    prompt.write_text("forged")
    with pytest.raises(ValueError, match="changed team artifact"):
        card.scorecard(cohort)


def test_devstral_gate_enforces_role_switch_and_protected_bits(gate):
    packet = p.sha("lead")

    def chain(*receipts):
        return team_gate.next_assignment(packet, receipts, gate, lead="devstral")

    locate = dict(
        parent=packet,
        stage="locate",
        actor="devstral",
        calls=[{}, {}],
        before=3,
        after=3,
    )
    repair = dict(
        parent=p.sha(p.encode(locate)),
        stage="repair",
        actor="devstral",
        calls=[{}],
        before=3,
        after=1,
    )
    recover = dict(
        parent=p.sha(p.encode(repair)),
        stage="recover",
        actor="gemma12",
        calls=[{}],
        before=1,
        after=0,
    )
    assert chain(locate) == ("repair", "devstral")
    assert chain(locate, repair) == ("recover", "gemma12")
    assert chain(locate, repair, recover) == ("review", "granite")
    for bad in [
        dict(recover, actor="devstral"),
        dict(recover, after=2),
        dict(recover, calls=[{}] * 5),
    ]:
        with pytest.raises(ValueError):
            chain(locate, repair, bad)
    for lead in ("granite", "", "devstral\n"):
        with pytest.raises(ValueError, match="invalid team lead"):
            team_gate.next_assignment(packet, [], gate, lead=lead)
    with pytest.raises(ValueError, match="invalid team lead"):
        team_gate.next_assignment(
            packet, [], dict(gate, source=team_gate._LEGACY), lead="devstral"
        )


@pytest.mark.parametrize(
    "second",
    [
        dict(read=["2", "2"]),
        dict(read=[2, "3"]),
        dict(read=["1", "7"]),
        dict(read=None),
        dict(read=["2", "3"], extra=True),
    ],
)
def test_invalid_reselection_preserves_original(second):
    team = t.Team(None, None, None, "pin", dict(protocol_team=6), {}, dict(failed=[]))
    team.calls = [{}]
    team.selected = ["1", "2"]
    team.ask = lambda *a: dict(content=json.dumps(second), finish="stop")
    schema = t.fields(read=dict(type="array", items=dict(enum=["1", "2", "3"])))
    team.reconsider("menu", schema, "evidence")
    assert team.selected == ["1", "2"]


def test_helper_hints_match_guard_without_argument_values():
    import ast
    from afs_scawful import team_feedback

    node = ast.parse("db.resolve('secret value')", mode="eval").body
    hints = team_feedback.helper_hints({"E1": s.Site("x.py", "f", node, "value")})
    assert "E1 preserve: .resolve" in hints and "secret value" not in hints
    allowed, methods = s.permitted_calls()
    assert "lower" in methods and "resolve" not in methods and "eval" not in allowed
    assert set(hints.split("Functions: ")[1].split(".")[0].split()) == allowed
    assert set(hints.split("existing values: ")[1].split(".")[0].split()) == methods
    with pytest.raises(ValueError, match="new helper call"):
        s.guard(node, ast.parse("db.resolve('other')", mode="eval").body)


@pytest.mark.parametrize("trap,drift", [(False, False), (True, False), (False, True)])
def test_review_detects_new_native_failure_without_weakening_replay(trap, drift):
    from types import SimpleNamespace
    from afs_scawful.team_cpp import NativeTeam

    def result(names, probes):
        return dict(
            names=["a", "b"],
            failed=names,
            probes=probes,
            status="failed" if names else "passed",
            returncode=int(bool(names)),
        )

    baseline = result(["a", "b"], [])
    team = NativeTeam(
        None,
        None,
        None,
        "pin",
        dict(protocol_team=7, exercise="Y3", lead="devstral", prompt="test"),
        {},
        baseline,
        {},
        None,
    )
    team.backend = SimpleNamespace(
        CASES={"Y3": dict(domain="counts", minimum=0, maximum=8)}
    )
    team.active = team.original.copy()
    team.failed = []
    team.ask = lambda *_: dict(finish="stop", content='{"inputs":[0,1,2,3,4,5,6]}')
    team.record = lambda *_: "digest"
    team.proofs = {}
    team.proof = lambda name, compute: compute()

    def verify(files, values):
        if files is team.original:
            return baseline
        if not values:
            return result(["b"] if drift else [], [])
        if trap:
            raise ValueError("invalid expression")
        return result(["a"], [5])

    team.verify = verify
    if drift:
        with pytest.raises(ValueError, match="verification drift"):
            team.audit()
    else:
        review = team.audit()
        assert review["status"] == "regression"
        assert bool(review.get("invalid_on_review")) == trap
        assert review["probe_mismatches"] == ([] if trap else [5])


@pytest.mark.parametrize("protocol", [6, 7])
def test_recovery_keeps_untried_first_reads_before_retries(protocol):
    spec = dict(protocol_team=protocol, recover_provisional=True)
    team = t.Team(None, None, None, "pin", spec, {}, dict(failed=["x"]))
    team.provisional = ["1", "2"]
    team.selected = ["2", "3"]
    team.locked = ["2"]
    team.attempts = [dict(key="3")]
    assert team.edit_queue(False) == ["3"]
    team.locate = lambda recovery: setattr(team, "selected", ["4"])
    assert team.edit_queue(True) == ["4", "1", "3"]
    team.selected = ["2", "3"]
    team.attempts.append(dict(key="1"))
    assert team.edit_queue(True) == ["4", "3"]
    team.selected = ["2", "3"]
    team.attempts.clear()
    del spec["recover_provisional"]
    assert team.edit_queue(True) == ["4", "3"]


def test_recovery_deduplicates_provisional_selection():
    spec = dict(protocol_team=6, recover_provisional=True)
    team = t.Team(None, None, None, "pin", spec, {}, dict(failed=["x"]))
    team.provisional = ["1", "2"]
    team.selected = ["3", "4"]
    team.locate = lambda recovery: setattr(team, "selected", ["1", "3"])
    assert team.edit_queue(True) == ["1", "3", "2", "4"]
