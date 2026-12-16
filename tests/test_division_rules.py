"""Business divisions — the pure rules (src/core/division.py).

Tombstone for the Staffing division (2026-11-25). The partition itself is
proven against a real database in
`tests/integration/test_staffing_division_live.py`; these pin what the values
MEAN, with nothing stood up.
"""

from __future__ import annotations

import uuid

import pytest

from src.core.access_policy import AccessPolicy, deserialize, serialize
from src.core.division import (
    DEFAULT_DIVISION,
    SERVICES,
    STAFFING,
    STAFFING_ROLES,
    normalize_division,
    requested_division,
    role_fits_division,
    route_allowed,
)
from src.services.base import (
    DELETE_ROLES,
    LEAD_OWNER_ROLES,
    OPPORTUNITY_OWNER_ROLES,
    PIPELINE_WRITE_ROLES,
)


def test_everyone_is_services_unless_told_otherwise() -> None:
    """The migration is a no-op for every existing user because the default,
    and the reading of NULL, is Services."""
    assert DEFAULT_DIVISION == SERVICES
    assert normalize_division(None) == SERVICES
    assert normalize_division("Staffing ") == STAFFING


def test_an_unknown_division_never_becomes_staffing() -> None:
    """It no longer becomes Services either — it is refused.

    Coercing an unreadable value to Services was safe only while no Staffing
    role could write anything in Services, and that stopped being true the day
    those roles joined `PIPELINE_WRITE_ROLES`. Full reasoning and the circular
    justification it broke: `tests/test_division_fails_closed.py`.
    """
    for bad in ("staffing-ish", ""):
        with pytest.raises(ValueError):
            normalize_division(bad)


@pytest.mark.parametrize("role", sorted(STAFFING_ROLES))
def test_staffing_roles_exist_only_in_staffing(role: str) -> None:
    assert role_fits_division(role, STAFFING)
    assert not role_fits_division(role, SERVICES)


@pytest.mark.parametrize(
    "role", ["sales_rep", "sales_manager", "exec", "pre_sales", "marketing_lead"]
)
def test_services_roles_exist_only_in_services(role: str) -> None:
    assert role_fits_division(role, SERVICES)
    assert not role_fits_division(role, STAFFING)


@pytest.mark.parametrize("role", ["org_admin", "super_admin"])
def test_admins_fit_either_division(role: str) -> None:
    assert role_fits_division(role, SERVICES)
    assert role_fits_division(role, STAFFING)


def test_only_an_admin_may_switch_division_by_header() -> None:
    assert requested_division("org_admin", SERVICES, "staffing") == STAFFING
    assert requested_division("super_admin", STAFFING, "services") == SERVICES
    # A rep sending the header gets their own division — no error, no effect.
    assert requested_division("sales_rep", SERVICES, "staffing") == SERVICES
    assert requested_division("recruiter", STAFFING, "services") == STAFFING
    # Garbage from an admin is ignored too.
    assert requested_division("org_admin", SERVICES, "everything") == SERVICES


def test_services_actors_reach_every_route_exactly_as_before() -> None:
    for path in (
        "/api/v1/opportunities",
        "/api/v1/today",
        "/api/v1/forecast/x",
        "/api/v1/staffing/leads",
    ):
        assert route_allowed(SERVICES, "sales_rep", path)


def test_staffing_actors_are_denied_by_default() -> None:
    assert route_allowed(STAFFING, "account_manager", "/api/v1/accounts")
    assert route_allowed(STAFFING, "account_manager", "/api/v1/accounts/123")
    assert route_allowed(STAFFING, "account_manager", "/api/v1/staffing/requirements")
    assert route_allowed(STAFFING, "account_manager", "/api/v1/auth/me")
    assert not route_allowed(STAFFING, "account_manager", "/api/v1/opportunities")
    assert not route_allowed(STAFFING, "account_manager", "/api/v1/leads")
    assert not route_allowed(STAFFING, "account_manager", "/api/v1/today")
    assert not route_allowed(STAFFING, "staffing_head", "/api/v1/reports/bob-cockpit")
    # Prefix on a segment boundary only — "/api/v1/accountsx" is not Accounts.
    assert not route_allowed(STAFFING, "account_manager", "/api/v1/accountsx")


def test_staffing_may_export_the_lists_it_can_see() -> None:
    """The export routes carry the format as a suffix (`accounts.csv`). A
    segment-only match refused every one of them — the 403 on Export."""
    for fmt in ("csv", "xlsx", "pdf"):
        assert route_allowed(STAFFING, "account_manager", f"/api/v1/exports/accounts.{fmt}")
        assert route_allowed(STAFFING, "account_manager", f"/api/v1/exports/contacts.{fmt}")
    # Only a bare extension on a LISTED route — the Services exports stay shut.
    assert not route_allowed(STAFFING, "staffing_head", "/api/v1/exports/opportunities.csv")
    assert not route_allowed(STAFFING, "staffing_head", "/api/v1/exports/leads.csv")
    assert not route_allowed(STAFFING, "staffing_head", "/api/v1/exports/accounts.csv/x")
    assert not route_allowed(STAFFING, "staffing_head", "/api/v1/exports/accounts.")


