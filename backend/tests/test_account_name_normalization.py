
from __future__ import annotations

import pytest

from src.services.account_service import normalize_name


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Blue Ocean Hotels, LLC", "blue ocean hotels"),
        ("Blue Ocean Hotels", "blue ocean hotels"),
        ("Irving Materials, Inc.", "irving materials"),
        ("KOALA SOFTWARE, LLC", "koala software"),
        ("Golden 1 Credit Union.", "golden 1 credit union"),
        ("Ross Stores Inc.,", "ross stores"),
        ("Hurix Systems Private Limited", "hurix systems private"),
        ("Schneider Downs", "schneider downs"),
    ],
)
def test_normalize_name_peels_punctuation_not_just_whitespace(raw, expected):
    assert normalize_name(raw) == expected


def test_normalization_does_not_collapse_distinct_companies():
    assert normalize_name("Carnival Corporation") != normalize_name("Carnival Cruise")
    assert normalize_name("Schneider Downs") != normalize_name("Schneider")


def test_a_comma_variant_and_its_twin_now_share_one_normalized_key():
    assert normalize_name("Blue Ocean Hotels, LLC") == normalize_name("Blue Ocean Hotels")
