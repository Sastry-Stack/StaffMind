
from __future__ import annotations

import uuid
from decimal import Decimal

import pytest

from src.core.exceptions import PermissionDenied
from src.models.lead import MqlStatus
from src.models.lead_source import LeadSource
from src.models.user import User, UserRole
from src.services.lead_service import LeadService

pytestmark = pytest.mark.integration


async def _marketing_user(session, w):
    u = User(
        org_id=w.org_a.id,
        email=f"marketing-{uuid.uuid4().hex[:6]}@example.com",
        first_name="Marketing", last_name="Lead",
        role=UserRole.MARKETING_LEAD,
        region_id=w.region_a1.id,
    )
    session.add(u)
    await session.flush()
    return u


async def _rep_owned_lead(session, actor_for, w):
    code = f"src{uuid.uuid4().hex[:6]}"
    session.add(LeadSource(org_id=w.org_a.id, code=code, label="T"))
    await session.flush()
    svc = LeadService(session, actor_for(w.user_rep_a1))
    lead = await svc.create(
        subject=f"MQL authority {uuid.uuid4().hex[:6]}",
        source_channel=code,
        region_id=w.region_a1.id,
        account_id=w.account_a1.id,
    )
    assert lead.owner_user_id == w.user_rep_a1.id
    return lead


@pytest.mark.asyncio
async def test_marketing_lead_can_score_a_lead_it_does_not_own(
    session, seeded_world, actor_for
):
    w = seeded_world
    lead = await _rep_owned_lead(session, actor_for, w)
    marketer = await _marketing_user(session, w)

    svc = LeadService(session, actor_for(marketer))
    updated = await svc.set_mql_score(
        lead.id, score=Decimal("32"), agent_recommended=True,
    )
    assert updated.mql_score == Decimal("32")
    assert updated.mql_scored_at is not None
    assert updated.mql_status == MqlStatus.AGENT_RECOMMENDED


@pytest.mark.asyncio
async def test_scoring_authority_matches_mql_approval_authority(
    session, seeded_world, actor_for
):
    w = seeded_world
    marketer = await _marketing_user(session, w)

    for actor_user in (marketer, w.user_exec_a):
        lead = await _rep_owned_lead(session, actor_for, w)
        svc = LeadService(session, actor_for(actor_user))
        await svc.set_mql_score(lead.id, score=Decimal("55"))
        approved = await svc.mql_approve(lead.id, score=55)
        assert approved.mql_status == MqlStatus.APPROVED


@pytest.mark.asyncio
async def test_marketing_lead_still_cannot_sales_qualify_someone_elses_lead(
    session, seeded_world, actor_for
):
    w = seeded_world
    lead = await _rep_owned_lead(session, actor_for, w)
    marketer = await _marketing_user(session, w)
    svc = LeadService(session, actor_for(marketer))

    await svc.mql_approve(lead.id, score=60)

    with pytest.raises(PermissionDenied):
        await svc.set_bant(lead.id, {"budget": True})

    with pytest.raises(PermissionDenied):
        await svc.sql_approve(lead.id)

    with pytest.raises(PermissionDenied):
        await svc.set_promise(lead.id, has_promise=True)


@pytest.mark.asyncio
async def test_the_owner_can_still_do_all_of_it(session, seeded_world, actor_for):
    w = seeded_world
    lead = await _rep_owned_lead(session, actor_for, w)
    owner = LeadService(session, actor_for(w.user_rep_a1))

    await owner.set_mql_score(lead.id, score=Decimal("70"))
    await owner.set_bant(lead.id, {"budget": True})
    await owner.set_promise(lead.id, has_promise=True)
    fresh = await owner.get(lead.id)
    assert fresh.mql_score == Decimal("70")
    assert (fresh.bant_state or {}).get("budget") is True
    assert fresh.has_promise is True


@pytest.mark.asyncio
async def test_a_rep_cannot_score_another_reps_lead(session, seeded_world, actor_for):
    w = seeded_world
    lead = await _rep_owned_lead(session, actor_for, w)
    sibling = User(
        org_id=w.org_a.id, email=f"rep-sib-{uuid.uuid4().hex[:6]}@example.com",
        first_name="Sibling", last_name="Rep", role=UserRole.SALES_REP,
        region_id=w.region_a1.id,
    )
    session.add(sibling)
    await session.flush()

    with pytest.raises(PermissionDenied):
        await LeadService(session, actor_for(sibling)).set_mql_score(
            lead.id, score=Decimal("40"),
        )


@pytest.mark.asyncio
async def test_out_of_scope_scoring_is_invisible_not_merely_refused(
    session, seeded_world, actor_for
):
    from src.core.exceptions import NotFound
    from src.models.user import User as _User
    from src.models.user import UserRole as _UserRole

    w = seeded_world
    lead = await _rep_owned_lead(session, actor_for, w)
    other_org_rep = _User(
        org_id=w.org_b.id, email=f"rep-b-{uuid.uuid4().hex[:6]}@example.com",
        first_name="Rep", last_name="B", role=_UserRole.SALES_REP,
        region_id=w.region_b1.id,
    )
    session.add(other_org_rep)
    await session.flush()

    outsider = LeadService(session, actor_for(other_org_rep))
    with pytest.raises(NotFound):
        await outsider.set_mql_score(lead.id, score=Decimal("40"))
