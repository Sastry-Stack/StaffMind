"""Revenue guard helpers — fail-closed gate math and fiscal-period bounds.

Pure module (no DB, no service imports). This is the seed of the RD §I
Formula Library discipline: period and gate math live in exactly one place;
services call these helpers and never re-derive them.

Fail-closed rule (F-05): a value that cannot be evaluated REJECTS the
operation with Validation. The legacy `except (TypeError, ValueError): pass`
pattern — which silently skipped the Executive-Sponsor quota gate on any
conversion error — is forbidden.
"""

from __future__ import annotations

from datetime import date, datetime

from src.core.exceptions import Validation


def downsize_reduction_pct(prior_amount: object, new_amount: object) -> float | None:
    """Percentage reduction from prior to new. None when there is no positive
    prior baseline to judge against. Raises Validation on non-numeric input —
    never silently skips (F-05)."""
    try:
        prior = float(prior_amount)  # type: ignore[arg-type]
        new = float(new_amount)  # type: ignore[arg-type]
    except (TypeError, ValueError) as exc:
        raise Validation(
            "Target amounts must be numeric — cannot evaluate the reduction gate.",
        ) from exc
    if prior <= 0:
        return None
    return (prior - new) / prior * 100


def requires_exec_approval(reduction_pct: float | None, threshold_pct: float) -> bool:
    """True when the reduction exceeds the approval threshold (strictly)."""
    if reduction_pct is None:
        return False
    return reduction_pct > threshold_pct


def fiscal_year_bounds(fiscal_year: int, start_month: int = 1) -> tuple[date, date]:
    """[start, end) date bounds of a fiscal year that begins in `start_month`
    of the labeled calendar year (BR-T-02). Raises Validation on a bad month."""
    if not 1 <= start_month <= 12:
        raise Validation(f"fiscal_year_start_month must be 1..12, got {start_month}.")
    start = date(fiscal_year, start_month, 1)
    end = date(fiscal_year + 1, start_month, 1)
    return start, end


# NOTE: frontend/src/pages/Forecasting.tsx `currentFiscalPeriod` deliberately
# MIRRORS fiscal_year_and_period for one purpose only — picking the period
# selector's default on first render (no financial number is computed client
# side). Its parity is locked by Forecasting.fiscalPeriod.test.ts; if the
# derivation below ever changes, update the mirror + its test in lockstep.
def fiscal_year_and_period(
    value: datetime | date, start_month: int = 1
) -> tuple[int, int]:
    """Map a date to (fiscal_year_label, fiscal_period) where the fiscal year
    begins in `start_month`. fiscal_period is a 1..12 month index within the
    fiscal year (period 1 = start_month). Consistent with `fiscal_year_bounds`:
    a date in [date(fy, start_month, 1), date(fy+1, start_month, 1)) belongs to
    fiscal year fy. Actuals (Ledger 4) are keyed by opportunity x fiscal
    period (RD §H); this is the one place that derivation lives."""
    if not 1 <= start_month <= 12:
        raise Validation(f"fiscal_year_start_month must be 1..12, got {start_month}.")
    day = value.date() if isinstance(value, datetime) else value
    fy = day.year if day.month >= start_month else day.year - 1
    period = ((day.month - start_month) % 12) + 1
    return fy, period


def in_fiscal_year(value: datetime | date | None, fiscal_year: int, start_month: int = 1) -> bool:
    """Whether a datetime/date falls inside the fiscal year. None → False
    (an undated fact never silently counts toward a period — F-03)."""
    if value is None:
        return False
    day = value.date() if isinstance(value, datetime) else value
    start, end = fiscal_year_bounds(fiscal_year, start_month)
    return start <= day < end
