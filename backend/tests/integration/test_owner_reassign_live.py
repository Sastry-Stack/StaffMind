
from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest

from src.core.exceptions import Conflict, NotFound, PermissionDenied, Validation
from src.models.lead import LeadStatus
from src.models.opportunity import CloseOutcome
from src.services.base import LEAD_OWNER_ROLES, OPPORTUNITY_OWNER_ROLES
from src.services.lead_service import LeadService
from src.services.opportunity_service import OpportunityService

pytestmark = pytest.mark.asyncio


@pytest.fixture
async def w2(session, seeded_world):
    from src.models.lead import Lead
    from src.models.opportunity import Opportunity, OppStage
    from src.models.service_offering import ServiceOffering
    from src.models.user import User, UserRole

    w = seeded_world
    org, region = w.org_a.id, w.region_a1.id

    def mk(role: UserRole, tag: str) -> User:
        return User(
            org_id=org, email=f"{tag}-{uuid.uuid4().hex[:6]}@example.com",
            first_name=tag.title(), last_name="X", role=role, region_id=region,
        )

    w.mgr = mk(UserRole.SALES_MANAGER, "mgr")
    w.rep_target = mk(UserRole.SALES_REP, "rep-target")
    w.marketing = mk(UserRole.MARKETING_LEAD, "marketing")
    w.pmo = mk(UserRole.DELIVERY_PMO_USER, "pmo")
    session.add_all([w.mgr, w.rep_target, w.marketing, w.pmo])
    await session.flush()

    w.offering = ServiceOffering(org_id=org, name="Cloud", code=f"CLD{uuid.uuid4().hex[:4]}")
    session.add(w.offering)
    await session.flush()

    w.opp = Opportunity(
        org_id=org, name="Reassign me", account_id=w.account_a1.id,
        region_id=region, service_offering_id=w.offering.id,
        stage=OppStage.QUALIFYING, tcv_currency="USD", tcv_amount=1000,
        stage_changed_at=datetime.now(UTC),
        owner_user_id=w.user_rep_a1.id, short_id=f"OPP-{uuid.uuid4().hex[:6].upper()}",
    )
    w.lead = Lead(
        org_id=org, subject="Reassign me too", region_id=region,
        account_id=w.account_a1.id, source_channel="inbound_marketing",
        status=LeadStatus.NEW, owner_user_id=w.user_rep_a1.id,
    )
    session.add_all([w.opp, w.lead])
    await session.flush()
    return w


async def test_manager_reassigns_an_open_deal(session, w2, actor_for) -> None:
    svc = OpportunityService(session, actor_for(w2.mgr))
    saved = await svc.reassign(w2.opp.id, w2.rep_target.id)
    assert saved.owner_user_id == w2.rep_target.id


async def test_a_rep_cannot_reassign_even_their_own_deal(session, w2, actor_for) -> None:
    svc = OpportunityService(session, actor_for(w2.user_rep_a1))
    with pytest.raises(PermissionDenied):
        await svc.reassign(w2.opp.id, w2.rep_target.id)


async def test_a_deal_cannot_go_to_someone_who_cannot_work_it(
    session, w2, actor_for,
) -> None:
    svc = OpportunityService(session, actor_for(w2.mgr))
    with pytest.raises(Validation) as ei:
        await svc.reassign(w2.opp.id, w2.pmo.id)
    msg = str(ei.value)
    assert "cannot own" in msg and "stranded" in msg


async def test_marketing_cannot_own_a_deal(session, w2, actor_for) -> None:
    svc = OpportunityService(session, actor_for(w2.mgr))
    with pytest.raises(Validation):
        await svc.reassign(w2.opp.id, w2.marketing.id)


async def test_an_external_partner_cannot_own_a_deal(session, w2, actor_for) -> None:
    svc = OpportunityService(session, actor_for(w2.mgr))
    with pytest.raises(Validation):
        await svc.reassign(w2.opp.id, w2.user_rp.id)


@pytest.mark.parametrize(
    "outcome",
    [CloseOutcome.WON, CloseOutcome.WON_PROVISIONAL, CloseOutcome.LOST],
)
async def test_a_closed_deal_keeps_its_owner(
    session, w2, actor_for, outcome,
) -> None:
    w2.opp.close_outcome = outcome
    await session.flush()
    svc = OpportunityService(session, actor_for(w2.mgr))
    with pytest.raises(Conflict) as ei:
        await svc.reassign(w2.opp.id, w2.rep_target.id)
    assert "closed" in str(ei.value).lower()


