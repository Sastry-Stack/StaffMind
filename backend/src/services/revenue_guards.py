
from __future__ import annotations

from datetime import date, datetime

from src.core.exceptions import Validation


def downsize_reduction_pct(prior_amount: object, new_amount: object) -> float | None:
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
    if reduction_pct is None:
        return False
    return reduction_pct > threshold_pct


def fiscal_year_bounds(fiscal_year: int, start_month: int = 1) -> tuple[date, date]:
    if not 1 <= start_month <= 12:
        raise Validation(f"fiscal_year_start_month must be 1..12, got {start_month}.")
    start = date(fiscal_year, start_month, 1)
    end = date(fiscal_year + 1, start_month, 1)
    return start, end


def fiscal_year_and_period(
    value: datetime | date, start_month: int = 1
) -> tuple[int, int]:
    if not 1 <= start_month <= 12:
        raise Validation(f"fiscal_year_start_month must be 1..12, got {start_month}.")
    day = value.date() if isinstance(value, datetime) else value
    fy = day.year if day.month >= start_month else day.year - 1
    period = ((day.month - start_month) % 12) + 1
    return fy, period


def in_fiscal_year(value: datetime | date | None, fiscal_year: int, start_month: int = 1) -> bool:
    if value is None:
        return False
    day = value.date() if isinstance(value, datetime) else value
    start, end = fiscal_year_bounds(fiscal_year, start_month)
    return start <= day < end
