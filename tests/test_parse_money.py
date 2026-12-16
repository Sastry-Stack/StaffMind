"""Money out of a CSV cell.

Every imported lead had a blank value because the extract never selected
D365's `budgetamount`. Once it did, the value still has to survive a
spreadsheet round-trip: a file opened in Excel on the way here is the normal
case, and "$150,000.00" must not silently become nothing.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from src.services.dynamics_migration import parse_money


@pytest.mark.parametrize("raw,expected", [
    ("150000", Decimal("150000")),
    ("$150,000.00", Decimal("150000.00")),     # Excel round-trip
    ("1,50,000", Decimal("150000")),           # Indian grouping
    ("  2500  ", Decimal("2500")),
    ("USD 7500", Decimal("7500")),             # currency code in the cell
    ("12.50", Decimal("12.50")),
    ("-500", Decimal("-500")),                 # a negative is data, not junk
    ("0", Decimal("0")),                       # zero is a real budget
])
def test_real_shapes_parse(raw, expected):
    assert parse_money(raw) == expected


@pytest.mark.parametrize("raw", ["", "   ", None, "abc", "N/A", "-", ".", "--"])
def test_junk_is_none_not_an_exception(raw):
    """A record with an unreadable amount is still worth importing — losing the
    row over a field a seller can retype in seconds would be the worse trade."""
    assert parse_money(raw) is None


def test_zero_is_not_confused_with_absent():
    """`if amount:` would treat a real zero budget as missing. The parser must
    return Decimal("0"), and callers must test against None."""
    assert parse_money("0") == Decimal("0")
    assert parse_money("0") is not None
    assert parse_money("") is None


def test_a_decimal_passes_through_unchanged():
    d = Decimal("42.42")
    assert parse_money(d) is d


def test_it_never_raises_on_anything_a_csv_can_hold():
    for raw in ["1.2.3", "£", "()", "1e5", "∞", "12,", ",12", "--5", "0x10"]:
        parse_money(raw)  # must not raise
