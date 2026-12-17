
from __future__ import annotations

import pytest

from src.services.dynamics_migration import relaxed_account_name as r


@pytest.mark.parametrize("a,b", [
    ("Mr Cooper", "Mr. Cooper"),
    ("American Bureau of shipping", "American Bureau of Shipping (ABS)"),
    ("L'Oreal", "LOreal"),
    ("Oil-Dri Corporation", "Oil Dri Corporation"),
    ("Sysco  Foods", "Sysco Foods"),
    ("addus homecare (hls)", "Addus HomeCare"),
])
def test_the_same_company_written_two_ways(a, b):
    assert r(a) == r(b), f"{a!r} and {b!r} should reduce alike"


@pytest.mark.parametrize("a,b", [
    ("Marriot", "Marriott"),
    ("Acme Foods", "Acme Fools"),
    ("Pinacca", "Pinacca ITC"),
    ("Kroger", "Krogers"),
])
def test_different_names_stay_different(a, b):
    assert r(a) != r(b)


def test_a_trailing_parenthetical_is_dropped_but_an_inner_one_is_not():
    assert r("American Bureau of Shipping (ABS)") == "american bureau of shipping"
    assert r("Acme (Global) Holdings") != "acme holdings"


def test_the_ambiguity_this_creates_is_real_and_must_be_refused_by_the_caller():
    assert r("Acme (US)") == r("Acme (UK)") == "acme"


def test_it_never_returns_none_or_crashes_on_junk():
    for name in ["", "   ", "!!!", "(((", "...", "&", "()"]:
        out = r(name)
        assert isinstance(out, str)
    assert r("!!!") == ""
