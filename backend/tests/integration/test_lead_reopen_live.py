
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from src.core.exceptions import Conflict, PermissionDenied, Validation
from src.models.audit_log import AuditLog
from src.models.lead import LeadStatus, MqlStatus, SqlStatus
from src.models.lead_source import LeadSource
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


async def _rejected_lead(session, w, *, stage: LeadStatus | None = None):
    code = await _channel(session, w)
    svc = LeadService(session, _actor(w.user_rep_a1))
    lead = await svc.create(
        subject=f"Rejected {uuid.uuid4().hex[:4]}", source_channel=code,
        region_id=w.region_a1.id, company_name="Reopen Co",
    )
    if stage is not None and stage != LeadStatus.NEW:
        await svc.change_status(lead.id, new_status=stage, reason="setup")
    await svc.sql_reject(lead.id, reason="Budget pulled")
    assert lead.status == LeadStatus.DISQUALIFIED
    return lead


@pytest.mark.asyncio
async def test_reject_then_reopen_then_qualify(session, seeded_world):
    w = seeded_world
    lead = await _rejected_lead(session, w)
    mgr = LeadService(session, _actor(w.user_exec_a))

    reopened = await mgr.reopen_lead(lead.id, reason="Rejected in error — budget confirmed")
    assert reopened.status == LeadStatus.NEW
    assert reopened.sql_status == SqlStatus.PENDING
    assert reopened.sql_approved_at is None
    assert reopened.sql_approved_by is None

    await mgr.mql_approve(lead.id, score=70)
    rep = LeadService(session, _actor(w.user_rep_a1))
    await rep.set_bant(lead.id, {"budget": True, "authority": True, "need": True})
    approved = await rep.sql_approve(lead.id)
    assert approved.sql_status == SqlStatus.APPROVED
    assert approved.status == LeadStatus.QUALIFIED


@pytest.mark.asyncio
async def test_an_mql_rejection_is_reopenable_too(session, seeded_world):
    w = seeded_world
    code = await _channel(session, w)
    rep = LeadService(session, _actor(w.user_rep_a1))
    lead = await rep.create(
        subject="Marketing said no", source_channel=code,
        region_id=w.region_a1.id, company_name="Undo Co",
    )
    mgr = LeadService(session, _actor(w.user_exec_a))
    await mgr.mql_reject(lead.id, reason="Wrong segment")
    assert lead.status == LeadStatus.DISQUALIFIED

    reopened = await mgr.reopen_lead(lead.id, reason="Segment was misread")
    assert reopened.mql_status == MqlStatus.PENDING
    assert reopened.mql_approved_at is None
    assert reopened.status == LeadStatus.NEW


@pytest.mark.asyncio
async def test_it_returns_the_lead_to_the_stage_it_actually_held(session, seeded_world):
    w = seeded_world
    lead = await _rejected_lead(session, w, stage=LeadStatus.ENGAGED)

    reopened = await LeadService(session, _actor(w.user_exec_a)).reopen_lead(
        lead.id, reason="Re-engaging",
    )
    assert reopened.status == LeadStatus.ENGAGED

    row = (await session.execute(
        select(AuditLog).where(
            AuditLog.entity_id == lead.id, AuditLog.action == "lead.reopened",
        )
    )).scalars().one()
    assert row.context["to"] == "engaged"
    assert row.context["prior_stage_basis"] == "audit_row"
    assert row.context["gates_reset"] == ["sql"]
    assert row.context["reason"] == "Re-engaging"


@pytest.mark.asyncio
async def test_a_lead_closed_before_any_audit_row_defaults_and_admits_it(
    session, seeded_world
):
    w = seeded_world
    code = await _channel(session, w)
    svc = LeadService(session, _actor(w.user_rep_a1))
    lead = await svc.create(
        subject="Legacy closure", source_channel=code,
        region_id=w.region_a1.id, company_name="Legacy Co",
    )
    lead.status = LeadStatus.DISQUALIFIED
    await session.flush()

    reopened = await LeadService(session, _actor(w.user_exec_a)).reopen_lead(
        lead.id, reason="Recovering an old lead",
    )
    assert reopened.status == LeadStatus.NEW
    row = (await session.execute(
        select(AuditLog).where(
            AuditLog.entity_id == lead.id, AuditLog.action == "lead.reopened",
        )
    )).scalars().one()
    assert row.context["prior_stage_basis"] == "defaulted_no_audit_row"
    assert "days_closed" not in row.context, "an unknown age must not be reported"


@pytest.mark.asyncio
async def test_a_rep_cannot_reopen(session, seeded_world):
    w = seeded_world
    lead = await _rejected_lead(session, w)
    with pytest.raises(PermissionDenied):
        await LeadService(session, _actor(w.user_rep_a1)).reopen_lead(
            lead.id, reason="I changed my mind",
        )


@pytest.mark.asyncio
async def test_a_reason_is_required(session, seeded_world):
    w = seeded_world
    lead = await _rejected_lead(session, w)
    svc = LeadService(session, _actor(w.user_exec_a))
    for blank in ("", "   "):
        with pytest.raises(Validation) as ei:
            await svc.reopen_lead(lead.id, reason=blank)
        assert ei.value.details.get("code") == "reopen_reason_required"


