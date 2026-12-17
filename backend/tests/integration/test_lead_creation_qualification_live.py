
from __future__ import annotations

import uuid
from decimal import Decimal

import pytest

from src.core.exceptions import Conflict, PermissionDenied
from src.models.lead import LeadStatus, MqlStatus, SqlStatus
from src.models.lead_source import LeadSource
from src.models.user import User, UserRole
from src.services.base import ActorContext
from src.services.lead_service import LeadService

pytestmark = pytest.mark.integration


async def _user(session, w, role: UserRole) -> User:
    u = User(
        org_id=w.org_a.id,
        email=f"{role.value}-{uuid.uuid4().hex[:6]}@example.com",
        first_name=role.value.replace("_", " ").title(), last_name="Q",
        role=role, region_id=w.region_a1.id,
    )
    session.add(u)
    await session.flush()
    return u


def _actor(u: User) -> ActorContext:
    return ActorContext(
        org_id=u.org_id, user_id=u.id, role=u.role.value,
        region_id=u.region_id, is_restricted_partner=False,
    )


async def _channel(session, w) -> str:
    code = f"src{uuid.uuid4().hex[:6]}"
    session.add(LeadSource(org_id=w.org_a.id, code=code, label="T"))
    await session.flush()
    return code


@pytest.mark.asyncio
async def test_marketing_creates_a_lead_with_mql_approved_and_a_score(
    session, seeded_world
):
    w = seeded_world
    marketer = await _user(session, w, UserRole.MARKETING_LEAD)
    code = await _channel(session, w)

    lead = await LeadService(session, _actor(marketer)).create(
        subject="Website enquiry", source_channel=code, region_id=w.region_a1.id,
        company_name="Acme Widgets",
        mql_approved=True, mql_score=Decimal("72"),
    )
    assert lead.mql_status == MqlStatus.APPROVED
    assert lead.mql_score == 72
    assert lead.mql_approved_by == marketer.id
    assert lead.mql_approved_at is not None
    assert lead.sql_status == SqlStatus.PENDING
    assert lead.sql_approved_at is None
    assert lead.status == LeadStatus.NEW


@pytest.mark.asyncio
async def test_mql_unticked_leaves_the_gate_pending_and_still_creates(
    session, seeded_world
):
    w = seeded_world
    marketer = await _user(session, w, UserRole.MARKETING_LEAD)
    code = await _channel(session, w)

    lead = await LeadService(session, _actor(marketer)).create(
        subject="Unqualified enquiry", source_channel=code,
        region_id=w.region_a1.id, company_name="Beta Co",
    )
    assert lead.mql_status == MqlStatus.PENDING
    assert lead.mql_score is None
    assert lead.mql_approved_by is None
    assert lead.status == LeadStatus.NEW


@pytest.mark.asyncio
async def test_a_score_without_approval_approves_nothing(session, seeded_world):
    w = seeded_world
    marketer = await _user(session, w, UserRole.MARKETING_LEAD)
    code = await _channel(session, w)

    lead = await LeadService(session, _actor(marketer)).create(
        subject="Scored not approved", source_channel=code,
        region_id=w.region_a1.id, company_name="Gamma",
        mql_approved=False, mql_score=Decimal("41"),
    )
    assert lead.mql_score == 41
    assert lead.mql_status != MqlStatus.APPROVED
    assert lead.mql_approved_at is None, "a score must not stamp an approval"
    assert lead.mql_approved_by is None


@pytest.mark.asyncio
async def test_sales_manager_creates_a_lead_with_sql_approved(session, seeded_world):
    w = seeded_world
    mgr = await _user(session, w, UserRole.SALES_MANAGER)
    code = await _channel(session, w)

    lead = await LeadService(session, _actor(mgr)).create(
        subject="Inbound RFP", source_channel=code, region_id=w.region_a1.id,
        company_name="Delta Ltd", sql_approved=True,
    )
    assert lead.sql_status == SqlStatus.APPROVED
    assert lead.sql_approved_by == mgr.id
    assert lead.sql_approved_at is not None
    assert lead.mql_status == MqlStatus.NOT_APPLICABLE
    assert lead.mql_score is None
    assert lead.status == LeadStatus.NEW


