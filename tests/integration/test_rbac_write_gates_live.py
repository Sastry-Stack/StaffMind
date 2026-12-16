"""RBAC write gates — WHO may create/edit business records (2026-07-16).

Before this, create/update of Accounts, Contacts, Leads, and Opportunities was
UNGATED by role: Marketing, Pre-Sales, and Delivery PMO could all create and
edit pipeline. Policy (confirmed with the product owner):

    - Marketing (marketing_lead) → Leads + Contacts only; NOT Opportunities/Accounts.
    - Pre-Sales (pre_sales)       → view + Contacts; no Lead/Opp/Account create.
    - Delivery PMO (delivery_pmo_user) → no pipeline writes at all.
    - Sales roles + Sales Ops     → full write.

Tombstone: the forbidden combinations must raise PermissionDenied (the gate
fires at the top of each method, before any FK/validation), and the allowed
ones must NOT be blocked by the role gate. Sets live in services/base.py.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest

from src.core.exceptions import PermissionDenied
from src.services.account_service import AccountService
from src.services.base import ActorContext
from src.services.contact_service import ContactService
from src.services.lead_service import LeadService
from src.services.opportunity_service import OpportunityService
from src.schemas.account import AccountCreate

pytestmark = pytest.mark.integration


def _actor(w, role: str) -> ActorContext:
    """A same-org, same-region actor with an arbitrary role (real user id so
    audit FKs resolve). is_restricted_partner tracks the RP role."""
    return ActorContext(
        org_id=w.org_a.id,
        user_id=w.user_rep_a1.id,
        role=role,
        region_id=w.region_a1.id,
        is_restricted_partner=(role == "restricted_partner"),
    )


# ─── The gap the user flagged: Marketing creating pipeline ───────────────────

@pytest.mark.asyncio
async def test_marketing_cannot_create_opportunity(session, seeded_world):
    w = seeded_world
    svc = OpportunityService(session, _actor(w, "marketing_lead"))
    with pytest.raises(PermissionDenied):
        await svc.create(
            name="X", account_id=w.account_a1.id,
            service_offering_id=uuid.uuid4(), region_id=w.region_a1.id,
            tcv_currency="USD", tcv_amount=Decimal("1000"),
        )


@pytest.mark.asyncio
async def test_marketing_cannot_create_account(session, seeded_world):
    w = seeded_world
    svc = AccountService(session, _actor(w, "marketing_lead"))
    with pytest.raises(PermissionDenied):
        await svc.create(AccountCreate(name="Marketing Co", region_id=w.region_a1.id))


@pytest.mark.asyncio
async def test_marketing_cannot_convert_lead(session, seeded_world):
    """Converting a lead creates an opportunity → sales/ops only."""
    w = seeded_world
    svc = OpportunityService(session, _actor(w, "marketing_lead"))
    with pytest.raises(PermissionDenied):
        await svc.convert_lead(lead_id=uuid.uuid4())


@pytest.mark.asyncio
async def test_marketing_may_create_leads(session, seeded_world):
    """Marketing OWNS lead-gen — the role gate must not block lead create.
    (Unrelated downstream validation is fine; only PermissionDenied fails this.)"""
    w = seeded_world
    svc = LeadService(session, _actor(w, "marketing_lead"))
    try:
        await svc.create(subject="Campaign inbound", source_channel="referral",
                         region_id=w.region_a1.id)
    except PermissionDenied:
        pytest.fail("marketing_lead must be allowed to create leads")
    except Exception:
        pass  # a source-channel/validation error is unrelated to the RBAC gate


# ─── Pre-Sales: view + Contacts, no pipeline create ──────────────────────────

@pytest.mark.asyncio
async def test_pre_sales_cannot_create_lead(session, seeded_world):
    w = seeded_world
    svc = LeadService(session, _actor(w, "pre_sales"))
    with pytest.raises(PermissionDenied):
        await svc.create(subject="X", source_channel="referral", region_id=w.region_a1.id)


@pytest.mark.asyncio
async def test_pre_sales_cannot_create_opportunity(session, seeded_world):
    w = seeded_world
    svc = OpportunityService(session, _actor(w, "pre_sales"))
    with pytest.raises(PermissionDenied):
        await svc.create(
            name="X", account_id=w.account_a1.id,
            service_offering_id=uuid.uuid4(), region_id=w.region_a1.id,
            tcv_currency="USD",
        )


# ─── Delivery PMO (human): no pipeline writes at all ─────────────────────────

@pytest.mark.asyncio
async def test_delivery_pmo_user_cannot_create_lead(session, seeded_world):
    w = seeded_world
    svc = LeadService(session, _actor(w, "delivery_pmo_user"))
    with pytest.raises(PermissionDenied):
        await svc.create(subject="X", source_channel="referral", region_id=w.region_a1.id)


@pytest.mark.asyncio
async def test_delivery_pmo_user_cannot_create_account(session, seeded_world):
    w = seeded_world
    svc = AccountService(session, _actor(w, "delivery_pmo_user"))
    with pytest.raises(PermissionDenied):
        await svc.create(AccountCreate(name="Delivery Co", region_id=w.region_a1.id))


# ─── Sales roles keep full write (positive: gate must not block) ─────────────

@pytest.mark.asyncio
async def test_sales_rep_may_create_account(session, seeded_world):
    w = seeded_world
    svc = AccountService(session, _actor(w, "sales_rep"))
    acct = await svc.create(AccountCreate(name=f"Rep Co {uuid.uuid4().hex[:6]}", region_id=w.region_a1.id))
    assert acct.id is not None


@pytest.mark.asyncio
async def test_sales_ops_may_create_account(session, seeded_world):
    """Sales Ops keeps data clean → full write."""
    w = seeded_world
    svc = AccountService(session, _actor(w, "sales_ops"))
    acct = await svc.create(AccountCreate(name=f"Ops Co {uuid.uuid4().hex[:6]}", region_id=w.region_a1.id))
    assert acct.id is not None
