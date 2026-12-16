"""One country, one spelling — and never a lost country.

`accounts.country` was `String(2)` and held ISO codes. The Dynamics export
writes `Address 1: Country/Region` as "United States", which a 2-character
column can only refuse, so the org's ruling (2026-09-09) was "this needs to
take full name, everywhere in the application". Migration 0074 widens the
column; `canonical_country` is what keeps it from becoming a mess.

The two properties worth protecting are in tension, which is why both are here:

  * NORMALISE, so "US", "U.S.", "USA" and "United States" are one value. A
    column holding all four gives four rows in every group-by, four entries in
    the country filter, and an account list that reads as four markets;
  * NEVER DROP, so an unrecognised spelling is kept as given. A migration must
    not lose an account over the least important field on it, and a human who
    knows what "Freedonia" meant can fix a visible value.
"""

from __future__ import annotations

import pytest

from src.services.countries import (
    ALIASES,
    COUNTRY_MAX,
    ISO_3166_1,
    canonical_country,
    country_names,
)


# ── normalising ──────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("given", "want"),
    [
        ("US", "United States"),            # the alpha-2 code we used to store
        ("us", "United States"),            # any casing
        ("USA", "United States"),           # the alias people type
        ("U.S.A.", "United States"),        # punctuated
        ("u s a", "United States"),         # already de-punctuated
        ("United States", "United States"), # the canonical name, unchanged
        ("united states of america", "United States"),
        ("  United   States  ", "United States"),  # whitespace anywhere
        ("GB", "United Kingdom"),
        ("UK", "United Kingdom"),
        ("England", "United Kingdom"),      # a nation, not a country code
        ("Holland", "Netherlands"),
        ("UAE", "United Arab Emirates"),
        ("Ivory Coast", "Côte d'Ivoire"),
        ("cote d ivoire", "Côte d'Ivoire"), # the ASCII spelling an export writes
        ("Curacao", "Curaçao"),
        ("IN", "India"),
        ("India", "India"),
    ],
)
def test_one_country_one_spelling(given: str, want: str):
    assert canonical_country(given) == want


def test_every_iso_code_round_trips_through_its_own_name():
    """A code in, its name out; that name back in, the same name out.

    Not a tautology: it is what makes migration 0074 idempotent. The data
    migration expands codes to names, and re-running the normaliser over an
    already-migrated column must be a no-op rather than a second
    transformation.
    """
    for code, name in ISO_3166_1.items():
        assert canonical_country(code) == name
        assert canonical_country(name) == name
        # UPPER-CASED, which is the assertion that actually bites: the
        # keep-as-given fallback would return "GUINEA-BISSAU" unchanged, so
        # only a real lookup hit can give back the canonical casing.
        #
        # This is not hypothetical. `_BY_NAME` was keyed on `name.lower()`
        # while lookups went through `_key`, which turns a hyphen into a
        # space — so every punctuated name ("Guinea-Bissau", "Timor-Leste",
        # "Bosnia-Herzegovina Convertible Mark" in the currency twin) missed
        # the map entirely. The same-case assertion above passed anyway,
        # because the fallback happened to return the identical string.
        assert canonical_country(name.upper()) == name, name


def test_every_alias_points_at_a_country_that_exists():
    """An alias pointing at a code the list lacks raises a KeyError on a value
    a USER TYPED. It happened while building this: the country list was parsed
    with a single-quote-only regex, "Côte d'Ivoire" is double-quoted because of
    its apostrophe, so CI was missing — and "Ivory Coast" then crashed."""
    missing = sorted({c for c in ALIASES.values() if c not in ISO_3166_1})
    assert not missing, f"aliases point at unknown codes: {missing}"


def test_the_alias_list_never_guesses_between_two_countries():
    """"Korea" is two countries, and picking one would put an account in the
    wrong one. Ambiguous names stay unrecognised — kept as typed, and a human
    resolves them. Same rule the lead status map follows for "Working"."""
    assert "korea" not in ALIASES
    assert canonical_country("Korea") == "Korea"


# ── never dropping ───────────────────────────────────────────────────────────


def test_an_unrecognised_country_is_kept_as_given():
    """The alternative is refusing the row, which loses a whole account over
    its country, or silently blanking it, which loses the only record of what
    the source said."""
    assert canonical_country("Freedonia") == "Freedonia"
    assert canonical_country("Yugoslavia") == "Yugoslavia"


def test_an_unrecognised_value_is_capped_at_the_column_width():
    """`_opt` deliberately does not truncate — an over-long value fails its row
    with the length named. So the cap belongs HERE, or a 300-character cell in
    a country column becomes a failed account import."""
    got = canonical_country("Q" * 400)
    assert got is not None
    assert len(got) == COUNTRY_MAX


def test_the_column_is_wide_enough_for_every_real_name():
    """The cap must not be able to truncate a country the list itself knows —
    that would store a name no filter can match."""
    assert max(len(n) for n in ISO_3166_1.values()) < COUNTRY_MAX


@pytest.mark.parametrize("blank", [None, "", "   ", "\t"])
def test_nothing_stated_is_absent_rather_than_a_word(blank):
    """NULL, not "unknown" or "" — a country nobody stated must not become its
    own value in a filter, sitting there looking like a place."""
    assert canonical_country(blank) is None


# ── the vocabulary ───────────────────────────────────────────────────────────


def test_the_picker_vocabulary_is_the_canonical_names_sorted():
    names = country_names()
    assert names == sorted(set(ISO_3166_1.values()))
    assert "United States" in names
    # No codes leak into a list a human reads.
    assert not [n for n in names if len(n) == 2]
