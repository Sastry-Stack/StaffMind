"""An unreadable division must not resolve to Services.

THE CIRCULAR ARGUMENT THIS FILE BREAKS
--------------------------------------
Two safety claims were written on the Staffing branch, and each one cited the
other as its reason:

  `normalize_division` coerced ANY unrecognised value to Services, and
  defended it with — "a person whose division cannot be read sees the Services
  partition, which for a Staffing role is empty of anything they may write
  (their roles are in no Services write set)";

  `PIPELINE_WRITE_ROLES` gained `staffing_head`, `account_manager` and
  `recruiter`, and defended it with — "they can never reach a Services
  opportunity: Staffing actors are refused every route outside
  STAFFING_ROUTE_PREFIXES, and the division partition hides every Services row
  from them regardless".

The first says the roles are harmless in Services. The second says the
partition keeps them out of Services. The same branch that wrote the first
claim made it false: the Staffing roles ARE now in the Services write sets, so
a Staffing role landing in the Services partition is a Services writer.

Neither claim is wrong in isolation. Together they are a loop with nothing
underneath it, and the thing that held the loop up was the coercion.

So the coercion goes. A value this code cannot read is not Services and is not
Staffing — it is a refusal. The codebase already states the law, for
`data_scope`: "a control that fails open on input it does not understand is not
a control."

`None` is a different case and stays: it is a row written before divisions
existed, and Services is exactly what every such row was.
"""

from __future__ import annotations

import pytest

from src.core.division import (
    DIVISION_SWITCH_ROLES,
    SERVICES,
    STAFFING,
    STAFFING_ROLES,
    normalize_division,
    requested_division,
    route_allowed,
)
from src.services.base import DELETE_ROLES, LEAD_WRITE_ROLES, PIPELINE_WRITE_ROLES


def test_none_is_still_services():
    """A pre-0098 row. Not corruption — an absence with a known answer."""
    assert normalize_division(None) == SERVICES


@pytest.mark.parametrize("value", ["services", "SERVICES", "  Services  ", "staffing", "STAFFING"])
def test_a_real_division_is_read_whatever_the_casing(value: str):
    assert normalize_division(value) in (SERVICES, STAFFING)


@pytest.mark.parametrize("value", ["stafing", "talent", "", "   ", "services ltd", "null"])
def test_an_unreadable_division_is_refused_not_guessed(value: str):
    """The fix. A typo must not become a partition assignment.

    Nothing stops a bad value reaching the column from a seed, a direct SQL
    fix-up or an import — which is why the DB CHECK in 0102 is the other half
    of this. This half is what happens if one gets in anyway.
    """
    with pytest.raises(ValueError):
        normalize_division(value)


def test_the_route_gate_opens_only_for_a_division_it_recognises():
    """Defence in depth: `route_allowed` used to read "not Staffing ⇒ allow".

    That is the same fail-open one layer down — it would wave through any
    corrupt value even if `normalize_division` were bypassed or changed back.
    It now opens for Services, and for nothing else.
    """
    assert route_allowed(SERVICES, "sales_rep", "/api/v1/opportunities") is True
    assert route_allowed(STAFFING, "recruiter", "/api/v1/opportunities") is False
    assert route_allowed("stafing", "recruiter", "/api/v1/opportunities") is False
    assert route_allowed("", "recruiter", "/api/v1/opportunities") is False


def test_an_admin_still_reaches_everything_in_either_division():
    for role in sorted(DIVISION_SWITCH_ROLES):
        assert route_allowed(STAFFING, role, "/api/v1/opportunities") is True
        assert route_allowed(SERVICES, role, "/api/v1/opportunities") is True


def test_the_header_still_carries_no_authority_for_a_non_admin():
    assert requested_division("recruiter", STAFFING, "services") == STAFFING
    assert requested_division("sales_rep", SERVICES, "staffing") == SERVICES


def test_an_admin_cannot_switch_to_a_division_that_does_not_exist():
    for role in sorted(DIVISION_SWITCH_ROLES):
        assert requested_division(role, SERVICES, "stafing") == SERVICES
        assert requested_division(role, SERVICES, "staffing") == STAFFING


def test_the_staffing_roles_really_are_services_writers():
    """The fact that made the coercion unsafe — pinned, so it stays visible.

    This is not an assertion that the membership is wrong. It is here so that
    anyone who reinstates the "their roles are in no Services write set"
    argument has to delete a test that says otherwise.
    """
    assert STAFFING_ROLES & set(PIPELINE_WRITE_ROLES)
    assert STAFFING_ROLES & set(LEAD_WRITE_ROLES)
    assert STAFFING_ROLES & set(DELETE_ROLES)