def test_an_admin_viewing_staffing_keeps_every_route() -> None:
    assert route_allowed(STAFFING, "org_admin", "/api/v1/settings/anything")


def test_the_cached_policy_carries_the_division() -> None:
    pol = AccessPolicy(region_ids=frozenset({uuid.uuid4()}), division=STAFFING)
    assert deserialize(serialize(pol)) == pol


def test_a_pre_division_cache_entry_is_a_miss_not_a_guess() -> None:
    """An entry written before 0098 has two fields. Reading it as Services
    would mis-file a Staffing user for a whole TTL, so it is absent."""
    assert deserialize("organization|") is None
    assert deserialize("own|" + str(uuid.uuid4())) is None
    assert deserialize("organization||nonsense") is None


def test_staffing_roles_never_own_services_pipeline() -> None:
    """They write Staffing records (PIPELINE_WRITE_ROLES) but can never be
    handed a Services deal or lead — the partition would hide it from them."""
    for role in STAFFING_ROLES:
        assert role in PIPELINE_WRITE_ROLES
        assert role not in OPPORTUNITY_OWNER_ROLES
        assert role not in LEAD_OWNER_ROLES


def test_the_staffing_head_is_manager_plus_for_soft_delete() -> None:
    assert "staffing_head" in DELETE_ROLES
    assert "recruiter" not in DELETE_ROLES
    assert "account_manager" not in DELETE_ROLES


def test_a_recruiter_is_narrower_than_the_rest_of_staffing() -> None:
    """0105. The persona, which is a second deny-by-default one level in.

    The two tests above used to use `recruiter` as "a Staffing actor". It is
    now the narrowest one, so it was refused before any division rule ran and
    they were passing for the wrong reason — they are re-pointed at
    `account_manager`, and this is what recruiters actually get.

    Srikanth, 2026-11-30: "they won't see any of these, they will just see the
    positions assigned to them, and a leaderboard."
    """
    from src.core.division import RECRUITER_ROUTE_PREFIXES, STAFFING_ROUTE_PREFIXES

    for path in ("/api/v1/accounts", "/api/v1/contacts", "/api/v1/exports/contacts.csv"):
        assert route_allowed(STAFFING, "account_manager", path), path
        assert not route_allowed(STAFFING, "recruiter", path), path

    # And what they KEEP — a narrowing that left nothing would satisfy the
    # loop above and hand them a blank product.
    for path in ("/api/v1/staffing/requirements", "/api/v1/staffing/dashboard"):
        assert route_allowed(STAFFING, "recruiter", path), path

    # The recruiter list is narrower, not an unrelated list that happens to
    # overlap: every recruiter route is (or sits under) a Staffing route.
    # Since 2026-12-10 some are SUB-paths of /api/v1/staffing - leads and
    # account summaries live under that prefix too, and are not theirs.
    for p in RECRUITER_ROUTE_PREFIXES:
        if p == "/api/v1/users/talent-team":
            continue
        assert any(p == s or p.startswith(s + "/") for s in STAFFING_ROUTE_PREFIXES), p
    assert "/api/v1/staffing" not in RECRUITER_ROUTE_PREFIXES
    assert not route_allowed(STAFFING, "recruiter", "/api/v1/staffing/leads")


# ── Which divisions an organisation has (migration 0112) ──────────────────────────

from src.core.division import enabled_divisions, resolve_division  # noqa: E402

BOTH = frozenset({SERVICES, STAFFING})
ONLY_STAFFING = frozenset({STAFFING})
ONLY_SERVICES = frozenset({SERVICES})


def test_with_both_divisions_nothing_changes():
    assert resolve_division("sales_rep", SERVICES, None, BOTH) == SERVICES
    assert resolve_division("recruiter", STAFFING, None, BOTH) == STAFFING
    assert resolve_division("org_admin", SERVICES, "staffing", BOTH) == STAFFING


def test_a_person_in_a_staffmind_that_is_off_gets_none():
    assert resolve_division("sales_rep", SERVICES, None, ONLY_STAFFING) is None
    assert resolve_division("recruiter", STAFFING, None, ONLY_SERVICES) is None


def test_an_admin_never_reaches_a_staffmind_that_is_off():
    # Asking for it is ignored; home off falls to the StaffMind that is on.
    assert resolve_division("org_admin", SERVICES, "services", ONLY_STAFFING) == STAFFING
    assert resolve_division("super_admin", STAFFING, "staffing", ONLY_SERVICES) == SERVICES
    assert resolve_division("org_admin", STAFFING, None, ONLY_STAFFING) == STAFFING


def test_no_staffmind_at_all_resolves_to_nothing_even_for_an_admin():
    assert resolve_division("org_admin", SERVICES, None, frozenset()) is None


def test_unknown_stored_values_are_not_divisions():
    assert enabled_divisions(["services", "talent", None]) == ONLY_SERVICES
    assert enabled_divisions(None) == frozenset()
