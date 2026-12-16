"""Task / next-step management — the daily follow-through loop.

The Scribe auto-creates ActionItems from meeting commitments and reps can
create their own next-steps on a deal, but until now a task could only be
*completed* — never rescheduled or reopened. Reps live in their task list:
"push this to Friday", "actually that's not done, reopen it". These two
verbs close the manual management loop.

TenantScoped + audited; reschedule keeps the item OPEN, reopen clears the
completion.
"""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select

from src.core.exceptions import NotFound
from src.models.activity_transcript import ActionItem, ActionItemStatus
from src.models.audit_log import AuditLog
from src.models.service_offering import ServiceOffering
from src.services.activity_service import ActivityService
from src.services.opportunity_service import OpportunityService

pytestmark = pytest.mark.integration


async def _offering(session, org_id):
    off = ServiceOffering(
        org_id=org_id, name="AI", code=f"AI-{uuid.uuid4().hex[:6]}"
    )
    session.add(off)
    await session.flush()
    return off


async def _open_opp(session, actor_for, w, offering):
    return await OpportunityService(session, actor_for(w.user_rep_a1)).create(
        name=f"Task-{uuid.uuid4().hex[:6]}",
        account_id=w.account_a1.id,
        service_offering_id=offering.id,
        region_id=w.region_a1.id,
        tcv_currency="USD",
        tcv_amount=Decimal("100000"),
        probability_pct=30,
        has_promise=True,
    )


async def _a_task(session, actor, opp):
    return await ActivityService(session, actor).create_action_item(
        description="Send the security whitepaper",
        owner_user_id=actor.user_id,
        owner_role="us",
        due_date=date.today(),
        opportunity_id=opp.id,
    )


@pytest.mark.asyncio
async def test_reschedule_action_item_moves_due_date(
    session, seeded_world, actor_for
):
    w = seeded_world
    rep = actor_for(w.user_rep_a1)
    offering = await _offering(session, w.org_a.id)
    opp = await _open_opp(session, actor_for, w, offering)
    task = await _a_task(session, rep, opp)

    new_due = date.today() + timedelta(days=3)
    svc = ActivityService(session, rep)
    updated = await svc.reschedule_action_item(task.id, due_date=new_due)

    assert updated.due_date == new_due
    assert updated.status == ActionItemStatus.OPEN  # still open

    audit = (
        await session.execute(
            select(AuditLog).where(
                AuditLog.org_id == w.org_a.id,
                AuditLog.entity_id == task.id,
                AuditLog.action == "action_item.rescheduled",
            )
        )
    ).scalars().first()
    assert audit is not None


@pytest.mark.asyncio
async def test_reopen_completed_action_item(session, seeded_world, actor_for):
    w = seeded_world
    rep = actor_for(w.user_rep_a1)
    offering = await _offering(session, w.org_a.id)
    opp = await _open_opp(session, actor_for, w, offering)
    task = await _a_task(session, rep, opp)

    svc = ActivityService(session, rep)
    await svc.complete_action_item(task.id)
    completed = (
        await session.execute(select(ActionItem).where(ActionItem.id == task.id))
    ).scalar_one()
    assert completed.status == ActionItemStatus.COMPLETED
    assert completed.completed_at is not None

    reopened = await svc.reopen_action_item(task.id)
    assert reopened.status == ActionItemStatus.OPEN
    assert reopened.completed_at is None

    audit = (
        await session.execute(
            select(AuditLog).where(
                AuditLog.entity_id == task.id,
                AuditLog.action == "action_item.reopened",
            )
        )
    ).scalars().first()
    assert audit is not None


@pytest.mark.asyncio
async def test_reschedule_out_of_scope_is_not_found(
    session, seeded_world, actor_for
):
    """Iron Rule 4: the scoped get (org_id == actor.org_id) means a task not
    visible to the actor — including any other org's — raises NotFound."""
    w = seeded_world
    rep = actor_for(w.user_rep_a1)
    with pytest.raises(NotFound):
        await ActivityService(session, rep).reschedule_action_item(
            uuid.uuid4(), due_date=date.today()
        )
