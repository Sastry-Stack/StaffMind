
from __future__ import annotations

import pytest

from src.services.countries import (
    ALIASES,
    COUNTRY_MAX,
    ISO_3166_1,
    canonical_country,
    country_names,
)


@pytest.mark.parametrize(
    ("given", "want"),
    [
        ("US", "United States"),
        ("us", "United States"),
        ("USA", "United States"),
        ("U.S.A.", "United States"),
        ("u s a", "United States"),
        ("United States", "United States"),
        ("united states of america", "United States"),
        ("  United   States  ", "United States"),
        ("GB", "United Kingdom"),
        ("UK", "United Kingdom"),
        ("England", "United Kingdom"),
        ("Holland", "Netherlands"),
        ("UAE", "United Arab Emirates"),
        ("Ivory Coast", "Côte d'Ivoire"),
        ("cote d ivoire", "Côte d'Ivoire"),
        ("Curacao", "Curaçao"),
        ("IN", "India"),
        ("India", "India"),
    ],
)
def test_one_country_one_spelling(given: str, want: str):
    assert canonical_country(given) == want


def test_every_iso_code_round_trips_through_its_own_name():
    for code, name in ISO_3166_1.items():
        assert canonical_country(code) == name
        assert canonical_country(name) == name
        assert canonical_country(name.upper()) == name, name


def test_every_alias_points_at_a_country_that_exists():
    missing = sorted({c for c in ALIASES.values() if c not in ISO_3166_1})
    assert not missing, f"aliases point at unknown codes: {missing}"


def test_the_alias_list_never_guesses_between_two_countries():
    assert "korea" not in ALIASES
    assert canonical_country("Korea") == "Korea"


def test_an_unrecognised_country_is_kept_as_given():
    assert canonical_country("Freedonia") == "Freedonia"
    assert canonical_country("Yugoslavia") == "Yugoslavia"


def test_an_unrecognised_value_is_capped_at_the_column_width():
    got = canonical_country("Q" * 400)
    assert got is not None
    assert len(got) == COUNTRY_MAX


def test_the_column_is_wide_enough_for_every_real_name():
    assert max(len(n) for n in ISO_3166_1.values()) < COUNTRY_MAX


@pytest.mark.parametrize("blank", [None, "", "   ", "\t"])
def test_nothing_stated_is_absent_rather_than_a_word(blank):
    assert canonical_country(blank) is None


def test_the_picker_vocabulary_is_the_canonical_names_sorted():
    names = country_names()
    assert names == sorted(set(ISO_3166_1.values()))
    assert "United States" in names
    assert not [n for n in names if len(n) == 2]