@pytest.mark.asyncio
async def test_a_rep_may_sql_approve_its_own_new_lead(session, seeded_world):
    w = seeded_world
    code = await _channel(session, w)
    lead = await LeadService(session, _actor(w.user_rep_a1)).create(
        subject="Rep-sourced deal", source_channel=code,
        region_id=w.region_a1.id, company_name="Epsilon",
        sql_approved=True,
    )
    assert lead.sql_status == SqlStatus.APPROVED
    assert lead.status == LeadStatus.NEW


@pytest.mark.asyncio
async def test_marketing_cannot_sql_approve(session, seeded_world):
    w = seeded_world
    marketer = await _user(session, w, UserRole.MARKETING_LEAD)
    code = await _channel(session, w)

    with pytest.raises(PermissionDenied):
        await LeadService(session, _actor(marketer)).create(
            subject="Marketing overreach", source_channel=code,
            region_id=w.region_a1.id, company_name="Zeta",
            sql_approved=True,
        )


@pytest.mark.asyncio
async def test_pre_sales_gets_no_qualification_option_at_all(session, seeded_world):
    w = seeded_world
    pre = await _user(session, w, UserRole.PRE_SALES)
    code = await _channel(session, w)
    svc = LeadService(session, _actor(pre))

    with pytest.raises(PermissionDenied):
        await svc.create(
            subject="Pre-sales MQL", source_channel=code,
            region_id=w.region_a1.id, company_name="Eta", mql_approved=True,
        )
    with pytest.raises(PermissionDenied):
        await svc.create(
            subject="Pre-sales SQL", source_channel=code,
            region_id=w.region_a1.id, company_name="Theta", sql_approved=True,
        )


@pytest.mark.asyncio
async def test_post_creation_sql_approval_still_enforces_the_mql_gate(
    session, seeded_world
):
    w = seeded_world
    code = await _channel(session, w)
    svc = LeadService(session, _actor(w.user_rep_a1))
    lead = await svc.create(
        subject="Approve me later", source_channel=code,
        region_id=w.region_a1.id, company_name="Iota",
    )
    assert lead.mql_status == MqlStatus.PENDING

    with pytest.raises(Conflict) as ei:
        await svc.sql_approve(lead.id)
    assert "MQL-approved" in str(ei.value)


@pytest.mark.asyncio
async def test_post_creation_sql_approval_still_enforces_bant(session, seeded_world):
    w = seeded_world
    code = await _channel(session, w)
    svc = LeadService(session, _actor(w.user_rep_a1))
    lead = await svc.create(
        subject="BANT gate holds", source_channel=code,
        region_id=w.region_a1.id, company_name="Kappa",
    )
    await LeadService(session, _actor(w.user_exec_a)).mql_approve(lead.id, score=60)

    with pytest.raises(Conflict) as ei:
        await svc.sql_approve(lead.id)
    assert ei.value.details.get("code") == "bant_incomplete"


@pytest.mark.asyncio
async def test_the_second_gate_advances_the_stage_to_qualified(session, seeded_world):
    w = seeded_world
    code = await _channel(session, w)
    svc = LeadService(session, _actor(w.user_rep_a1))
    lead = await svc.create(
        subject="Stage stays put", source_channel=code,
        region_id=w.region_a1.id, company_name="Lambda",
    )
    await LeadService(session, _actor(w.user_exec_a)).mql_approve(lead.id, score=80)
    await svc.set_bant(lead.id, {"budget": True, "authority": True, "need": True})
    before = lead.status

    assert before == LeadStatus.NEW

    approved = await svc.sql_approve(lead.id)
    assert approved.sql_status == SqlStatus.APPROVED
    assert approved.status == LeadStatus.QUALIFIED, (
        "clearing the last gate advances the stage (§5 as amended 2026-08-13)"
    )
    assert approved.sql_approved_by == w.user_rep_a1.id


