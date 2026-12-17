
from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import select

from src.models.activity_transcript import Activity, ActivityType
from src.models.lead import Lead, LeadStatus
from src.models.lead_source import LeadSource
from src.services.activity_service import ActivityService
from src.services.base import ActorContext
from src.services.lead_service import LeadService

pytestmark = pytest.mark.integration


def _actor(u) -> ActorContext:
    return ActorContext(
        org_id=u.org_id, user_id=u.id, role=u.role.value,
        region_id=u.region_id, is_restricted_partner=False,
    )


async def _channel(session, w) -> str:
    code = f"src{uuid.uuid4().hex[:6]}"
    session.add(LeadSource(org_id=w.org_a.id, code=code, label="T"))
    await session.flush()
    return code


async def _lead(session, w) -> Lead:
    return await LeadService(session, _actor(w.user_rep_a1)).create(
        subject=f"Actor {uuid.uuid4().hex[:4]}",
        source_channel=await _channel(session, w),
        region_id=w.region_a1.id, company_name="Actor Co",
    )


@pytest.mark.asyncio
async def test_a_logged_activity_records_who_logged_it(session, seeded_world):
    w = seeded_world
    lead = await _lead(session, w)
    act = await ActivityService(session, _actor(w.user_rep_a1)).create(
        activity_type=ActivityType.CALL,
        occurred_at=datetime.now(UTC),
        subject="Discovery call",
        body="Talked budget.",
        lead_id=lead.id,
    )
    assert act.owner_user_id == w.user_rep_a1.id
    assert act.owner_role == w.user_rep_a1.role.value


@pytest.mark.asyncio
async def test_a_gate_decision_records_its_author(session, seeded_world):
    w = seeded_world
    lead = await _lead(session, w)
    await LeadService(session, _actor(w.user_exec_a)).mql_approve(lead.id, score=60)

    await session.flush()
    row = (await session.execute(
        select(Activity).where(
            Activity.lead_id == lead.id, Activity.subject == "MQL approved",
        )
    )).scalars().one()
    assert row.owner_user_id == w.user_exec_a.id
    assert row.owner_role == w.user_exec_a.role.value


@pytest.mark.asyncio
async def test_each_gate_row_names_the_person_who_decided_it(session, seeded_world):
    w = seeded_world
    lead = await _lead(session, w)
    await LeadService(session, _actor(w.user_exec_a)).mql_approve(lead.id, score=75)
    rep = LeadService(session, _actor(w.user_rep_a1))
    await rep.set_bant(lead.id, {"budget": True, "authority": True, "need": True})
    await rep.sql_approve(lead.id)

    await session.flush()
    rows = {
        r.subject: r for r in (await session.execute(
            select(Activity).where(Activity.lead_id == lead.id)
        )).scalars().all()
    }
    assert rows["MQL approved"].owner_user_id == w.user_exec_a.id
    assert rows["SQL approved"].owner_user_id == w.user_rep_a1.id


@pytest.mark.asyncio
async def test_the_api_resolves_the_author_name(session, seeded_world):
    from src.routers.activities import _resolve_activity_names

    w = seeded_world
    lead = await _lead(session, w)
    await ActivityService(session, _actor(w.user_rep_a1)).create(
        activity_type=ActivityType.NOTE,
        occurred_at=datetime.now(UTC),
        subject="A note",
        body=None,
        lead_id=lead.id,
    )
    await session.flush()
    rows = (await session.execute(
        select(Activity).where(Activity.lead_id == lead.id)
    )).scalars().all()

    out = await _resolve_activity_names(session, rows)
    named = [r for r in out if r.subject == "A note"]
    assert len(named) == 1
    expected = f"{w.user_rep_a1.first_name} {w.user_rep_a1.last_name}".strip()
    assert named[0].owner_name == expected
    assert named[0].owner_user_id == w.user_rep_a1.id
    assert named[0].owner_role == w.user_rep_a1.role.value


@pytest.mark.asyncio
async def test_a_row_with_no_recorded_actor_reports_none_not_a_guess(
    session, seeded_world
):
    from src.routers.activities import _resolve_activity_names

    w = seeded_world
    lead = await _lead(session, w)
    session.add(Activity(
        org_id=w.org_a.id,
        activity_type=ActivityType.NOTE,
        occurred_at=datetime.now(UTC),
        subject="Legacy note",
        lead_id=lead.id,
        extracted_by_agent=False,
    ))
    await session.flush()

    rows = (await session.execute(
        select(Activity).where(
            Activity.lead_id == lead.id, Activity.subject == "Legacy note",
        )
    )).scalars().all()
    out = await _resolve_activity_names(session, rows)
    assert out[0].owner_user_id is None
    assert out[0].owner_name is None


@pytest.mark.asyncio
async def test_the_reopen_row_is_attributed(session, seeded_world):
    w = seeded_world
    lead = await _lead(session, w)
    rep = LeadService(session, _actor(w.user_rep_a1))
    await rep.sql_reject(lead.id, reason="No budget")
    assert lead.status == LeadStatus.DISQUALIFIED

    await LeadService(session, _actor(w.user_exec_a)).reopen_lead(
        lead.id, reason="Budget confirmed",
    )
    await session.flush()
    rows = {
        r.subject: r for r in (await session.execute(
            select(Activity).where(Activity.lead_id == lead.id)
        )).scalars().all()
    }
    assert rows["SQL rejected"].owner_user_id == w.user_rep_a1.id
    assert rows["Lead re-opened"].owner_user_id == w.user_exec_a.id
