"""Account revenue must be bounded to its NUMERIC(18,2) column.

Regression: updating Revenue in Edit Account with an out-of-range value
overflowed at the DB and surfaced as HTTP 500. The schema now bounds it
(max_digits=18, decimal_places=2) so bad input is a clean 422 at validation.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from pydantic import ValidationError

from src.schemas.account import AccountUpdate


def test_revenue_at_column_max_is_accepted() -> None:
    # 16 integer digits + 2 decimals = 18 total → the exact NUMERIC(18,2) ceiling.
    m = AccountUpdate(public_revenue_usd=Decimal("9999999999999999.99"))
    assert m.public_revenue_usd == Decimal("9999999999999999.99")


def test_revenue_none_is_allowed() -> None:
    assert AccountUpdate(public_revenue_usd=None).public_revenue_usd is None


@pytest.mark.parametrize(
    "value",
    [
        Decimal("10000000000000000"),  # 17 integer digits → would overflow the column
        Decimal("1E20"),               # scientific-notation blow-up
        Decimal("-1"),                 # negative revenue
    ],
)
def test_out_of_range_revenue_is_rejected_at_validation(value: Decimal) -> None:
    # Previously these reached the DB and 500'd; now they fail closed as 422.
    with pytest.raises(ValidationError):
        AccountUpdate(public_revenue_usd=value)
