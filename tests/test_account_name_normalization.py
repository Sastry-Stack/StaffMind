"""Account name normalization peels punctuation, not just whitespace.

Pure unit tests — no database, no actor. The rule they pin is the one that
decides whether a D365 contact or lead finds its account at all:
`normalize_name` is the exact-match key the importer resolves a company on.

The bug (found 2026-08-31 auditing the D365 load): the suffix pattern required
WHITESPACE before a corporate suffix, so the far more common
"Blue Ocean Hotels, LLC" peeled "LLC" and left the comma —
"blue ocean hotels," — which does not equal the "blue ocean hotels" of its own
twin record. Companies written that way imported their people UNPARENTED or
grew a duplicate account. 27 of 1,002 live accounts carried the artifact.

SQL mirror + backfill: alembic 0069_normalize_name_punctuation.
"""

from __future__ import annotations

import pytest

from src.services.account_service import normalize_name


# ---------------------------------------------------------- 3. normalization
@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        # The bug, exactly: a comma before the suffix stranded the comma.
        ("Blue Ocean Hotels, LLC", "blue ocean hotels"),
        ("Blue Ocean Hotels", "blue ocean hotels"),
        ("Irving Materials, Inc.", "irving materials"),
        ("KOALA SOFTWARE, LLC", "koala software"),
        # Trailing punctuation with no suffix at all.
        ("Golden 1 Credit Union.", "golden 1 credit union"),
        # Punctuation AFTER the suffix hid the suffix from the old pattern.
        ("Ross Stores Inc.,", "ross stores"),
        # Chained suffix still resolves.
        ("Hurix Systems Private Limited", "hurix systems private"),
        # Unchanged: no suffix, no punctuation, nothing to peel.
        ("Schneider Downs", "schneider downs"),
    ],
)
def test_normalize_name_peels_punctuation_not_just_whitespace(raw, expected):
    assert normalize_name(raw) == expected


def test_normalization_does_not_collapse_distinct_companies():
    """The suffix list is deliberately NOT widened.

    Adding "corp"/"co"/"company" would fix nothing this bug caused and would
    merge companies that are genuinely different."""
    assert normalize_name("Carnival Corporation") != normalize_name("Carnival Cruise")
    assert normalize_name("Schneider Downs") != normalize_name("Schneider")


def test_a_comma_variant_and_its_twin_now_share_one_normalized_key():
    """The property that actually restores account linking."""
    assert normalize_name("Blue Ocean Hotels, LLC") == normalize_name("Blue Ocean Hotels")
