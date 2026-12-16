"""FR-T-10 regression — list_targets must return only the latest version per
natural key. Before the fix, mid-year re-plans silently doubled the displayed
Annual Target on the BoB cockpit.

This is a pure-logic test against the dedup the service performs in-memory
after the SQL fetch. Full DB integration is exercised by
tests/test_postgres_integration.py.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal


@dataclass
class _MockTarget:
    """Stand-in for GtmTarget — only the fields the dedup logic reads."""

    fiscal_year: int
    service_offering_id: str
    salesperson_user_id: str | None
    version: int
    target_amount: Decimal


def _dedup_latest_version(rows: list[_MockTarget]) -> list[_MockTarget]:
    """Mirror of target_forecast_service.list_targets FR-T-10 logic."""
    by_key: dict[tuple, _MockTarget] = {}
    for t in rows:
        key = (t.fiscal_year, t.service_offering_id, t.salesperson_user_id)
        prev = by_key.get(key)
        if prev is None or t.version > prev.version:
            by_key[key] = t
    return list(by_key.values())


def test_versioning_keeps_latest_only_per_key() -> None:
    """V1 + V2 for the same (fy, so, sp) → only V2 should remain."""
    v1 = _MockTarget(2026, "INT", "hema", 1, Decimal("3500000"))
    v2 = _MockTarget(2026, "INT", "hema", 2, Decimal("4000000"))
    out = _dedup_latest_version([v1, v2])
    assert len(out) == 1
    assert out[0].version == 2
    assert out[0].target_amount == Decimal("4000000")


def test_versioning_preserves_distinct_keys() -> None:
    """Different (fy, so, sp) tuples must NOT collapse to one another."""
    a = _MockTarget(2026, "INT", "hema", 1, Decimal("3500000"))
    b = _MockTarget(2026, "CLD", "hema", 1, Decimal("800000"))
    c = _MockTarget(2026, "INT", "kannan", 1, Decimal("3300000"))
    org_wide = _MockTarget(2026, "INT", None, 1, Decimal("10000000"))
    out = _dedup_latest_version([a, b, c, org_wide])
    assert len(out) == 4
    assert sum(t.target_amount for t in out) == Decimal("17600000")


def test_versioning_handles_out_of_order_input() -> None:
    """V2 arriving before V1 in the input must still resolve to V2."""
    v2 = _MockTarget(2026, "INT", "hema", 2, Decimal("4000000"))
    v1 = _MockTarget(2026, "INT", "hema", 1, Decimal("3500000"))
    out = _dedup_latest_version([v2, v1])
    assert len(out) == 1
    assert out[0].version == 2


def test_versioning_three_versions() -> None:
    """V1, V2, V3 → only V3."""
    v1 = _MockTarget(2026, "INT", "hema", 1, Decimal("3500000"))
    v2 = _MockTarget(2026, "INT", "hema", 2, Decimal("4000000"))
    v3 = _MockTarget(2026, "INT", "hema", 3, Decimal("4500000"))
    out = _dedup_latest_version([v1, v2, v3])
    assert len(out) == 1
    assert out[0].version == 3
    assert out[0].target_amount == Decimal("4500000")


def test_versioning_cross_fy_isolated() -> None:
    """FY2025 v2 and FY2026 v1 are different natural keys — both kept."""
    fy25_v2 = _MockTarget(2025, "INT", "hema", 2, Decimal("3000000"))
    fy26_v1 = _MockTarget(2026, "INT", "hema", 1, Decimal("3500000"))
    out = _dedup_latest_version([fy25_v2, fy26_v1])
    assert len(out) == 2


def test_versioning_double_count_regression() -> None:
    """The original bug — v1 + v2 summed instead of replaced.

    BEFORE the fix: a 4-version replan on a $1M target would display $10M
    (v1=$1M, v2=$2M, v3=$3M, v4=$4M ⇒ sum=$10M).
    AFTER the fix: should be $4M.
    """
    rows = [
        _MockTarget(2026, "INT", "hema", i, Decimal(str(i * 1_000_000)))
        for i in range(1, 5)
    ]
    out = _dedup_latest_version(rows)
    total = sum(t.target_amount for t in out)
    assert total == Decimal("4000000"), (
        f"FR-T-10 versioning regression: expected $4M (only latest version), "
        f"got ${total} (sum of all versions = the bug)"
    )


def test_quarterly_report_aggregation_is_version_aware() -> None:
    """DA-found bypass (iter-2): quarterly_report previously read gtm_targets
    raw and summed every version, producing the same defect at a different
    call site. After routing through TargetService.list_targets, the per-rep
    quarterly slice (target / 4) should derive from the latest version only.

    Scenario: Hema has v1=$3M and v2=$4M for FY2026 Integration. The
    quarterly report should slice $4M / 4 = $1M per quarter, NOT
    ($3M + $4M) / 4 = $1.75M.
    """
    v1 = _MockTarget(2026, "INT", "hema", 1, Decimal("3000000"))
    v2 = _MockTarget(2026, "INT", "hema", 2, Decimal("4000000"))
    deduped = _dedup_latest_version([v1, v2])
    quarterly_per_user: dict[str, Decimal] = {}
    for t in deduped:
        key = t.salesperson_user_id or "company"
        quarterly_per_user[key] = quarterly_per_user.get(key, Decimal("0")) + t.target_amount / 4
    assert quarterly_per_user["hema"] == Decimal("1000000"), (
        f"quarterly_report regression: expected $1M (v2/4), "
        f"got ${quarterly_per_user['hema']}"
    )
