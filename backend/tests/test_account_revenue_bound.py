
from __future__ import annotations

from decimal import Decimal

import pytest
from pydantic import ValidationError

from src.schemas.account import AccountUpdate


def test_revenue_at_column_max_is_accepted() -> None:
    m = AccountUpdate(public_revenue_usd=Decimal("9999999999999999.99"))
    assert m.public_revenue_usd == Decimal("9999999999999999.99")


def test_revenue_none_is_allowed() -> None:
    assert AccountUpdate(public_revenue_usd=None).public_revenue_usd is None


@pytest.mark.parametrize(
    "value",
    [
        Decimal("10000000000000000"),
        Decimal("1E20"),
        Decimal("-1"),
    ],
)
def test_out_of_range_revenue_is_rejected_at_validation(value: Decimal) -> None:
    with pytest.raises(ValidationError):
        AccountUpdate(public_revenue_usd=value)
