"""Forecast computation — pure math against the FR-T-05 formula.

Spec: §05.09 target-bob-forecast.
"""

from __future__ import annotations

from decimal import Decimal


def compute_forecast_amount(
    *,
    tcv: Decimal | None,
    probability_pct: int,
    has_promise: bool,
    close_outcome: str | None,
) -> Decimal:
    """Mirror of OpportunityService._upsert_forecast math, for unit testing."""
    if close_outcome == "lost" or tcv is None:
        return Decimal("0")
    if close_outcome in ("won", "won_provisional"):
        return tcv
    if has_promise:
        return (tcv * probability_pct) / 100
    return Decimal("0")


def test_lost_returns_zero() -> None:
    assert compute_forecast_amount(
        tcv=Decimal("100000"), probability_pct=80, has_promise=True, close_outcome="lost"
    ) == 0


def test_no_tcv_returns_zero() -> None:
    assert compute_forecast_amount(
        tcv=None, probability_pct=80, has_promise=True, close_outcome=None
    ) == 0


def test_hard_won_returns_full_tcv() -> None:
    assert compute_forecast_amount(
        tcv=Decimal("100000"), probability_pct=100, has_promise=True, close_outcome="won"
    ) == Decimal("100000")


def test_provisional_won_returns_full_tcv() -> None:
    """Provisional Closed-Won projects revenue at 100% — per §05.06 Devil's Advocate finding D."""
    assert compute_forecast_amount(
        tcv=Decimal("100000"), probability_pct=70, has_promise=True, close_outcome="won_provisional"
    ) == Decimal("100000")


def test_no_promise_returns_zero() -> None:
    """Iron Rule / FR-T-06 — only opportunities with promise contribute."""
    assert compute_forecast_amount(
        tcv=Decimal("100000"), probability_pct=80, has_promise=False, close_outcome=None
    ) == 0


def test_promise_weighted_by_probability() -> None:
    assert compute_forecast_amount(
        tcv=Decimal("100000"), probability_pct=40, has_promise=True, close_outcome=None
    ) == Decimal("40000")


def test_zero_probability_returns_zero() -> None:
    assert compute_forecast_amount(
        tcv=Decimal("100000"), probability_pct=0, has_promise=True, close_outcome=None
    ) == 0
