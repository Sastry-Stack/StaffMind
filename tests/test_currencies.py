"""A currency arrives as a NAME and must leave as a CODE.

2026-09-09, from a real import: the leads file died 486 rows deep on

    StringDataRightTruncationError: value too long for type character(3)

because Dynamics exports the currency's display name — "US Dollar" — and every
currency column here is three characters.

The opportunity path was the dangerous one. It did `[:3].upper()`, which does
not raise: it stored **"US "** and filed the deal in a currency that does not
exist. A truncation that fails is a bad row you can see; a truncation that
succeeds is a wrong number in the revenue book, and nobody finds it until a
total disagrees with reality.

So: code or name in, code out — and a value we cannot read is REFUSED, which is
the one place this module deliberately differs from
`countries.canonical_country`. A country is a label on an account, so an
unrecognised spelling is kept. A currency is a UNIT: it is what makes 250,000
mean something. Keeping an unreadable one would either store garbage in three
characters or drop the unit and keep the number — and a number whose unit was
silently discarded still sums.
"""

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
        ("US Dollar", "USD"),        # exactly what the org's export writes
        ("us dollar", "USD"),
        ("US DOLLAR", "USD"),
        ("US Dollars", "USD"),       # the plural a person types
        ("USD", "USD"),              # a code still works
        ("usd", "USD"),
        ("Indian Rupee", "INR"),
        ("British Pound", "GBP"),
        ("Pound Sterling", "GBP"),   # the other name for the same thing
        ("Euro", "EUR"),
        ("UAE Dirham", "AED"),
        ("Japanese Yen", "JPY"),
    ],
)
def test_a_name_or_a_code_becomes_a_code(given: str, want: str):
    assert canonical_currency(given) == want


def test_every_code_and_name_on_the_list_resolves():
    """Round-trip over all 156, because the failure mode was a value that
    LOOKED handled: `[:3]` produced three characters for every input, so
    nothing downstream could tell a code from a truncated name."""
    for code, name in ISO_4217.items():
        assert canonical_currency(code) == code
        assert canonical_currency(name) == code
        assert canonical_currency(name.upper()) == code, name


def test_every_alias_points_at_a_real_code():
    missing = sorted({c for c in ALIASES.values() if c not in ISO_4217})
    assert not missing, f"aliases point at unknown codes: {missing}"


@pytest.mark.parametrize("ambiguous", ["Dollar", "Peso", "Krone", "Rupee", "Franc"])
def test_an_ambiguous_name_is_refused_rather_than_guessed(ambiguous: str):
    """"Dollar" is US, Australian, Canadian, Singapore, Hong Kong and more.
    Guessing would misprice the deal by whatever the FX gap is, and the number
    would look perfectly reasonable on screen."""
    with pytest.raises(UnknownCurrency):
        canonical_currency(ambiguous)


@pytest.mark.parametrize("bad", ["Klingon Credit", "US", "$$$", "12"])
def test_an_unreadable_currency_is_refused_not_truncated(bad: str):
    with pytest.raises(UnknownCurrency):
        canonical_currency(bad)


def test_the_refusal_says_what_to_do():
    """The old failure was a wall of SQL. This one has to be actionable by
    whoever exported the sheet."""
    with pytest.raises(UnknownCurrency) as exc:
        canonical_currency("Klingon Credit")
    msg = str(exc.value)
    assert "Klingon Credit" in msg          # names the offending value
    assert "USD" in msg and "US Dollar" in msg  # shows both accepted forms


@pytest.mark.parametrize("blank", [None, "", "   "])
def test_nothing_stated_is_absent_rather_than_a_default(blank):
    """None, not "USD". The two callers do different, correct things with
    absence — a lead keeps NULL ("inherit the region default at convert"), an
    opportunity takes its REGION's declared default — and neither can decide
    that if this function has already guessed."""
    assert canonical_currency(blank) is None


def test_no_code_can_be_longer_than_the_column():
    """Every currency column in the schema is 3 characters. A code that isn't
    would reintroduce the original crash."""
    assert all(len(c) == 3 for c in ISO_4217)
