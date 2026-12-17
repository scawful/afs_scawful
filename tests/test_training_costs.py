"""Exercise budgets with synthetic, read-only provider replies."""

from datetime import datetime, timezone
from unittest.mock import Mock

import pytest

from afs_scawful import cli, cost_tracker
from afs_scawful.budget import BudgetConfig, BudgetEnforcer, format_budget_status
from afs_scawful.cost_tracker import (
    VultrCostTracker,
    format_cost_report,
    format_instance_estimates,
)
from afs_scawful.dashboard import Dashboard, render_dashboard


class Clock(datetime):
    @classmethod
    def now(cls, tz=None):
        assert tz == timezone.utc
        return cls(2026, 12, 16, 6, tzinfo=tz)


def row(uid="1", started="2026-12-14T00:00:00Z", **changes):
    return dict(
        {
            "id": uid,
            "label": f"afs-training-job-{uid}",
            "date_created": started,
            "plan": "fixture",
            "status": "active",
        },
        **changes,
    )


@pytest.fixture
def tracker(tmp_path, monkeypatch):
    monkeypatch.delenv("AFS_VULTR_RATES", raising=False)
    monkeypatch.setattr(cost_tracker, "datetime", Clock)
    rates = tmp_path / "prices.toml"
    rates.write_text("[hourly_usd]\nfixture = 2.5\n", encoding="utf-8")
    tracker = VultrCostTracker(api_key="test", rate_file=rates)
    tracker._api_get = Mock(return_value={"instances": [row()]})
    return tracker


def test_one_daily_inventory_prices_only_the_portion_since_midnight(tracker):
    tracker._api_get.return_value = {
        "instances": [
            row(status="stopped"),
            row("2", "2026-12-15T23:30:00-05:00", label="other", tags=["afs"]),
            row("3", "2026-12-16T05:45:00Z"),
            row("4", label="unrelated", plan="unknown"),
        ]
    }
    costs, day = tracker.get_snapshot()
    assert day.date == "2026-12-16" and day.instances == 3
    assert [cost.total_cost for cost in costs] == [135, 3.75, 2.5]
    assert [item["hours"] for item in day.breakdown] == [6, 1.5, 1]
    assert day.total_cost == 21.25
    assert day.hourly_estimate == 7.5
    assert day.projected_day_total == 154.38
    assert not day.historical_rates
    assert "stopped" in format_cost_report(day)
    assert "since deployment" in format_instance_estimates(costs)
    tracker._api_get.assert_called_once_with("/instances")


def test_hour_reserved_yesterday_is_not_charged_again(tracker):
    tracker._api_get.return_value = {"instances": [row(started="2026-12-15T23:45:00Z")]}
    costs, day = tracker.get_snapshot()
    assert day.breakdown[0]["hours"] == 5.25
    assert costs[0].total_cost == day.total_cost + 2.5


def test_follows_opaque_cursor_once_and_checks_matching_total(tracker):
    tracker._api_get.side_effect = [
        {"instances": [row()], "meta": {"total": 2, "links": {"next": "a&b/+?"}}},
        {"instances": [row("2")], "meta": {"total": 2, "links": {"next": ""}}},
    ]
    assert tracker.get_daily_summary().total_cost == 30
    assert tracker._api_get.call_args.args == ("/instances?cursor=a%26b%2F%2B%3F",)


@pytest.mark.parametrize(
    "reply",
    [
        {},
        {"instances": None},
        {"instances": [row(), row()]},
        {"instances": [row()], "meta": {"total": 2}},
        {"instances": [], "meta": {"links": {"next": "repeating-cursor"}}},
        {"instances": [row(plan="unknown")]},
        {"instances": [row(started="")]},
        {"instances": [row(started="2026-12-16T05:59:00")]},
        {"instances": [row(started="2026-12-17T06:00:00Z")]},
        {"instances": [row(tags="afs-training")]},
    ],
)
def test_missing_or_unverifiable_data_never_becomes_free_usage(tracker, reply):
    tracker._api_get.return_value = reply
    alerter = Mock()
    with pytest.raises(RuntimeError):
        BudgetEnforcer(tracker=tracker, alerter=alerter).enforce()
    alerter.send.assert_not_called()


