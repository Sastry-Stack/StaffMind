
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from src.core.exceptions import Conflict, Validation
from src.models.audit_log import AuditLog
from src.models.lead import Lead, LeadStatus, MqlStatus, SqlStatus
from src.models.service_offering import ServiceOffering
from src.services.base import ActorContext
from src.services.opportunity_service import OpportunityService

pytestmark = pytest.mark.integration


def _actor(w, user=None, role="sales_ops"):
    u = user or w.user_exec_a
    return ActorContext(
        org_id=u.org_id, user_id=u.id, role=role,
        region_id=u.region_id, is_restricted_partner=False,
    )


async def _offering(session, org_id):
    off = ServiceOffering(org_id=org_id, name="Cloud", code=f"C-{uuid.uuid4().hex[:6]}")
    session.add(off)
    await session.flush()
    return off


async def _sql_approved_lead(session, w, *, description=None, account=True):
    lead = Lead(
        org_id=w.org_a.id,
        subject=f"Ask {uuid.uuid4().hex[:6]}",
        source_channel="inbound_marketing",
        region_id=w.region_a1.id,
        owner_user_id=w.user_rep_a1.id,
        account_id=w.account_a1.id if account else None,
        company_name=None if account else "Netnew Co",
        status=LeadStatus.QUALIFIED,
        mql_status=MqlStatus.APPROVED,
        sql_status=SqlStatus.APPROVED,
        description=description,
    )
    session.add(lead)
    await session.flush()
    return lead


@pytest.mark.asyncio
async def test_a_lead_with_no_notes_is_refused(session, seeded_world):
    w = seeded_world
    off = await _offering(session, w.org_a.id)
    lead = await _sql_approved_lead(session, w, description=None)

    with pytest.raises(Validation) as err:
        await OpportunityService(session, _actor(w)).convert_lead(
            lead_id=lead.id, name="Should not convert",
            service_offering_id=off.id, tcv_currency="USD",
        )
    assert "no notes" in str(err.value).lower()
    assert (err.value.details or {}).get("field") == "lead_notes"


@pytest.mark.asyncio
async def test_supplying_notes_converts_AND_writes_them_to_the_lead(
    session, seeded_world
):
    w = seeded_world
    off = await _offering(session, w.org_a.id)
    lead = await _sql_approved_lead(session, w, description=None)

    opp = await OpportunityService(session, _actor(w)).convert_lead(
        lead_id=lead.id, name="Converted with notes",
        service_offering_id=off.id, tcv_currency="USD",
        lead_notes="  They need SSO before their December audit.  ",
    )
    assert opp is not None
    await session.refresh(lead)
    assert lead.description == "They need SSO before their December audit."


@pytest.mark.asyncio
async def test_writing_the_notes_is_audited(session, seeded_world):
    w = seeded_world
    off = await _offering(session, w.org_a.id)
    lead = await _sql_approved_lead(session, w, description=None)

    await OpportunityService(session, _actor(w)).convert_lead(
        lead_id=lead.id, name="Audited", service_offering_id=off.id,
        tcv_currency="USD", lead_notes="Renewal plus expansion.",
    )
    row = (
        await session.execute(
            select(AuditLog)
            .where(AuditLog.action == "lead.notes_added_on_convert")
            .where(AuditLog.entity_id == lead.id)
        )
    ).scalars().one()
    assert row.context["reason"] == "required to convert"


@pytest.mark.asyncio
async def test_a_lead_that_already_has_notes_converts_untouched(
    session, seeded_world
):
    w = seeded_world
    off = await _offering(session, w.org_a.id)
    lead = await _sql_approved_lead(session, w, description="Original ask from the call.")

    await OpportunityService(session, _actor(w)).convert_lead(
        lead_id=lead.id, name="Already had notes",
        service_offering_id=off.id, tcv_currency="USD",
    )
    await session.refresh(lead)
    assert lead.description == "Original ask from the call."


@pytest.mark.asyncio
async def test_supplied_notes_never_overwrite_what_the_rep_wrote(
    session, seeded_world
):
    w = seeded_world
    off = await _offering(session, w.org_a.id)
    lead = await _sql_approved_lead(session, w, description="The real ask.")

    await OpportunityService(session, _actor(w)).convert_lead(
        lead_id=lead.id, name="Notes ignored", service_offering_id=off.id,
        tcv_currency="USD", lead_notes="Something a converter typed.",
    )
    await session.refresh(lead)
    assert lead.description == "The real ask."


@pytest.mark.asyncio
async def test_whitespace_is_not_notes(session, seeded_world):
    w = seeded_world
    off = await _offering(session, w.org_a.id)
    lead = await _sql_approved_lead(session, w, description="   ")

    with pytest.raises(Validation):
        await OpportunityService(session, _actor(w)).convert_lead(
            lead_id=lead.id, name="Blank", service_offering_id=off.id,
            tcv_currency="USD", lead_notes="   \n  ",
        )


@pytest.mark.asyncio
async def test_the_missing_account_is_still_reported_first(session, seeded_world):
    w = seeded_world
    off = await _offering(session, w.org_a.id)
    lead = await _sql_approved_lead(session, w, description=None, account=False)
    lead.company_name = None
    await session.flush()

    with pytest.raises(Validation) as err:
        await OpportunityService(session, _actor(w)).convert_lead(
            lead_id=lead.id, name="Unanchored", service_offering_id=off.id,
            tcv_currency="USD",
        )
    assert "auto_account_name" in str(err.value)


@pytest.mark.asyncio
async def test_the_gate_does_not_replace_the_existing_preconditions(
    session, seeded_world
):
    w = seeded_world
    off = await _offering(session, w.org_a.id)
    lead = await _sql_approved_lead(session, w, description=None)
    lead.sql_status = SqlStatus.PENDING
    await session.flush()

    with pytest.raises(Conflict) as err:
        await OpportunityService(session, _actor(w)).convert_lead(
            lead_id=lead.id, name="Not approved", service_offering_id=off.id,
            tcv_currency="USD", lead_notes="Notes present, gate still applies.",
        )
    assert "SQL-approved" in str(err.value)