@pytest.mark.asyncio
async def test_qualified_counts_follow_the_attribute_not_the_stage(
    session, seeded_world
):
    w = seeded_world
    mgr = await _user(session, w, UserRole.SALES_MANAGER)
    code = await _channel(session, w)

    lead = await LeadService(session, _actor(mgr)).create(
        subject="Counts by attribute", source_channel=code,
        region_id=w.region_a1.id, company_name="Mu", sql_approved=True,
    )
    assert lead.sql_status == SqlStatus.APPROVED
    lead.status = LeadStatus.ENGAGED
    await session.flush()
    assert lead.sql_status == SqlStatus.APPROVED


@pytest.mark.asyncio
async def test_an_mql_approval_can_also_be_the_trigger(session, seeded_world):
    w = seeded_world
    code = await _channel(session, w)
    svc = LeadService(session, _actor(w.user_rep_a1))
    lead = await svc.create(
        subject="Sales-qualified first", source_channel=code,
        region_id=w.region_a1.id, company_name="Nu", sql_approved=True,
    )
    assert lead.sql_status == SqlStatus.APPROVED
    assert lead.mql_status == MqlStatus.NOT_APPLICABLE
    assert lead.status == LeadStatus.NEW

    repaired = await LeadService(session, _actor(w.user_exec_a)).mql_approve(
        lead.id, score=77,
    )
    assert repaired.mql_status == MqlStatus.APPROVED
    assert repaired.status == LeadStatus.QUALIFIED


@pytest.mark.asyncio
async def test_it_advances_from_mid_lifecycle_not_only_from_new(session, seeded_world):
    w = seeded_world
    code = await _channel(session, w)
    svc = LeadService(session, _actor(w.user_rep_a1))
    lead = await svc.create(
        subject="Engaged then qualified", source_channel=code,
        region_id=w.region_a1.id, company_name="Xi",
    )
    await svc.change_status(lead.id, new_status=LeadStatus.ENGAGED, reason="Replied")
    await LeadService(session, _actor(w.user_exec_a)).mql_approve(lead.id, score=65)
    await svc.set_bant(lead.id, {"budget": True, "authority": True, "need": True})

    approved = await svc.sql_approve(lead.id)
    assert approved.status == LeadStatus.QUALIFIED


@pytest.mark.asyncio
async def test_a_rejected_gate_is_not_a_cleared_gate(session, seeded_world):
    w = seeded_world
    code = await _channel(session, w)
    svc = LeadService(session, _actor(w.user_rep_a1))
    lead = await svc.create(
        subject="Rejected MQL", source_channel=code,
        region_id=w.region_a1.id, company_name="Omicron",
    )
    lead.sql_status = SqlStatus.APPROVED
    lead.status = LeadStatus.ENGAGED
    await session.flush()

    rejected = await LeadService(session, _actor(w.user_exec_a)).mql_reject(
        lead.id, reason="Not a fit after all",
    )
    assert rejected.mql_status == MqlStatus.REJECTED
    assert rejected.status != LeadStatus.QUALIFIED
    assert rejected.status == LeadStatus.DISQUALIFIED


@pytest.mark.asyncio
async def test_it_never_touches_a_converted_lead(session, seeded_world):
    w = seeded_world
    code = await _channel(session, w)
    svc = LeadService(session, _actor(w.user_rep_a1))
    lead = await svc.create(
        subject="Already converted", source_channel=code,
        region_id=w.region_a1.id, company_name="Pi", sql_approved=True,
    )
    lead.status = LeadStatus.CONVERTED
    await session.flush()

    again = await LeadService(session, _actor(w.user_exec_a)).mql_approve(
        lead.id, score=90,
    )
    assert again.status == LeadStatus.CONVERTED, "must not move a converted lead"