@pytest.mark.parametrize("bad_price", ["nan", "inf", "-0.3", "true", "0"])
def test_invalid_config_is_rejected_before_a_provider_read(tmp_path, bad_price):
    rates = tmp_path / "rates.toml"
    rates.write_text(f"[hourly_usd]\nfixture = {bad_price}\n", encoding="utf-8")
    with pytest.raises(ValueError):
        VultrCostTracker(api_key="test", rate_file=rates)


def test_unknown_plan_never_gets_the_old_default(tracker):
    with pytest.raises(RuntimeError, match="AFS_VULTR_RATES"):
        tracker.get_hourly_rate("new-plan")
    historic = VultrCostTracker(api_key="test")
    historic._api_get = Mock(
        return_value={"instances": [row(plan="vcg-a100-3c-30g-20vram")]}
    )
    day = historic.get_daily_summary()
    assert day.historical_rates and "2025" in format_cost_report(day)
    with pytest.raises(RuntimeError):
        tracker.get_hourly_rate("vcg-a100-3c-30g-20vram")


def test_missing_billing_fields_do_not_appear_as_zero(tracker):
    for account in ({}, {"balance": 1, "pending_charges": "NaN"}, {"balance": None}):
        tracker._api_get.return_value = {"account": account}
        with pytest.raises(RuntimeError, match="Account totals unavailable"):
            tracker.get_account_balance()
    tracker._api_get.return_value = {
        "account": {"balance": -8, "pending_charges": "10.25"}
    }
    assert tracker.get_account_balance()["pending_charges"] == 10.25


@pytest.mark.parametrize(
    "limits,expected",
    [
        ((16, 20, 30), "ok"),
        ((15, 19, 22), "warning"),
        ((10, 15, 22), "critical"),
        ((5, 10, 15), "exceeded"),
    ],
)
def test_dry_run_never_alerts_or_changes_the_host(tracker, limits, expected):
    alerter = Mock()
    enforcer = BudgetEnforcer(
        config=BudgetConfig(*limits), tracker=tracker, alerter=alerter
    )
    status = enforcer.enforce(dry_run=True)
    assert status.status == expected
    assert status.projected_day_total == 60
    if expected != "exceeded":
        assert "could reach" in status.message
    alerter.send.assert_not_called()
    assert "through midnight" in format_budget_status(status, enforcer.config)
    enforcer.enforce()
    assert alerter.send.call_count == int(expected != "ok")


def test_dashboard_and_cli_use_the_same_daily_price_and_limit(
    tracker, monkeypatch, capsys
):
    dashboard = Dashboard.__new__(Dashboard)
    dashboard.tracker = tracker
    dashboard.enforcer = BudgetEnforcer(
        config=BudgetConfig(7, 12, 36), tracker=tracker, alerter=Mock()
    )
    costs, status = dashboard.get_status()
    report = render_dashboard(costs, status)
    tracker._api_get.assert_called_once()
    assert "$15.00 / $36.00" in report and "since deployment  $135.00" in report
    assert "$100.00" not in report
    monkeypatch.setattr(cli, "BudgetEnforcer", lambda: dashboard.enforcer)
    assert cli.main(["budget", "enforce", "--dry-run"]) == 1
    dashboard.enforcer.alerter.send.assert_not_called()
    monkeypatch.setattr(cli, "VultrCostTracker", lambda: tracker)
    assert cli.main(["cost", "daily"]) == 0
    assert "Since midnight UTC  $15.00" in capsys.readouterr().out


def test_invalid_config_is_never_treated_as_an_infinite_limit():
    for limits in [(0, 0, 0), (5, 3, 10), (1, 2, float("nan")), (True, 1, 2)]:
        with pytest.raises(ValueError):
            BudgetConfig(*limits)
