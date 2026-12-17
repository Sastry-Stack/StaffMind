
from __future__ import annotations

from decimal import Decimal

import pytest

from src.services import staffing_rules as rules


@pytest.mark.parametrize(
    ("staffing_type", "key", "expected"),
    [
        ("tm_consulting", "monthly_billing_won", True),
        ("enterprise_account", "monthly_profit_open", True),
        ("sow_package", "monthly_profit_open", True),
        ("full_time", "hiring_fees_won", True),
        ("full_time", "monthly_billing_won", False),
        ("tm_consulting", "hiring_fees_won", False),
        ("sow_package", "hiring_fees_open", False),
        (None, "monthly_billing_won", False),
        ("nonsense", "monthly_billing_won", False),
    ],
)
def test_money_sum_applicability(staffing_type, key, expected):
    assert rules.money_sum_applicable(staffing_type, key) is expected


@pytest.mark.parametrize(
    ("staffing_type", "key", "expected"),
    [
        ("tm_consulting", "est_monthly_profit", True),
        ("sow_package", "est_project_profit", True),
        ("sow_package", "est_monthly_profit", False),
        ("full_time", "est_hiring_fees", True),
        ("full_time", "est_monthly_profit", False),
    ],
)
def test_lead_sum_applicability(staffing_type, key, expected):
    assert rules.lead_sum_applicable(staffing_type, key) is expected


def test_nothing_priced_is_unknown_not_zero():
    assert rules.rolled_value(Decimal("0"), known=0, unknown=3) is None


def test_a_real_zero_survives():
    assert rules.rolled_value(Decimal("0"), known=1, unknown=0) == Decimal("0")


def test_an_empty_scope_is_zero_not_unknown():
    assert rules.rolled_value(Decimal("0"), known=0, unknown=0) == Decimal("0")


def test_a_partial_roll_up_still_shows_what_is_known():
    assert rules.rolled_value(Decimal("40000"), known=4, unknown=1) == Decimal("40000")


def test_the_type_maps_cover_every_type_the_formulas_know():
    assert set(rules.TYPE_MONEY_SUMS) == set(rules.TYPE_REQUIRED_MONEY)
    assert set(rules.LEAD_TYPE_SUMS) == set(rules.TYPE_REQUIRED_MONEY)
