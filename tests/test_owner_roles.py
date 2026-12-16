"""The owner-role sets — pure, no DB.

Split out of tests/integration/test_owner_reassign_live.py: these assert the
CONSTANTS, so they need no database and belong with the other pure guards. (The
live module carries a module-level asyncio mark, which a sync test trips.)

Why the sets exist at all: `assert_assignable_owner` only proves an owner is
active and in-org — right for contacts, too loose for pipeline. A deal handed to
a role that cannot write it is silently stranded, so reassignment narrows the
TARGET to roles that can actually work the record. See OPPORTUNITY_OWNER_ROLES.
"""

from __future__ import annotations

from src.services.base import (
    LEAD_OWNER_ROLES,
    LEAD_WRITE_ROLES,
    OPPORTUNITY_OWNER_ROLES,
    PIPELINE_WRITE_ROLES,
)


def test_an_owner_can_always_write_what_they_own() -> None:
    """The invariant behind both lists. An owner who cannot write the record is
    a dead end, which is the entire reason the target is narrowed at all."""
    assert set(OPPORTUNITY_OWNER_ROLES) <= set(PIPELINE_WRITE_ROLES)
    assert set(LEAD_OWNER_ROLES) <= set(LEAD_WRITE_ROLES)


def test_external_and_service_actors_can_never_own_pipeline() -> None:
    """`restricted_partner` is an external, account-scoped actor and
    `delivery_pmo_system` is a webhook service actor, not a person. Both CAN
    write in some path, which is exactly why they need naming here."""
    for role in ("restricted_partner", "delivery_pmo_system"):
        assert role not in OPPORTUNITY_OWNER_ROLES
        assert role not in LEAD_OWNER_ROLES


def test_marketing_owns_leads_but_not_deals() -> None:
    """The MQL/SQL split, expressed as ownership. If these two lists were one
    shared set, this distinction would be impossible to hold."""
    assert "marketing_lead" in LEAD_OWNER_ROLES
    assert "marketing_lead" not in OPPORTUNITY_OWNER_ROLES


def test_a_sales_manager_can_receive_work_not_only_hand_it_out() -> None:
    """The bug the widening fixed: the picker filtered to `role="sales_rep"`,
    so a manager — who owns deals routinely — was unpickable."""
    assert "sales_manager" in OPPORTUNITY_OWNER_ROLES
    assert "sales_manager" in LEAD_OWNER_ROLES
