"""A card must not print $0 for money nobody has entered.

THE BUG
-------
Per-requirement figures were already honest: no rates ⇒ every figure is None,
"no rates yet", never zero. The ROLL-UP threw that away. `_empty_money` seeded
each total at `Decimal("0")` and the loop added only the values it had, so an
account whose three T&M requirements have no rates read:

    Monthly billing $0 · One-time hiring fees $0 · Possible monthly profit $0

Three confident zeroes for three unknowns. Only the monthly-profit card
carried a "N requirements have no rates yet" note; the rest said nothing. And
the error runs one way only — understatement — which is the direction nobody
questions.

THE DISTINCTION THAT MAKES IT HARD
----------------------------------
"Unknown" is not the same as "not applicable", and neither is "zero":

  * a Full-Time placement has NO monthly billing — that is the product's
    shape, not a gap, and must not make the card unknown;
  * a T&M requirement with no rates HAS a monthly billing that nobody typed;
  * a fully priced requirement with no won seats bills exactly $0 this month,
    and that is a fact that must survive.

`TYPE_MONEY_SUMS` answers the first, `rolled_value` the other two.

THE THIRD PATH
--------------
An SOW priced but with no duration returns `has_rates=True` with monthly
figures of None. It was therefore counted as neither priced nor unpriced: it
contributed nothing AND did not raise `requirements_without_rates`, so a card
could report "$0, 0 requirements without rates" while $120k of open profit sat
in the list underneath. That is why applicability is keyed per FIGURE and not
per requirement.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from src.services import staffing_rules as rules


# --------------------------------------------------------- what applies where


@pytest.mark.parametrize(
    ("staffing_type", "key", "expected"),
    [
        ("tm_consulting", "monthly_billing_won", True),
        ("enterprise_account", "monthly_profit_open", True),
        # The third path: an SOW DOES produce monthly figures (when it has a
        # duration), so a missing one is unknown rather than inapplicable.
        ("sow_package", "monthly_profit_open", True),
        ("full_time", "hiring_fees_won", True),
        # Not applicable — these must never make a card read "unknown".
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
        # A lead has no duration, so an SOW lead offers project profit only.
        ("sow_package", "est_project_profit", True),
        ("sow_package", "est_monthly_profit", False),
        ("full_time", "est_hiring_fees", True),
        ("full_time", "est_monthly_profit", False),
    ],
)
def test_lead_sum_applicability(staffing_type, key, expected):
    assert rules.lead_sum_applicable(staffing_type, key) is expected


# ------------------------------------------------------- unknown vs zero vs sum


def test_nothing_priced_is_unknown_not_zero():
    """The headline case. Three unpriced requirements ⇒ a dash, not $0."""
    assert rules.rolled_value(Decimal("0"), known=0, unknown=3) is None


def test_a_real_zero_survives():
    """The case a naive fix breaks.

    A fully priced requirement with no won seats bills nothing this month.
    That is a measurement, and turning it into "unknown" would be the same
    dishonesty pointing the other way.
    """
    assert rules.rolled_value(Decimal("0"), known=1, unknown=0) == Decimal("0")


def test_an_empty_scope_is_zero_not_unknown():
    """No requirements at all is not a pricing gap — there is nothing to price."""
    assert rules.rolled_value(Decimal("0"), known=0, unknown=0) == Decimal("0")


def test_a_partial_roll_up_still_shows_what_is_known():
    """Hiding a real total because one row is unpriced is its own lie.

    The count of what is missing travels beside it instead, so the card can
    say the number is incomplete rather than pretending it is complete or
    refusing to show it at all.
    """
    assert rules.rolled_value(Decimal("40000"), known=4, unknown=1) == Decimal("40000")


def test_the_type_maps_cover_every_type_the_formulas_know():
    """A new requirement type must not silently price as zero.

    `TYPE_MONEY_SUMS` is consulted per figure; a type missing from it is
    "applicable to nothing", which would put the branch straight back to
    treating its unknowns as $0.
    """
    assert set(rules.TYPE_MONEY_SUMS) == set(rules.TYPE_REQUIRED_MONEY)
    assert set(rules.LEAD_TYPE_SUMS) == set(rules.TYPE_REQUIRED_MONEY)