@pytest.mark.asyncio
async def test_an_open_lead_is_refused_not_silently_reset(session, seeded_world):
    w = seeded_world
    code = await _channel(session, w)
    rep = LeadService(session, _actor(w.user_rep_a1))
    lead = await rep.create(
        subject="Perfectly fine", source_channel=code,
        region_id=w.region_a1.id, company_name="Open Co",
    )
    with pytest.raises(Conflict) as ei:
        await LeadService(session, _actor(w.user_exec_a)).reopen_lead(
            lead.id, reason="No reason to",
        )
    assert ei.value.details.get("current") == "new"


@pytest.mark.asyncio
async def test_the_window_expires(session, seeded_world):
    w = seeded_world
    code = await _channel(session, w)
    svc = LeadService(session, _actor(w.user_rep_a1))
    lead = await svc.create(
        subject="Closed long ago", source_channel=code,
        region_id=w.region_a1.id, company_name="Stale Co",
    )
    lead.status = LeadStatus.DISQUALIFIED
    session.add(AuditLog(
        org_id=w.org_a.id,
        action="lead.status_auto_advanced",
        entity_type="leads",
        entity_id=lead.id,
        context={
            "from": "engaged", "to": "disqualified",
            "trigger": "qualification_gate_rejected", "gate": "sql",
        },
        created_at=datetime.now(UTC) - timedelta(days=91),
    ))
    await session.flush()

    with pytest.raises(Conflict) as ei:
        await LeadService(session, _actor(w.user_exec_a)).reopen_lead(
            lead.id, reason="Far too late",
        )
    assert ei.value.details.get("code") == "reopen_window_expired"


@pytest.mark.asyncio
async def test_a_lead_closed_without_conversion_is_recoverable_here(
    session, seeded_world
):
    w = seeded_world
    code = await _channel(session, w)
    rep = LeadService(session, _actor(w.user_rep_a1))
    lead = await rep.create(
        subject="Closed without conversion", source_channel=code,
        region_id=w.region_a1.id, company_name="Recoverable Co",
    )
    await rep.change_status(lead.id, new_status=LeadStatus.ENGAGED, reason="talked")
    await rep.close_without_conversion(lead.id, "Went quiet")
    assert lead.is_deleted and lead.status == LeadStatus.DISQUALIFIED

    binned, _ = await LeadService(session, _actor(w.user_exec_a)).list_deleted()
    assert lead.id not in {row.id for row in binned}, (
        "a closed lead is history, not a deletion — the bin must not offer it"
    )

    reopened = await LeadService(session, _actor(w.user_exec_a)).reopen_lead(
        lead.id, reason="Customer came back",
    )
    assert reopened.status == LeadStatus.ENGAGED
    assert reopened.is_deleted is False
    assert reopened.deleted_at is None
    assert reopened.close_without_conversion_reason is None

    row = (await session.execute(
        select(AuditLog).where(
            AuditLog.entity_id == lead.id, AuditLog.action == "lead.reopened",
        )
    )).scalars().one()
    assert row.context["soft_delete_lifted"] is True

    assert (await rep.get(lead.id)).id == lead.id


@pytest.mark.asyncio
async def test_an_admin_removed_lead_does_belong_to_the_recycle_bin(
    session, seeded_world
):
    w = seeded_world
    code = await _channel(session, w)
    rep = LeadService(session, _actor(w.user_rep_a1))
    lead = await rep.create(
        subject="Admin removed", source_channel=code,
        region_id=w.region_a1.id, company_name="Removed Co",
    )
    await rep.sql_reject(lead.id, reason="No fit")
    lead.admin_removed_at = datetime.now(UTC)
    lead.admin_removed_by = w.user_exec_a.id
    lead.is_deleted = True
    await session.flush()

    with pytest.raises(Conflict) as ei:
        await LeadService(session, _actor(w.user_exec_a)).reopen_lead(
            lead.id, reason="Bring it back",
        )
    assert ei.value.details.get("code") == "restore_from_recycle_bin_first"
    assert "administrator" in str(ei.value)


@pytest.mark.asyncio
async def test_the_sql_refusal_now_names_a_path_that_exists(session, seeded_world):
    w = seeded_world
    lead = await _rejected_lead(session, w)
    with pytest.raises(Conflict) as ei:
        await LeadService(session, _actor(w.user_rep_a1)).sql_approve(lead.id)
    assert ei.value.details.get("code") == "reopen_before_requalifying"
    assert "Re-open" in str(ei.value)


@pytest.mark.asyncio
async def test_a_closure_row_without_a_prior_stage_says_so(session, seeded_world):
    w = seeded_world
    code = await _channel(session, w)
    rep = LeadService(session, _actor(w.user_rep_a1))
    lead = await rep.create(
        subject="Thin closure row", source_channel=code,
        region_id=w.region_a1.id, company_name="Thin Co",
    )
    await rep.change_status(lead.id, new_status=LeadStatus.ENGAGED, reason="talked")
    lead.status = LeadStatus.DISQUALIFIED
    lead.is_deleted = True
    session.add(AuditLog(
        org_id=w.org_a.id,
        action="lead.closed_without_conversion",
        entity_type="leads",
        entity_id=lead.id,
        context={"reason": "Went quiet"},
    ))
    await session.flush()

    reopened = await LeadService(session, _actor(w.user_exec_a)).reopen_lead(
        lead.id, reason="Came back",
    )
    assert reopened.status == LeadStatus.NEW, "no recorded stage ⇒ default, not a guess"
    row = (await session.execute(
        select(AuditLog).where(
            AuditLog.entity_id == lead.id, AuditLog.action == "lead.reopened",
        )
    )).scalars().one()
    assert row.context["prior_stage_basis"] == "defaulted_no_prior_stage_recorded"
    assert "days_closed" in row.context
