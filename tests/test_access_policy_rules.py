"""Tombstone for `src/core/access_policy.py` — the per-user data-access rules.

Pure: no database, no Redis, no actor, no app. Every assertion here is about
what a policy MEANS, which is the half worth pinning, because the two defaults
in this module are each one character away from a serious bug:

  * "no region grants" must mean EVERY region, or the migration that ships this
    feature is a mass lockout of every existing user;
  * an unrecognised `data_scope` must mean the RESTRICTIVE answer, or a typo in
    a hand-written database row silently grants the widest access there is.

Both directions are asserted below, and so is the asymmetry between them.
"""

from __future__ import annotations

import uuid

import pytest

from src.core.access_policy import (
    ORGANIZATION,
    OWN,
    UNRESTRICTED,
    AccessPolicy,
    deserialize,
    effective_region_ids,
    normalize_scope,
    serialize,
)

R1 = uuid.uuid4()
R2 = uuid.uuid4()
HOME = uuid.uuid4()


# --------------------------------------------------------------- the default


def test_the_default_policy_restricts_nothing():
    """What every user already in the system holds the moment 0095 lands.

    If this ever becomes false, the migration stops being a no-op and starts
    being an outage.
    """
    assert UNRESTRICTED.data_scope == ORGANIZATION
    assert UNRESTRICTED.region_ids == frozenset()
    assert UNRESTRICTED.is_unrestricted
    assert not UNRESTRICTED.restricts_to_own
    assert not UNRESTRICTED.restricts_regions


def test_an_empty_region_set_is_not_a_restriction():
    """THE load-bearing default. Empty means "the role decides", as before.

    The opposite reading — empty means nothing visible — is already in this
    codebase once, in the restricted-partner overlay, where a flagged user with
    no allow-list row gets an empty product and no way out. Once is enough.
    """
    assert not AccessPolicy(region_ids=frozenset()).restricts_regions
    assert AccessPolicy(region_ids=frozenset({R1})).restricts_regions


# ----------------------------------------------------------- scope coercion


@pytest.mark.parametrize("raw", ["organization", "ORGANIZATION", " Organization "])
def test_organization_is_recognised_however_it_is_cased(raw):
    assert normalize_scope(raw) == ORGANIZATION


@pytest.mark.parametrize("raw", ["own", "OWN", " own "])
def test_own_is_recognised_however_it_is_cased(raw):
    assert normalize_scope(raw) == OWN


def test_a_null_scope_is_unrestricted():
    """A row written before this column existed. Nobody decided to restrict
    them, so nothing restricts them."""
    assert normalize_scope(None) == ORGANIZATION


@pytest.mark.parametrize("raw", ["team", "", "orgnization", "all", "none", "0"])
def test_an_unrecognised_scope_fails_closed(raw):
    """THE asymmetry, and the reason it exists.

    NULL means "never set" and is unrestricted. A VALUE this code does not know
    means somebody wrote something, and what they meant is unknown — so the
    person keeps their own work and nobody else's.

    Falling back to `organization` here would mean a typo in a hand-written
    database row silently granted org-wide pipeline, forecast and exports. An
    access control that fails open on input it does not understand is not one.
    """
    assert normalize_scope(raw) == OWN


# -------------------------------------------------------- effective regions


def test_an_explicit_grant_wins_over_the_home_region():
    policy = AccessPolicy(region_ids=frozenset({R1, R2}))
    assert effective_region_ids(policy, HOME) == frozenset({R1, R2})


def test_no_grant_falls_back_to_the_home_region():
    """So a `pre_sales` user with no per-user policy behaves exactly as they
    did before this module existed — the role-driven region scope has always
    used `users.region_id`."""
    assert effective_region_ids(UNRESTRICTED, HOME) == frozenset({HOME})


def test_no_grant_and_no_home_region_matches_nothing():
    """`users.region_id` is NOT NULL today, so this is unreachable — which is
    exactly when a default is worth pinning. If the column is ever made
    nullable, the answer must be "no regions", never "all regions"."""
    assert effective_region_ids(UNRESTRICTED, None) == frozenset()


def test_the_home_region_does_not_leak_into_an_explicit_grant():
    """A user granted R1 and R2 does not also keep HOME. The grant is the
    answer, not an addition to one."""
    policy = AccessPolicy(region_ids=frozenset({R1}))
    assert HOME not in effective_region_ids(policy, HOME)


# ------------------------------------------------------------ cache codec


def test_a_policy_survives_a_round_trip():
    policy = AccessPolicy(data_scope=OWN, region_ids=frozenset({R1, R2}))
    assert deserialize(serialize(policy)) == policy


def test_the_unrestricted_policy_survives_a_round_trip():
    assert deserialize(serialize(UNRESTRICTED)) == UNRESTRICTED


def test_serialisation_is_stable_across_set_ordering():
    """Sets iterate in arbitrary order. If the encoding followed that order the
    same policy would produce different strings, and a cache entry written by
    one process would miss in another."""
    a = AccessPolicy(data_scope=OWN, region_ids=frozenset({R1, R2}))
    b = AccessPolicy(data_scope=OWN, region_ids=frozenset({R2, R1}))
    assert serialize(a) == serialize(b)


@pytest.mark.parametrize(
    "raw", [None, "", "own", "organization", "own|not-a-uuid", "own|%s,bad" % R1]
)
def test_an_unreadable_cache_entry_is_absent_not_guessed(raw):
    """None means "ask the database" and the caller must do exactly that.

    A malformed entry is never interpreted, because the only two things it
    could be interpreted into are a lockout and a grant, and both are wrong
    answers to "I could not read this".
    """
    assert deserialize(raw) is None


def test_a_cached_entry_with_an_unknown_scope_still_fails_closed():
    # Three fields since 0098 (scope|regions|division). A pre-0098 two-field
    # entry is a cache MISS, never a guess — see test_division_rules.
    assert deserialize("team||services").data_scope == OWN
