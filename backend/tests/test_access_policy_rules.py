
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


def test_the_default_policy_restricts_nothing():
    assert UNRESTRICTED.data_scope == ORGANIZATION
    assert UNRESTRICTED.region_ids == frozenset()
    assert UNRESTRICTED.is_unrestricted
    assert not UNRESTRICTED.restricts_to_own
    assert not UNRESTRICTED.restricts_regions


def test_an_empty_region_set_is_not_a_restriction():
    assert not AccessPolicy(region_ids=frozenset()).restricts_regions
    assert AccessPolicy(region_ids=frozenset({R1})).restricts_regions


@pytest.mark.parametrize("raw", ["organization", "ORGANIZATION", " Organization "])
def test_organization_is_recognised_however_it_is_cased(raw):
    assert normalize_scope(raw) == ORGANIZATION


@pytest.mark.parametrize("raw", ["own", "OWN", " own "])
def test_own_is_recognised_however_it_is_cased(raw):
    assert normalize_scope(raw) == OWN


def test_a_null_scope_is_unrestricted():
    assert normalize_scope(None) == ORGANIZATION


@pytest.mark.parametrize("raw", ["team", "", "orgnization", "all", "none", "0"])
def test_an_unrecognised_scope_fails_closed(raw):
    assert normalize_scope(raw) == OWN


def test_an_explicit_grant_wins_over_the_home_region():
    policy = AccessPolicy(region_ids=frozenset({R1, R2}))
    assert effective_region_ids(policy, HOME) == frozenset({R1, R2})


def test_no_grant_falls_back_to_the_home_region():
    assert effective_region_ids(UNRESTRICTED, HOME) == frozenset({HOME})


def test_no_grant_and_no_home_region_matches_nothing():
    assert effective_region_ids(UNRESTRICTED, None) == frozenset()


def test_the_home_region_does_not_leak_into_an_explicit_grant():
    policy = AccessPolicy(region_ids=frozenset({R1}))
    assert HOME not in effective_region_ids(policy, HOME)


def test_a_policy_survives_a_round_trip():
    policy = AccessPolicy(data_scope=OWN, region_ids=frozenset({R1, R2}))
    assert deserialize(serialize(policy)) == policy


def test_the_unrestricted_policy_survives_a_round_trip():
    assert deserialize(serialize(UNRESTRICTED)) == UNRESTRICTED


def test_serialisation_is_stable_across_set_ordering():
    a = AccessPolicy(data_scope=OWN, region_ids=frozenset({R1, R2}))
    b = AccessPolicy(data_scope=OWN, region_ids=frozenset({R2, R1}))
    assert serialize(a) == serialize(b)


@pytest.mark.parametrize(
    "raw", [None, "", "own", "organization", "own|not-a-uuid", "own|%s,bad" % R1]
)
def test_an_unreadable_cache_entry_is_absent_not_guessed(raw):
    assert deserialize(raw) is None


def test_a_cached_entry_with_an_unknown_scope_still_fails_closed():
    assert deserialize("team||services").data_scope == OWN
