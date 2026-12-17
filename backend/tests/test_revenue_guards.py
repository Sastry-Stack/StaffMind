
from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from src.core.exceptions import Validation
from src.services.revenue_guards import (
    downsize_reduction_pct,
    fiscal_year_bounds,
    in_fiscal_year,
    requires_exec_approval,
)


class TestDownsizeReduction:
    def test_reduction_pct_computed(self) -> None:
        assert downsize_reduction_pct(Decimal("100"), Decimal("75")) == 25.0

    def test_increase_is_negative_reduction(self) -> None:
        assert downsize_reduction_pct(Decimal("100"), Decimal("120")) == -20.0

    def test_zero_prior_returns_none(self) -> None:
        assert downsize_reduction_pct(Decimal("0"), Decimal("50")) is None

    def test_negative_prior_returns_none(self) -> None:
        assert downsize_reduction_pct(Decimal("-10"), Decimal("5")) is None

    def test_non_numeric_prior_fails_closed(self) -> None:
        with pytest.raises(Validation):
            downsize_reduction_pct("not-a-number", Decimal("50"))  # type: ignore[arg-type]

    def test_non_numeric_new_fails_closed(self) -> None:
        with pytest.raises(Validation):
            downsize_reduction_pct(Decimal("100"), object())  # type: ignore[arg-type]

    def test_none_amount_fails_closed(self) -> None:
        with pytest.raises(Validation):
            downsize_reduction_pct(None, Decimal("50"))  # type: ignore[arg-type]


class TestExecApprovalThreshold:
    def test_above_threshold_requires_approval(self) -> None:
        assert requires_exec_approval(30.0, 25.0) is True

    def test_at_threshold_does_not_require(self) -> None:
        assert requires_exec_approval(25.0, 25.0) is False

    def test_below_threshold_does_not_require(self) -> None:
        assert requires_exec_approval(10.0, 25.0) is False

    def test_none_reduction_does_not_require(self) -> None:
        assert requires_exec_approval(None, 25.0) is False

    def test_increase_does_not_require(self) -> None:
        assert requires_exec_approval(-20.0, 25.0) is False


class TestFiscalYearBounds:
    def test_january_start_is_calendar_year(self) -> None:
        start, end = fiscal_year_bounds(2026, start_month=1)
        assert start == date(2026, 1, 1)
        assert end == date(2027, 1, 1)

    def test_april_start(self) -> None:
        start, end = fiscal_year_bounds(2026, start_month=4)
        assert start == date(2026, 4, 1)
        assert end == date(2027, 4, 1)

    def test_invalid_month_fails_closed(self) -> None:
        with pytest.raises(Validation):
            fiscal_year_bounds(2026, start_month=13)
        with pytest.raises(Validation):
            fiscal_year_bounds(2026, start_month=0)


class TestInFiscalYear:
    def test_datetime_inside(self) -> None:
        dt = datetime(2026, 7, 2, 12, 0, tzinfo=UTC)
        assert in_fiscal_year(dt, 2026) is True

    def test_datetime_prior_year_excluded(self) -> None:
        dt = datetime(2024, 11, 5, tzinfo=UTC)
        assert in_fiscal_year(dt, 2026) is False

    def test_date_inside(self) -> None:
        assert in_fiscal_year(date(2026, 12, 31), 2026) is True

    def test_none_excluded(self) -> None:
        assert in_fiscal_year(None, 2026) is False

    def test_fiscal_boundary_with_april_start(self) -> None:
        assert in_fiscal_year(date(2026, 3, 31), 2026, start_month=4) is False
        assert in_fiscal_year(date(2026, 3, 31), 2025, start_month=4) is True
        assert in_fiscal_year(date(2026, 4, 1), 2026, start_month=4) is True


class TestFiscalYearAndPeriod:
    def test_jan_start(self) -> None:
        from src.services.revenue_guards import fiscal_year_and_period
        assert fiscal_year_and_period(date(2026, 1, 15), 1) == (2026, 1)
        assert fiscal_year_and_period(date(2026, 12, 31), 1) == (2026, 12)

    def test_april_start(self) -> None:
        from src.services.revenue_guards import fiscal_year_and_period
        assert fiscal_year_and_period(date(2026, 4, 1), 4) == (2026, 1)
        assert fiscal_year_and_period(date(2026, 3, 31), 4) == (2025, 12)
