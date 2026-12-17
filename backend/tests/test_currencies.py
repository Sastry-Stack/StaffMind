
from __future__ import annotations

import pytest

from src.services.currencies import (
    ALIASES,
    ISO_4217,
    UnknownCurrency,
    canonical_currency,
)


@pytest.mark.parametrize(
    ("given", "want"),
    [
        ("US Dollar", "USD"),
        ("us dollar", "USD"),
        ("US DOLLAR", "USD"),
        ("US Dollars", "USD"),
        ("USD", "USD"),
        ("usd", "USD"),
        ("Indian Rupee", "INR"),
        ("British Pound", "GBP"),
        ("Pound Sterling", "GBP"),
        ("Euro", "EUR"),
        ("UAE Dirham", "AED"),
        ("Japanese Yen", "JPY"),
    ],
)
def test_a_name_or_a_code_becomes_a_code(given: str, want: str):
    assert canonical_currency(given) == want


def test_every_code_and_name_on_the_list_resolves():
    for code, name in ISO_4217.items():
        assert canonical_currency(code) == code
        assert canonical_currency(name) == code
        assert canonical_currency(name.upper()) == code, name


def test_every_alias_points_at_a_real_code():
    missing = sorted({c for c in ALIASES.values() if c not in ISO_4217})
    assert not missing, f"aliases point at unknown codes: {missing}"


@pytest.mark.parametrize("ambiguous", ["Dollar", "Peso", "Krone", "Rupee", "Franc"])
def test_an_ambiguous_name_is_refused_rather_than_guessed(ambiguous: str):
    with pytest.raises(UnknownCurrency):
        canonical_currency(ambiguous)


@pytest.mark.parametrize("bad", ["Klingon Credit", "US", "$$$", "12"])
def test_an_unreadable_currency_is_refused_not_truncated(bad: str):
    with pytest.raises(UnknownCurrency):
        canonical_currency(bad)


def test_the_refusal_says_what_to_do():
    with pytest.raises(UnknownCurrency) as exc:
        canonical_currency("Klingon Credit")
    msg = str(exc.value)
    assert "Klingon Credit" in msg
    assert "USD" in msg and "US Dollar" in msg


@pytest.mark.parametrize("blank", [None, "", "   "])
def test_nothing_stated_is_absent_rather_than_a_default(blank):
    assert canonical_currency(blank) is None


def test_no_code_can_be_longer_than_the_column():
    assert all(len(c) == 3 for c in ISO_4217)
