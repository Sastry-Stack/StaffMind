"""Bulk lifecycle — soft-delete + restore across accounts / leads / opps.

The grids expose a bulk "Delete" (and Undo → restore) over selected rows. Each
service must: soft-delete (recoverable, is_deleted=true) the scoped rows only,
audit per row, honor the entity's role gate, and restore on Undo. This mirrors
the contacts bulk template onto the three grids that lacked it.
"""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

import pytest

from src.core.exceptions import PermissionDenied
from src.models.lead_source import LeadSource
from src.models.service_offering import ServiceOffering
from src.models.user import User, UserRole
from src.schemas.account import AccountCreate
from src.services.account_service import AccountService
from src.services.lead_service import LeadService
from src.services.opportunity_service import OpportunityService

pytestmark = pytest.mark.integration


async def _admin(session, w):
    admin = User(
        org_id=w.org_a.id, email=f"admin-{uuid.uuid4().hex[:6]}@example.com",
        first_name="Adm", last_name="In", role=UserRole.ORG_ADMIN,
        region_id=w.region_a1.id,
    )
    session.add(admin)
    await session.flush()
    return admin


async def _accounts(session, actor_for, w, n):
    svc = AccountService(session, actor_for(w.user_rep_a1))
    out = []
    for _ in range(n):
        out.append(await svc.create(AccountCreate(
            name=f"Bulk {uuid.uuid4().hex[:8]}", region_id=w.region_a1.id,
        )))
    return out


@pytest.mark.asyncio
async def test_accounts_bulk_delete_and_restore(session, seeded_world, actor_for):
    w = seeded_world
    accts = await _accounts(session, actor_for, w, 3)
    ids = [a.id for a in accts]
    # Manager+ (exec) may bulk-delete accounts.
    svc = AccountService(session, actor_for(w.user_exec_a))

    n = await svc.bulk_soft_delete(ids)
    assert n == 3
    # They drop out of the normal list…
    rows, _ = await svc.list(limit=500)
    listed = {a.id for a in rows}
    assert not (set(ids) & listed)
    # …and a second delete is idempotent (already-deleted not re-counted).
    assert await svc.bulk_soft_delete(ids) == 0

    # Undo restores them.
    assert await svc.bulk_restore(ids) == 3
    rows2, _ = await svc.list(limit=500)
    assert set(ids) <= {a.id for a in rows2}


@pytest.mark.asyncio
async def test_accounts_bulk_delete_rejected_for_rep(session, seeded_world, actor_for):
    w = seeded_world
    accts = await _accounts(session, actor_for, w, 1)
    rep = AccountService(session, actor_for(w.user_rep_a1))
    with pytest.raises(PermissionDenied):
        await rep.bulk_soft_delete([accts[0].id])


@pytest.mark.asyncio
async def test_opportunities_bulk_delete_and_restore(session, seeded_world, actor_for):
    w = seeded_world
    off = ServiceOffering(org_id=w.org_a.id, name="B", code=f"B-{uuid.uuid4().hex[:6]}")
    session.add(off)
    await session.flush()
    rep = OpportunityService(session, actor_for(w.user_rep_a1))
    ids = []
    for _ in range(2):
        opp = await rep.create(
            name=f"BulkOpp {uuid.uuid4().hex[:6]}", account_id=w.account_a1.id,
            service_offering_id=off.id, region_id=w.region_a1.id,
            tcv_currency="USD", tcv_amount=Decimal("1000"),
            expected_close_date=date(2026, 9, 1), probability_pct=40, has_promise=True,
        )
        ids.append(opp.id)

    admin = OpportunityService(session, actor_for(await _admin(session, w)))
    # Rule 13 — ONE soft-delete standard: manager+ (incl. exec) may delete;
    # a REP may not (reps deactivate, they don't delete).
    with pytest.raises(PermissionDenied):
        await rep.bulk_soft_delete(ids)

    assert await admin.bulk_soft_delete(ids) == 2
    rows, _ = await admin.list(limit=500)
    assert not (set(ids) & {o.id for o in rows})
    assert await admin.bulk_restore(ids) == 2
    rows2, _ = await admin.list(limit=500)
    assert set(ids) <= {o.id for o in rows2}


@pytest.mark.asyncio
async def test_leads_bulk_delete_and_restore(session, seeded_world, actor_for):
    w = seeded_world
    code = f"src{uuid.uuid4().hex[:6]}"
    session.add(LeadSource(org_id=w.org_a.id, code=code, label="Inbound"))
    await session.flush()
    rep = LeadService(session, actor_for(w.user_rep_a1))
    ids = []
    for _ in range(2):
        lead = await rep.create(
            subject=f"Bulk lead {uuid.uuid4().hex[:6]}", source_channel=code,
            region_id=w.region_a1.id, account_id=w.account_a1.id,
        )
        ids.append(lead.id)

    admin = LeadService(session, actor_for(await _admin(session, w)))
    assert await admin.bulk_soft_delete(ids) == 2
    rows, _ = await admin.list(limit=500)
    assert not (set(ids) & {l.id for l in rows})
    assert await admin.bulk_restore(ids) == 2