async def test_deal_reassignment_is_audited(session, w2, actor_for) -> None:
    from sqlalchemy import select

    from src.models.audit_log import AuditLog

    prior = w2.opp.owner_user_id
    svc = OpportunityService(session, actor_for(w2.mgr))
    await svc.reassign(w2.opp.id, w2.rep_target.id)
    row = (
        await session.execute(
            select(AuditLog)
            .where(AuditLog.entity_id == w2.opp.id)
            .where(AuditLog.action == "opportunity.owner_changed")
        )
    ).scalars().first()
    assert row is not None
    assert row.context["prior"] == str(prior)
    assert row.context["new"] == str(w2.rep_target.id)


async def test_an_unknown_owner_is_not_found(session, w2, actor_for) -> None:
    svc = OpportunityService(session, actor_for(w2.mgr))
    with pytest.raises(NotFound):
        await svc.reassign(w2.opp.id, uuid.uuid4())


async def test_an_out_of_org_owner_is_not_found(session, w2, actor_for) -> None:
    from src.models.user import User, UserRole

    outsider = User(
        org_id=w2.org_b.id, email=f"out-{uuid.uuid4().hex[:6]}@example.com",
        first_name="Out", last_name="Sider", role=UserRole.SALES_REP,
        region_id=w2.region_b1.id,
    )
    session.add(outsider)
    await session.flush()
    svc = OpportunityService(session, actor_for(w2.mgr))
    with pytest.raises(NotFound):
        await svc.reassign(w2.opp.id, outsider.id)


async def test_manager_reassigns_an_open_lead(session, w2, actor_for) -> None:
    svc = LeadService(session, actor_for(w2.mgr))
    saved = await svc.reassign(w2.lead.id, w2.rep_target.id)
    assert saved.owner_user_id == w2.rep_target.id


async def test_a_lead_may_go_to_marketing(session, w2, actor_for) -> None:
    svc = LeadService(session, actor_for(w2.mgr))
    saved = await svc.reassign(w2.lead.id, w2.marketing.id)
    assert saved.owner_user_id == w2.marketing.id


async def test_a_lead_cannot_go_to_someone_who_cannot_work_it(
    session, w2, actor_for,
) -> None:
    svc = LeadService(session, actor_for(w2.mgr))
    with pytest.raises(Validation):
        await svc.reassign(w2.lead.id, w2.pmo.id)


async def test_a_converted_lead_keeps_its_owner_and_says_where_to_go(
    session, w2, actor_for,
) -> None:
    w2.lead.status = LeadStatus.CONVERTED
    await session.flush()
    svc = LeadService(session, actor_for(w2.mgr))
    with pytest.raises(Conflict) as ei:
        await svc.reassign(w2.lead.id, w2.rep_target.id)
    assert "opportunity" in str(ei.value).lower()


async def test_a_disqualified_lead_keeps_its_owner_and_says_to_reopen(
    session, w2, actor_for,
) -> None:
    w2.lead.status = LeadStatus.DISQUALIFIED
    await session.flush()
    svc = LeadService(session, actor_for(w2.mgr))
    with pytest.raises(Conflict) as ei:
        await svc.reassign(w2.lead.id, w2.rep_target.id)
    assert "re-open" in str(ei.value).lower()


async def test_a_rep_cannot_reassign_a_lead(session, w2, actor_for) -> None:
    svc = LeadService(session, actor_for(w2.user_rep_a1))
    with pytest.raises(PermissionDenied):
        await svc.reassign(w2.lead.id, w2.rep_target.id)


async def test_lead_reassignment_is_audited(session, w2, actor_for) -> None:
    from sqlalchemy import select

    from src.models.audit_log import AuditLog

    svc = LeadService(session, actor_for(w2.mgr))
    await svc.reassign(w2.lead.id, w2.rep_target.id)
    row = (
        await session.execute(
            select(AuditLog)
            .where(AuditLog.entity_id == w2.lead.id)
            .where(AuditLog.action == "lead.owner_changed")
        )
    ).scalars().first()
    assert row is not None
    assert row.context["new"] == str(w2.rep_target.id)
