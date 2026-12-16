"""Estimate costs for currently listed Vultr training instances."""

from __future__ import annotations

import json
import math
import os
import tomllib
import urllib.parse
import urllib.request
import urllib.error
from dataclasses import dataclass, asdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Optional


def _usd(value: Decimal) -> float:
    return float(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _hours(start: datetime, end: datetime) -> Decimal:
    return Decimal(str((end - start).total_seconds())) / 3600


@dataclass
class InstanceCost:
    """Cost information for a single instance."""

    instance_id: str
    instance_name: str
    label: str
    region: str
    plan: str
    hourly_rate: float
    hours_running: float
    total_cost: float
    created_at: datetime
    status: str
    rate_source: str = "configured"

    def to_dict(self) -> dict:
        return {
            **asdict(self),
            "created_at": self.created_at.isoformat(),
        }


@dataclass
class CostSummary:
    """Estimate for the current UTC day and currently listed instances."""

    date: str
    instances: int
    total_cost: float
    breakdown: list[dict]
    timestamp: datetime
    hourly_estimate: float = 0.0
    projected_day_total: float = 0.0
    historical_rates: bool = False


class VultrCostTracker:
    """Track costs using Vultr API."""

    API_BASE = "https://api.vultr.com/v2"

    # Vultr GPU plan pricing (as of Jan 2025)
    # These are approximate - actual pricing may vary
    PLAN_HOURLY_RATES = {
        "vcg-a100-1c-2g-4vram": 0.62,  # A100 4GB
        "vcg-a100-3c-30g-20vram": 1.29,  # A100 20GB
        "vcg-a100-6c-60g-40vram": 2.50,  # A100 40GB
        "vcg-a100-12c-120g-80vram": 4.30,  # A100 80GB
        "vcg-a100-24c-240g-160vram": 8.60,  # A100 160GB
        "vcg-l40s-8c-90g-48vram": 1.54,  # L40S 48GB
        "vcg-l40s-16c-180g-96vram": 3.08,  # L40S 96GB
    }

    def __init__(self, api_key: Optional[str] = None, *, rate_file: Path | None = None):
        """Initialize with API key from argument or environment."""
        self.api_key = api_key or os.environ.get("VULTR_API_KEY")
        if not self.api_key:
            raise ValueError(
                "Vultr API key required. Set VULTR_API_KEY environment variable."
            )
        self.rates = {}
        path = rate_file or os.environ.get("AFS_VULTR_RATES")
        if path:
            with Path(path).expanduser().open("rb") as stream:
                rates = tomllib.load(stream).get("hourly_usd")
            if not isinstance(rates, dict) or not rates:
                raise ValueError("Set hourly plan estimates in the [hourly_usd] table.")
            for plan, price in rates.items():
                if (
                    type(price) not in (int, float)
                    or not math.isfinite(price)
                    or price <= 0
                ):
                    raise ValueError(
                        "Hourly estimates must be finite positive USD amounts."
                    )
                self.rates[plan] = float(price)

    def _api_get(self, endpoint: str) -> dict:
        """Make GET request to Vultr API."""
        url = f"{self.API_BASE}{endpoint}"
        req = urllib.request.Request(
            url,
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            raise RuntimeError(
                f"Vultr API error {e.code}. The estimate is unavailable."
            ) from e
        except urllib.error.URLError as e:
            raise RuntimeError(f"Network error: {e.reason}") from e

    def get_hourly_rate(self, plan: str) -> float:
        """A supplied rate table is authoritative. Never guess a missing rate."""
        rates = self.rates or self.PLAN_HOURLY_RATES
        if plan not in rates:
            raise RuntimeError(
                f"No hourly estimate for plan {plan!r}. Check its price and set AFS_VULTR_RATES."
            )
        return rates[plan]

    def get_all_instances(self) -> list[dict]:
        """Get all Vultr instances."""
        endpoint = "/instances"
        rows, ids, cursors = [], set(), set()
        total = None
        for _ in range(64):
            response = self._api_get(endpoint)
            if not isinstance(response, dict) or not isinstance(
                response.get("instances"), list
            ):
                raise RuntimeError("Vultr returned an incomplete instance list.")
            for row in response["instances"]:
                uid = row.get("id") if isinstance(row, dict) else None
                if not isinstance(uid, str) or not uid.strip() or uid in ids:
                    raise RuntimeError("Instance list changed during the check. Retry.")
                ids.add(uid)
                rows.append(row)
            meta = response.get("meta", {})
            if not isinstance(meta, dict) or not isinstance(
                meta.get("links", {}), dict
            ):
                raise RuntimeError("Cannot verify Vultr pagination.")
            if "total" in meta:
                count = meta["total"]
                if (
                    type(count) is not int
                    or count < 0
                    or (total is not None and total != count)
                ):
                    raise RuntimeError(
                        "Instance count changed during the check. Retry."
                    )
                total = count
            cursor = meta.get("links", {}).get("next")
            if cursor is None or cursor == "":
                if total is not None and total != len(rows):
                    raise RuntimeError("Vultr returned only part of the instance list.")
                return rows
            if not isinstance(cursor, str) or cursor in cursors:
                raise RuntimeError("Cannot verify the next page of Vultr instances.")
            cursors.add(cursor)
            endpoint = "/instances?" + urllib.parse.urlencode({"cursor": cursor})
        raise RuntimeError("Too many pages to verify the full instance list.")

    def get_training_instances(self) -> list[dict]:
        """Get instances with 'afs-training' in label."""
        result = []
        for inst in self.get_all_instances():
            label, tags = inst.get("label", ""), inst.get("tags", [])
            if not isinstance(label, str) or not isinstance(tags, list):
                raise RuntimeError("Cannot determine which instances belong to AFS.")
            if "afs-training" in label.lower() or "afs" in tags:
                result.append(inst)
        return result

    def get_snapshot(self) -> tuple[list[InstanceCost], CostSummary]:
        """Price one inventory at a single instant, even across a midnight rollover."""
        instances = self.get_training_instances()
        costs = []
        now = datetime.now(timezone.utc)
        midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
        tomorrow = midnight + timedelta(days=1)
        total = forecast = hourly = Decimal(0)
        breakdown = []

        for inst in instances:
            try:
                created = datetime.fromisoformat(inst.get("date_created", ""))
                if created.tzinfo is None or created > now:
                    raise ValueError
                created = created.astimezone(timezone.utc)
            except (TypeError, ValueError, OverflowError):
                raise RuntimeError(
                    "Invalid creation time. Cannot estimate this inventory."
                ) from None
            plan = inst.get("plan")
            if not isinstance(plan, str) or not plan.strip():
                raise RuntimeError("An instance has no plan ID. Check its hourly cost.")
            rate = Decimal(str(self.get_hourly_rate(plan)))
            age = _hours(created, now)
            # Subtract the estimate already accrued at midnight, including the first hour.
            prior = (
                max(Decimal(1), _hours(created, midnight))
                if created < midnight
                else Decimal(0)
            )
            today = max(Decimal(1), age) - prior
            total += today * rate
            forecast += (max(Decimal(1), _hours(created, tomorrow)) - prior) * rate
            hourly += rate
            source = "configured" if self.rates else "reference-2025-01"

            costs.append(
                InstanceCost(
                    instance_id=inst.get("id", ""),
                    instance_name=inst.get("label", "").replace("afs-training-", ""),
                    label=inst.get("label", ""),
                    region=inst.get("region", ""),
                    plan=plan,
                    hourly_rate=float(rate),
                    hours_running=round(float(age), 2),
                    total_cost=_usd(max(Decimal(1), age) * rate),
                    created_at=created,
                    status=inst.get("status", "unknown"),
                    rate_source=source,
                )
            )
            breakdown.append(
                {
                    "name": costs[-1].instance_name,
                    "cost": _usd(today * rate),
                    "hours": round(float(today), 2),
                    "rate": float(rate),
                    "status": costs[-1].status,
                    "rate_source": source,
                }
            )
        return costs, CostSummary(
            date=now.date().isoformat(),
            instances=len(costs),
            timestamp=now,
            breakdown=breakdown,
            total_cost=_usd(total),
            hourly_estimate=float(hourly),
            projected_day_total=_usd(forecast),
            historical_rates=bool(costs) and not self.rates,
        )

    def get_instance_costs(self) -> list[InstanceCost]:
        """Estimates since deployment for currently listed training instances."""
        return self.get_snapshot()[0]

    def get_daily_summary(self) -> CostSummary:
        """Current UTC day only. Deleted instances are absent from this estimate."""
        return self.get_snapshot()[1]

    def get_account_balance(self) -> dict:
        """Get account balance information."""
        response = self._api_get("/account")
        try:
            account = response["account"]
            payment = account.get("last_payment_date")
            keys = ["balance", "pending_charges"]
            if payment:
                keys.append("last_payment_amount")
            if any(isinstance(account[key], bool) for key in keys):
                raise ValueError
            numbers = {key: float(account[key]) for key in keys}
            if not all(math.isfinite(n) for n in numbers.values()):
                raise ValueError
        except (KeyError, TypeError, AttributeError, ValueError, OverflowError):
            raise RuntimeError(
                "Account totals unavailable. Check the provider billing page."
            ) from None
        return {
            "last_payment_date": payment or "",
            "last_payment_amount": None,
            **numbers,
        }


def format_instance_estimates(costs: list[InstanceCost]) -> str:
    if not costs:
        return "No current AFS training instances found. Deleted instances may still appear on the bill."
    lines = ["Estimated compute since deployment for currently listed AFS instances"]
    for cost in costs:
        lines.append(
            f"{cost.instance_name}  ${cost.total_cost:.2f} "
            f"({cost.hours_running:.1f}h elapsed at ${cost.hourly_rate:.4f}/h) [{cost.status}]"
        )
    lines.append(f"Total estimate  ${sum(c.total_cost for c in costs):.2f}")
    if any(row.rate_source == "reference-2025-01" for row in costs):
        lines.append(RATE_WARNING)
    lines.append(ESTIMATE_NOTE)
    return "\n".join(lines)


RATE_WARNING = (
    "January 2025 reference rates may be stale. Set AFS_VULTR_RATES to verified prices."
)
ESTIMATE_NOTE = (
    "Includes stopped instances. Excludes deleted instances, extra charges and monthly caps. "
    "Check provider billing for actual charges."
)


def format_cost_report(summary: CostSummary) -> str:
    """Format cost summary as a readable report."""
    lines = [
        "=" * 60,
        f"AFS training estimate for {summary.date} UTC",
        "=" * 60,
        "",
        f"Currently listed instances  {summary.instances}",
        f"Since midnight UTC  ${summary.total_cost:.2f}",
        f"Combined rate  ${summary.hourly_estimate:.4f}/h",
        f"If unchanged through midnight  ${summary.projected_day_total:.2f}",
        "",
    ]

    if summary.breakdown:
        lines.append("Today's estimated hours and cost")
        lines.append("-" * 40)
        for item in summary.breakdown:
            lines.append(
                f"  {item['name']:20} ${item['cost']:7.2f} "
                f"({item['hours']:.2f}h at ${item['rate']:.4f}/h) [{item['status']}]"
            )
    else:
        lines.append("No current AFS training instances found.")

    if summary.historical_rates:
        lines.append(RATE_WARNING)
    lines.extend(
        ["", ESTIMATE_NOTE, summary.timestamp.strftime("%Y-%m-%d %H:%M:%S UTC")]
    )

    return "\n".join(lines)


# CLI interface
if __name__ == "__main__":
    import sys

    try:
        tracker = VultrCostTracker()
    except (ValueError, OSError) as e:
        print(f"Error: {e}")
        sys.exit(1)

    if len(sys.argv) < 2:
        print("Usage: python -m afs_scawful.cost_tracker <status|daily|balance|json>")
        sys.exit(1)

    command = sys.argv[1]

    try:
        if command == "status":
            print(format_instance_estimates(tracker.get_instance_costs()))

        elif command == "daily":
            summary = tracker.get_daily_summary()
            print(format_cost_report(summary))

        elif command == "balance":
            balance = tracker.get_account_balance()
            print(f"Balance: ${balance['balance']:.2f}")
            print(f"Pending charges: ${balance['pending_charges']:.2f}")
            if balance["last_payment_date"]:
                print(
                    f"Last payment: ${balance['last_payment_amount']:.2f} on {balance['last_payment_date']}"
                )

        elif command == "json":
            summary = tracker.get_daily_summary()
            output = {
                **asdict(summary),
                "timestamp": summary.timestamp.isoformat(),
                "estimate": True,
                "time_zone": "UTC",
                "coverage": ESTIMATE_NOTE,
            }
            print(json.dumps(output, indent=2))

        else:
            print(f"Unknown command: {command}")
            sys.exit(1)

    except (RuntimeError, ValueError) as e:
        print(f"Error: {e}")
        sys.exit(1)
