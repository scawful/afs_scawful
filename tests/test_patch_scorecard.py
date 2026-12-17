"""The scorecard groups attempts and keeps review decisions apart from test results."""

from __future__ import annotations
import json

import pytest
from afs_scawful import local_patch, patch_scorecard as scores


@pytest.fixture
def cohort(tmp_path, monkeypatch):
    records = {}
    for jid, state in [
        ("j1", "failed"),
        ("j2", "verified_proposal"),
        ("j3", "verified_proposal"),
        ("j4", "running"),
    ]:
        records[jid] = dict(
            job=jid,
            created_at="2026-12-12T05:00:0" + jid[-1] + "+00:00",
            source="module.py",
            head="pinned",
            inputs_sha256="same",
            held_out_sha256="same",
            status=state,
            request_seconds=float(jid[-1]),
            passed=4,
        )
    monkeypatch.setattr(scores, "inspect_attempt", lambda root, jid: dict(records[jid]))
    return dict(id="task", project=str(tmp_path), jobs=["j1", "j2"]), records


def test_retry_is_one_assignment(cohort):
    group, _ = cohort
    r = scores.scorecard([group])
    assert (r["assignments"], r["attempts"], r["verified_first"], r["verified"]) == (
        1,
        2,
        0,
        1,
    )
    assert r["median_request_seconds"] == 1.5
    assert r["passing_test_executions"] == 4


def test_revision_after_review_hold(cohort):
    group, _ = cohort
    group.update(jobs=["j2", "j3"], holds={"j2": "unexpected fallback"})
    r = scores.scorecard([group])
    assert (r["verified_first"], r["first_without_hold"], r["latest_without_hold"]) == (
        1,
        0,
        1,
    )
    assert r["review_holds"] == 1 and r["passing_test_executions"] == 4


@pytest.mark.parametrize(
    "error",
    [
        "job",
        "assignment",
        "source",
        "inputs",
        "head",
        "hold",
        "order",
        "green",
        "split",
    ],
)
def test_decline_unrelated_or_inflated_cohorts(cohort, error):
    group, records = cohort
    groups = [group]
    if error == "job":
        group["jobs"] = ["j1", "j1"]
    if error == "assignment":
        groups.append(group.copy())
    if error == "source":
        records["j2"]["source"] = "another.py"
    if error == "inputs":
        records["j2"]["inputs_sha256"] = "changed"
    if error == "head":
        records["j2"]["head"] = "new"
    if error == "hold":
        group["holds"] = {"j1": "already failed"}
    if error == "order":
        group.update(jobs=["j3", "j1"], holds={"j3": "check"})
    if error == "green":
        group["jobs"] = ["j2", "j3"]
    if error == "split":
        groups.append(dict(group, id="other", jobs=["j3"]))
    with pytest.raises(ValueError):
        scores.scorecard(groups)


def test_cli_offline_no_job_needed(cohort, tmp_path, capsys):
    group, _ = cohort
    path = tmp_path / "batch.json"
    path.write_text(json.dumps([dict(group, jobs=["j4"])]))
    import argparse

    parser = argparse.ArgumentParser()
    local_patch.register_parsers(parser.add_subparsers())
    args = parser.parse_args(["local-patch", "scorecard", "--cohort", str(path)])
    assert args.func(args) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["pending"] == 1 and not result["verified"]
