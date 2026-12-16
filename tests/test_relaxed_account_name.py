"""Relaxed account-name matching (2026-08-20).

A real export disagrees with a StaffMind about punctuation, not about identity:
"Mr Cooper" vs "Mr. Cooper", "American Bureau of shipping" vs "American Bureau
of Shipping (ABS)". Four contacts were refused over exactly that, so
`_resolve_account_id` gained a second, looser attempt.

Relaxation is LOSSY, and these tests pin both halves of that bargain: what it
must match, and what it must never quietly merge.
"""

from __future__ import annotations

import pytest

from src.services.dynamics_migration import relaxed_account_name as r


@pytest.mark.parametrize("a,b", [
    ("Mr Cooper", "Mr. Cooper"),                                     # the real case
    ("American Bureau of shipping", "American Bureau of Shipping (ABS)"),
    ("L'Oreal", "LOreal"),                                           # apostrophe
    ("Oil-Dri Corporation", "Oil Dri Corporation"),                  # hyphen
    ("Sysco  Foods", "Sysco Foods"),                                 # doubled space
    ("addus homecare (hls)", "Addus HomeCare"),                      # trailing qualifier
])
def test_the_same_company_written_two_ways(a, b):
    assert r(a) == r(b), f"{a!r} and {b!r} should reduce alike"


@pytest.mark.parametrize("a,b", [
    ("Marriot", "Marriott"),          # a TYPO is not punctuation — must not merge
    ("Acme Foods", "Acme Fools"),
    ("Pinacca", "Pinacca ITC"),
    ("Kroger", "Krogers"),
])
def test_different_names_stay_different(a, b):
    """Loosening punctuation must not become fuzzy matching. A missing letter
    is a different name, and merging those would file records under the wrong
    company."""
    assert r(a) != r(b)


def test_a_trailing_parenthetical_is_dropped_but_an_inner_one_is_not():
    """"(ABS)" at the end is an abbreviation of the same name. A parenthetical
    in the MIDDLE is part of how the company writes itself, so removing it
    would change the name rather than tidy it."""
    assert r("American Bureau of Shipping (ABS)") == "american bureau of shipping"
    assert r("Acme (Global) Holdings") != "acme holdings"


def test_the_ambiguity_this_creates_is_real_and_must_be_refused_by_the_caller():
    """The reason `_resolve_account_id` accepts a relaxed hit only when exactly
    ONE account matches: these two distinct companies reduce to the same key.
    If this ever stops being true, the caller's exactly-one rule can be
    revisited — until then it is load-bearing."""
    assert r("Acme (US)") == r("Acme (UK)") == "acme"


def test_it_never_returns_none_or_crashes_on_junk():
    for name in ["", "   ", "!!!", "(((", "...", "&", "()"]:
        out = r(name)
        assert isinstance(out, str)
    # An all-punctuation name reduces to nothing, which the caller treats as
    # "no usable name" rather than matching every account with a blank key.
    assert r("!!!") == ""
