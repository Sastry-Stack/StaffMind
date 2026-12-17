
from __future__ import annotations

from src.services.base import (
    LEAD_OWNER_ROLES,
    LEAD_WRITE_ROLES,
    OPPORTUNITY_OWNER_ROLES,
    PIPELINE_WRITE_ROLES,
)


def test_an_owner_can_always_write_what_they_own() -> None:
    assert set(OPPORTUNITY_OWNER_ROLES) <= set(PIPELINE_WRITE_ROLES)
    assert set(LEAD_OWNER_ROLES) <= set(LEAD_WRITE_ROLES)


def test_external_and_service_actors_can_never_own_pipeline() -> None:
    for role in ("restricted_partner", "delivery_pmo_system"):
        assert role not in OPPORTUNITY_OWNER_ROLES
        assert role not in LEAD_OWNER_ROLES


def test_marketing_owns_leads_but_not_deals() -> None:
    assert "marketing_lead" in LEAD_OWNER_ROLES
    assert "marketing_lead" not in OPPORTUNITY_OWNER_ROLES


def test_a_sales_manager_can_receive_work_not_only_hand_it_out() -> None:
    assert "sales_manager" in OPPORTUNITY_OWNER_ROLES
    assert "sales_manager" in LEAD_OWNER_ROLES
