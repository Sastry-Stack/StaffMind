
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
    assert normalize_division(None) == SERVICES


@pytest.mark.parametrize("value", ["services", "SERVICES", "  Services  ", "staffing", "STAFFING"])
def test_a_real_division_is_read_whatever_the_casing(value: str):
    assert normalize_division(value) in (SERVICES, STAFFING)


@pytest.mark.parametrize("value", ["stafing", "talent", "", "   ", "services ltd", "null"])
def test_an_unreadable_division_is_refused_not_guessed(value: str):
    with pytest.raises(ValueError):
        normalize_division(value)


def test_the_route_gate_opens_only_for_a_division_it_recognises():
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
    assert STAFFING_ROLES & set(PIPELINE_WRITE_ROLES)
    assert STAFFING_ROLES & set(LEAD_WRITE_ROLES)
    assert STAFFING_ROLES & set(DELETE_ROLES)
