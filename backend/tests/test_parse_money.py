
from __future__ import annotations

from decimal import Decimal

import pytest

from src.services.dynamics_migration import parse_money


@pytest.mark.parametrize("raw,expected", [
    ("150000", Decimal("150000")),
    ("$150,000.00", Decimal("150000.00")),
    ("1,50,000", Decimal("150000")),
    ("  2500  ", Decimal("2500")),
    ("USD 7500", Decimal("7500")),
    ("12.50", Decimal("12.50")),
    ("-500", Decimal("-500")),
    ("0", Decimal("0")),
])
def test_real_shapes_parse(raw, expected):
    assert parse_money(raw) == expected


@pytest.mark.parametrize("raw", ["", "   ", None, "abc", "N/A", "-", ".", "--"])
def test_junk_is_none_not_an_exception(raw):
    assert parse_money(raw) is None


def test_zero_is_not_confused_with_absent():
    assert parse_money("0") == Decimal("0")
    assert parse_money("0") is not None
    assert parse_money("") is None


def test_a_decimal_passes_through_unchanged():
    d = Decimal("42.42")
    assert parse_money(d) is d


def test_it_never_raises_on_anything_a_csv_can_hold():
    for raw in ["1.2.3", "£", "()", "1e5", "∞", "12,", ",12", "--5", "0x10"]:
        parse_money(raw)
