"""Renaming a deal — who may, and when.

The name was write-once until 2026-10-28: absent from `update_details`, from
the router payload and from `OpportunityDetailsUpdate`, so a deal created with
a typo kept it forever and no layer offered a correction (rule 11: no dead
ends).

The rename was added to `update_details` rather than given its own endpoint
precisely so it inherits the governance already there, and these tests pin that
it really does:

  * pipeline-write role, then owner-or-manager+ — the same lock every other
    field on that endpoint carries;
  * closed-record immutability — a decided deal is frozen for audit, and the
    org chose on 2026-10-28 to keep it that way for the name too rather than
    carve out an exception.

The last test is the one that would catch a careless refactor: a no-op resend
must not look like a change. That is the exact mistake found the same day in
`ContactService.update`, where a gate fired on a field being PRESENT rather
than CHANGED and refused ordinary edits.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from sqlalchemy import select

from src.core.exceptions import Conflict, PermissionDenied
from src.models.audit_log import AuditLog
from src.models.opportunity import ClosedLostReason
from src.models.service_offering import ServiceOffering
from src.services.opportunity_service import OpportunityService

pytestmark = pytest.mark.integration


async def _deal(session, actor_for, w, owner=None):
    """An open deal, owned by rep A1 unless told otherwise."""
    who = owner or w.user_rep_a1
    off = ServiceOffering(
        org_id=w.org_a.id, name="RN", code=f"RN-{uuid.uuid4().hex[:6]}"
    )
    session.add(off)
    await session.flush()
    return await OpportunityService(session, actor_for(who)).create(
        name=f"Typpo Deal {uuid.uuid4().hex[:6]}",
        account_id=w.account_a1.id,
        service_offering_id=off.id,
        region_id=w.region_a1.id,
        tcv_currency="USD",
        tcv_amount=Decimal("50000"),
        probability_pct=40,
        has_promise=True,
    )


@pytest.mark.asyncio
async def test_the_owner_can_rename_their_own_deal(session, seeded_world, actor_for):
    """THE point of the feature."""
    w = seeded_world
    svc = OpportunityService(session, actor_for(w.user_rep_a1))
    opp = await _deal(session, actor_for, w)

    renamed = await svc.update_details(opp.id, name="Corrected Deal", name_set=True)
    assert renamed.name == "Corrected Deal"


@pytest.mark.asyncio
async def test_a_rep_cannot_rename_a_deal_they_do_not_own(
    session, seeded_world, actor_for
):
    """Owner-or-manager+, inherited from the endpoint — not re-implemented."""
    w = seeded_world
    mine = await _deal(session, actor_for, w)

    other_rep = OpportunityService(session, actor_for(w.user_rep_a2))
    with pytest.raises(PermissionDenied):
        await other_rep.update_details(
            mine.id, name="Not Mine To Rename", name_set=True
        )


@pytest.mark.asyncio
async def test_a_manager_can_rename_somebody_elses_deal(
    session, seeded_world, actor_for
):
    """The other half of owner-or-manager+. Without this, the test above would
    pass equally well against a rule that forbade renaming outright."""
    w = seeded_world
    opp = await _deal(session, actor_for, w)

    mgr = OpportunityService(session, actor_for(w.user_exec_a))
    renamed = await mgr.update_details(opp.id, name="Manager Corrected", name_set=True)
    assert renamed.name == "Manager Corrected"


@pytest.mark.asyncio
async def test_a_closed_deal_refuses_the_rename(session, seeded_world, actor_for):
    """The org's decision, 2026-10-28: closed records stay immutable, and the
    name is not carved out of it.

    The refusal is the SERVER's — not the grid declining to draw a pencil — so
    a client that forced the call still cannot rename a decided deal.
    """
    w = seeded_world
    svc = OpportunityService(session, actor_for(w.user_exec_a))
    opp = await _deal(session, actor_for, w)
    await svc.close_lost(opp.id, reason=ClosedLostReason.BUDGET, notes="fixture")

    with pytest.raises(Conflict):
        await svc.update_details(opp.id, name="Renaming A Closed Deal", name_set=True)


@pytest.mark.asyncio
async def test_resending_the_same_name_is_a_no_op(session, seeded_world, actor_for):
    """A resend must not read as a change.

    This is the shape of the contact bug found the same day: a form that
    round-trips a field unchanged must not trigger the behaviour guarding a
    change to it. Here the cost would be a false audit row claiming a rename
    that never happened.
    """
    w = seeded_world
    svc = OpportunityService(session, actor_for(w.user_rep_a1))
    opp = await _deal(session, actor_for, w)
    original = opp.name

    async def audit_rows() -> int:
        rows = (
            await session.execute(
                select(AuditLog).where(AuditLog.entity_id == opp.id)
            )
        ).scalars().all()
        return len(rows)

    before = await audit_rows()
    same = await svc.update_details(opp.id, name=original, name_set=True)
    await session.flush()
    after = await audit_rows()

    assert same.name == original
    assert after == before, "a no-op resend must not write an audit row"
