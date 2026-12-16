"""Budget enforcement and alerting.

Monitors costs against thresholds and triggers alerts/actions.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

try:
    import tomllib
except ImportError:
    import tomli as tomllib  # type: ignore

from .cost_tracker import ESTIMATE_NOTE, RATE_WARNING, VultrCostTracker, CostSummary
from .alerting import AlertDispatcher, Alert, AlertLevel


@dataclass
class BudgetConfig:
    """Budget threshold configuration."""

    daily_warning: float = 75.0
    daily_critical: float = 90.0
    daily_limit: float = 100.0
    monthly_warning: float = 500.0
    monthly_critical: float = 750.0

    def __post_init__(self):
        levels = (self.daily_warning, self.daily_critical, self.daily_limit)
        if any(type(n) not in (int, float) or not math.isfinite(n) for n in levels):
            raise ValueError("Daily thresholds must be finite dollar amounts.")
        if not (
            0 <= self.daily_warning <= self.daily_critical <= self.daily_limit
            and self.daily_limit > 0
        ):
            raise ValueError(
                "Set a positive daily limit and order the warning and critical amounts below it."
            )

    @classmethod
    def from_toml(cls, config_path: Path) -> "BudgetConfig":
        """Load configuration from TOML file."""
        with open(config_path, "rb") as f:
            data = tomllib.load(f)

        daily = data.get("daily", {})
        monthly = data.get("monthly", {})

        return cls(
            daily_warning=daily.get("warning_threshold", 75.0),
            daily_critical=daily.get("critical_threshold", 90.0),
            daily_limit=daily.get("hard_limit", 100.0),
            monthly_warning=monthly.get("warning_threshold", 500.0),
            monthly_critical=monthly.get("critical_threshold", 750.0),
        )


@dataclass
class BudgetStatus:
    """Current budget status."""

    daily_cost: float
    daily_percent: float  # Percent of daily limit used
    status: str  # "ok", "warning", "critical", "exceeded"
    message: str
    daily_limit: float = 100.0
    projected_day_total: float = 0.0
    historical_rates: bool = False
    hourly_estimate: float = 0.0


class BudgetEnforcer:
    """Enforce budget limits with alerts."""

    def __init__(
        self,
        config: Optional[BudgetConfig] = None,
        config_path: Optional[Path] = None,
        tracker: Optional[VultrCostTracker] = None,
        alerter: Optional[AlertDispatcher] = None,
    ):
        # Load config
        if config:
            self.config = config
        elif config_path:
            self.config = BudgetConfig.from_toml(config_path)
        else:
            # Try default path
            default_path = (
                Path(__file__).parent.parent.parent / "config" / "budget.toml"
            )
            if default_path.exists():
                self.config = BudgetConfig.from_toml(default_path)
            else:
                self.config = BudgetConfig()

        # Initialize tracker
        self.tracker = tracker or VultrCostTracker()

        # Initialize alerter
        self.alerter = alerter or AlertDispatcher()

    def check_budget(self, summary: CostSummary | None = None) -> BudgetStatus:
        """Check the listed inventory against UTC daily thresholds."""
        if summary is None:
            summary = self.tracker.get_daily_summary()
        daily_cost = summary.total_cost
        if not math.isfinite(daily_cost) or daily_cost < 0:
            raise ValueError("Invalid daily cost estimate.")
        daily_percent = (daily_cost / self.config.daily_limit) * 100

        # Determine status
        if daily_cost >= self.config.daily_limit:
            status = "exceeded"
            message = "The estimate reached the daily limit. Review listed resources before another job."
        elif daily_cost >= self.config.daily_critical:
            status = "critical"
            message = "The estimate reached the critical threshold. Check which jobs can finish soon."
        elif daily_cost >= self.config.daily_warning:
            status = "warning"
            message = "The estimate reached the warning threshold. Check the remaining time on each job."
        else:
            status = "ok"
            message = "The current estimate is below the warning threshold."
        if (
            status != "exceeded"
            and summary.projected_day_total >= self.config.daily_limit
        ):
            message += " At the current rate, listed instances could reach the limit by midnight UTC."

        return BudgetStatus(
            daily_cost=daily_cost,
            daily_percent=daily_percent,
            status=status,
            message=message,
            daily_limit=self.config.daily_limit,
            projected_day_total=summary.projected_day_total,
            historical_rates=summary.historical_rates,
            hourly_estimate=summary.hourly_estimate,
        )

    def enforce(self, dry_run: bool = False) -> BudgetStatus:
        """Check budget and take action if needed.

        Args:
            dry_run: If True, only report without taking action

        Returns:
            BudgetStatus with current state
        """
        status = self.check_budget()
        if dry_run:
            return status

        if status.status == "exceeded":
            alert = Alert(
                level=AlertLevel.CRITICAL,
                title="Budget Limit Exceeded",
                message=status.message,
                cost=status.daily_cost,
            )
            self.alerter.send(alert)

        elif status.status == "critical":
            alert = Alert(
                level=AlertLevel.CRITICAL,
                title="Budget Critical",
                message=status.message,
                cost=status.daily_cost,
            )
            self.alerter.send(alert)

        elif status.status == "warning":
            alert = Alert(
                level=AlertLevel.WARNING,
                title="Budget Warning",
                message=status.message,
                cost=status.daily_cost,
            )
            self.alerter.send(alert)

        return status


def format_budget_status(status: BudgetStatus, config: BudgetConfig) -> str:
    """Format budget status as readable text."""
    lines = [
        "=" * 50,
        "AFS Budget Status",
        "=" * 50,
        "",
        f"Estimated today UTC  ${status.daily_cost:.2f} of ${status.daily_limit:.2f} "
        f"({status.daily_percent:.1f}%)",
        f"Listed rate  ${status.hourly_estimate:.4f}/h",
        f"If unchanged through midnight  ${status.projected_day_total:.2f}",
        "",
        status.status.upper(),
        status.message,
        "",
        f"Warning at ${config.daily_warning:.2f}. Critical at ${config.daily_critical:.2f}.",
        "This command can alert you. It leaves instances running.",
        ESTIMATE_NOTE,
    ]
    if status.historical_rates:
        lines.append(RATE_WARNING)
    return "\n".join(lines)


# CLI interface
if __name__ == "__main__":
    import sys

    if len(sys.argv) < 2:
        print("Usage: python -m afs_scawful.budget <check|enforce|status>")
        sys.exit(1)

    command = sys.argv[1]

    try:
        enforcer = BudgetEnforcer()

        if command == "check":
            status = enforcer.check_budget()
            print(format_budget_status(status, enforcer.config))

        elif command == "enforce":
            dry_run = "--dry-run" in sys.argv
            status = enforcer.enforce(dry_run=dry_run)
            print(format_budget_status(status, enforcer.config))
            if status.status == "exceeded":
                sys.exit(2)
            elif status.status == "critical":
                sys.exit(1)

        elif command == "status":
            status = enforcer.check_budget()
            print(f"{status.status}: {status.message}")

        else:
            print(f"Unknown command: {command}")
            sys.exit(1)

    except Exception as e:
        print(f"Error: {e}")
        sys.exit(1)