@pytest.mark.asyncio
async def test_it_is_idempotent_and_writes_one_advance_row(session, seeded_world):
    from sqlalchemy import func, select as sa_select

    from src.models.audit_log import AuditLog

    w = seeded_world
    code = await _channel(session, w)
    svc = LeadService(session, _actor(w.user_rep_a1))
    lead = await svc.create(
        subject="Idempotent advance", source_channel=code,
        region_id=w.region_a1.id, company_name="Rho",
    )
    await LeadService(session, _actor(w.user_exec_a)).mql_approve(lead.id, score=70)
    await svc.set_bant(lead.id, {"budget": True, "authority": True, "need": True})
    await svc.sql_approve(lead.id)
    await session.flush()

    async def advance_rows() -> int:
        return (await session.execute(
            sa_select(func.count()).select_from(AuditLog).where(
                AuditLog.entity_id == lead.id,
                AuditLog.action == "lead.status_auto_advanced",
            )
        )).scalar_one()

    assert await advance_rows() == 1
    await svc.sql_approve(lead.id)
    await session.flush()
    assert await advance_rows() == 1


@pytest.mark.asyncio
async def test_sql_alone_with_mql_waived_does_not_qualify(session, seeded_world):
    w = seeded_world
    code = await _channel(session, w)
    svc = LeadService(session, _actor(w.user_rep_a1))
    lead = await svc.create(
        subject="SQL only", source_channel=code,
        region_id=w.region_a1.id, company_name="Sigma", sql_approved=True,
    )
    assert lead.mql_status == MqlStatus.NOT_APPLICABLE
    assert lead.sql_status == SqlStatus.APPROVED
    assert lead.status == LeadStatus.NEW

    now_approved = await LeadService(session, _actor(w.user_exec_a)).mql_approve(
        lead.id, score=55,
    )
    assert now_approved.status == LeadStatus.QUALIFIED


@pytest.mark.asyncio
async def test_rejecting_the_mql_gate_closes_the_lead(session, seeded_world):
    w = seeded_world
    code = await _channel(session, w)
    svc = LeadService(session, _actor(w.user_rep_a1))
    lead = await svc.create(
        subject="Rejected by marketing", source_channel=code,
        region_id=w.region_a1.id, company_name="Tau",
    )
    rejected = await LeadService(session, _actor(w.user_exec_a)).mql_reject(
        lead.id, reason="Wrong segment",
    )
    assert rejected.mql_status == MqlStatus.REJECTED
    assert rejected.status == LeadStatus.DISQUALIFIED


@pytest.mark.asyncio
async def test_rejecting_the_sql_gate_closes_the_lead(session, seeded_world):
    w = seeded_world
    code = await _channel(session, w)
    svc = LeadService(session, _actor(w.user_rep_a1))
    lead = await svc.create(
        subject="Rejected by sales", source_channel=code,
        region_id=w.region_a1.id, company_name="Upsilon",
    )
    rejected = await svc.sql_reject(lead.id, reason="No budget this year")
    assert rejected.sql_status == SqlStatus.REJECTED
    assert rejected.status == LeadStatus.DISQUALIFIED


@pytest.mark.asyncio
async def test_a_rejection_does_not_reach_back_into_a_converted_lead(
    session, seeded_world
):
    w = seeded_world
    code = await _channel(session, w)
    svc = LeadService(session, _actor(w.user_rep_a1))
    lead = await svc.create(
        subject="Converted then rejected", source_channel=code,
        region_id=w.region_a1.id, company_name="Phi",
    )
    lead.status = LeadStatus.CONVERTED
    await session.flush()

    rejected = await svc.sql_reject(lead.id, reason="Late objection")
    assert rejected.sql_status == SqlStatus.REJECTED
    assert rejected.status == LeadStatus.CONVERTED, (
        "a converted lead must not be disqualified by a gate rejection"
    )
