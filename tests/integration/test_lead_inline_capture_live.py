"""Lead inline capture (0043) — person + company on the lead, seeded on convert.

A real inbound lead is a person at a company before any Contact/Account row
exists. Capturing them on the lead must be frictionless, and converting must
NOT make the rep re-key: the company_name seeds the Account and the person
fields seed the Contact automatically.
"""

from __future__ import annotations

import uuid

import pytest

from src.models.contact import Contact
from src.models.lead import MqlStatus, SourceChannel, SqlStatus
from src.models.lead_source import LeadSource
from src.models.service_offering import ServiceOffering
from src.services.lead_service import LeadService
from src.services.opportunity_service import OpportunityService

pytestmark = pytest.mark.integration


@pytest.mark.asyncio
async def test_inline_capture_persists_and_convert_seeds_contact_and_account(
    session, seeded_world, actor_for
):
    w = seeded_world
    channel = SourceChannel.INBOUND_MARKETING.value
    session.add(LeadSource(org_id=w.org_a.id, code=channel, label="Inbound"))
    off = ServiceOffering(org_id=w.org_a.id, name="Svc", code=f"S-{uuid.uuid4().hex[:6]}")
    session.add(off)
    await session.flush()

    email = f"rakesh.{uuid.uuid4().hex[:6]}@murrayirrigation.example"
    lead = await LeadService(session, actor_for(w.user_exec_a)).create(
        subject="SEER 5.0 — predictive analytics interest",
        source_channel=channel,
        region_id=w.region_a1.id,
        contact_first_name="Rakesh",
        contact_last_name="Mehta",
        contact_email=email,
        contact_title="Project Manager, ICT Transformation",
        company_name=f"Murray Irrigation {uuid.uuid4().hex[:6]}",
        description="Reached out via our website for D365.",
    )
    # Captured inline — no Contact/Account row needed at capture time.
    assert lead.account_id is None
    assert lead.primary_contact_id is None
    assert lead.contact_first_name == "Rakesh"
    assert lead.contact_email == email

    # Qualify (gate mechanics tested elsewhere) then convert.
    lead.mql_status = MqlStatus.APPROVED
    lead.sql_status = SqlStatus.APPROVED
    await session.flush()

    opp = await OpportunityService(session, actor_for(w.user_exec_a)).convert_lead(
        lead_id=lead.id,
        name="Murray — SEER 5.0",
        service_offering_id=off.id,
        tcv_currency="USD",
    )
    await session.refresh(lead)

    # company_name seeded the Account; person fields seeded the Contact —
    # nothing re-keyed, and the opportunity is wired to both.
    assert lead.account_id is not None, "company_name should seed the Account on convert"
    assert lead.primary_contact_id is not None, "person fields should seed the Contact on convert"
    assert opp.account_id == lead.account_id
    assert opp.primary_contact_id == lead.primary_contact_id

    contact = await session.get(Contact, lead.primary_contact_id)
    assert contact is not None
    assert contact.email == email
    assert contact.first_name == "Rakesh"
    assert contact.account_id == lead.account_id
