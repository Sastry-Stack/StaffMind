"""A new-company lead carries its own company details onto the account.

Rule 11: a lead is EITHER a net-new company (these fields) OR against an
existing account (never these fields). Conversion copies them onto the account
it creates; audit rows name the prior and the new value.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from src.core.exceptions import Validation
from src.models.account import Account
from src.models.audit_log import AuditLog
from src.models.industry_type import IndustryType
from src.models.lead import SqlStatus
from src.models.lead_source import LeadSource
from src.models.service_offering import ServiceOffering
from src.services.contact_service import ContactService
from src.services.lead_service import LeadService
from src.services.opportunity_service import OpportunityService

pytestmark = pytest.mark.integration

REFUSAL = (
    "Company details belong to a lead for a new company; "
    "this lead is against an account."
)


async def _channel(session, seeded_world) -> str:
    code = f"cf-src-{uuid.uuid4().hex[:6]}"
    session.add(LeadSource(org_id=seeded_world.org_a.id, code=code, label="Inbound"))
    await session.flush()
    return code


async def _industry(session) -> IndustryType:
    ind = IndustryType(name=f"Maritime {uuid.uuid4().hex[:6]}")
    session.add(ind)
    await session.flush()
    return ind


@pytest.mark.asyncio
async def test_a_new_company_lead_carries_its_company_fields_to_the_account_on_conversion(
    session, seeded_world, actor_for
):
    w = seeded_world
    rep = actor_for(w.user_rep_a1)
    ind = await _industry(session)
    name = f"Carry Co {uuid.uuid4().hex[:8]}"
    lead = await LeadService(session, rep).create(
        subject=f"Carry {uuid.uuid4().hex[:6]}",
        source_channel=await _channel(session, w),
        region_id=w.region_a1.id,
        company_name=name,
        company_website="https://carry.example",
        company_industry_type_id=ind.id,
        company_employee_count=420,
        company_city="Rotterdam",
        company_country="NL",
    )
    assert lead.company_website == "https://carry.example"
    lead.sql_status = SqlStatus.APPROVED
    off = ServiceOffering(org_id=w.org_a.id, name="Svc", code=f"S-{uuid.uuid4().hex[:6]}")
    session.add(off)
    await session.flush()
    await OpportunityService(session, rep).convert_lead(
        lead_notes="Fixture notes for conversion.",
        lead_id=lead.id,
        name=f"Deal {uuid.uuid4().hex[:6]}",
        service_offering_id=off.id,
        tcv_currency="USD",
    )
    await session.flush()
    acct = (await session.execute(
        select(Account).where(Account.id == lead.account_id)
    )).scalar_one()
    assert acct.name == name
    assert acct.website == "https://carry.example"
    assert acct.industry_type_id == ind.id
    assert acct.employee_count == 420
    assert acct.address_city == "Rotterdam"
    assert acct.country  # normalised from NL by the account service


@pytest.mark.asyncio
async def test_company_fields_on_an_account_lead_are_refused(
    session, seeded_world, actor_for
):
    w = seeded_world
    rep = actor_for(w.user_rep_a1)
    svc = LeadService(session, rep)
    channel = await _channel(session, w)
    with pytest.raises(Validation) as exc:
        await svc.create(
            subject=f"Refuse {uuid.uuid4().hex[:6]}",
            source_channel=channel,
            region_id=w.region_a1.id,
            account_id=w.account_a1.id,
            company_city="Oslo",
        )
    assert REFUSAL in str(exc.value)

    ok = await svc.create(
        subject=f"Plain {uuid.uuid4().hex[:6]}",
        source_channel=channel,
        region_id=w.region_a1.id,
        account_id=w.account_a1.id,
    )
    with pytest.raises(Validation) as exc2:
        await svc.update(ok.id, company_website="https://x.example")
    assert REFUSAL in str(exc2.value)


@pytest.mark.asyncio
async def test_lead_update_audits_prior_and_new_for_company_website(
    session, seeded_world, actor_for
):
    w = seeded_world
    rep = actor_for(w.user_rep_a1)
    svc = LeadService(session, rep)
    lead = await svc.create(
        subject=f"Audit {uuid.uuid4().hex[:6]}",
        source_channel=await _channel(session, w),
        region_id=w.region_a1.id,
        company_name="Audit Co",
        company_website="https://old.example",
    )
    await svc.update(lead.id, company_website="https://new.example")
    row = (await session.execute(
        select(AuditLog)
        .where(AuditLog.entity_id == lead.id, AuditLog.action == "lead.updated")
    )).scalars().one()
    assert row.context["prior"]["company_website"] == "https://old.example"
    assert row.context["changed"]["company_website"] == "https://new.example"


@pytest.mark.asyncio
async def test_contact_update_audits_prior_and_new(session, seeded_world, actor_for):
    w = seeded_world
    rep = actor_for(w.user_rep_a1)
    svc = ContactService(session, rep)
    contact = await svc.create(
        account_id=w.account_a1.id,
        first_name="Ada",
        last_name="Lovelace",
        email=f"ada.{uuid.uuid4().hex[:6]}@x.example",
        phone="111",
    )
    await svc.update(contact.id, phone="222")
    row = (await session.execute(
        select(AuditLog)
        .where(AuditLog.entity_id == contact.id, AuditLog.action == "contact.updated")
    )).scalars().one()
    assert row.context["prior"] == {"phone": "111"}
    assert row.context["changed"] == {"phone": "222"}


@pytest.mark.asyncio
async def test_a_company_detail_can_be_cleared_through_update(
    session, seeded_world, actor_for
):
    w = seeded_world
    svc = LeadService(session, actor_for(w.user_rep_a1))
    lead = await svc.create(
        subject=f"Clear {uuid.uuid4().hex[:6]}",
        source_channel=await _channel(session, w),
        region_id=w.region_a1.id,
        company_name="Clear Co",
        company_website="https://gone.example",
        company_city="Oslo",
    )
    # Untouched when not mentioned.
    await svc.update(lead.id, company_city="Bergen")
    assert lead.company_website == "https://gone.example"
    await svc.update(lead.id, company_website=None)
    assert lead.company_website is None
    assert lead.company_city == "Bergen"
    rows = (await session.execute(
        select(AuditLog).where(
            AuditLog.entity_id == lead.id, AuditLog.action == "lead.updated"
        )
    )).scalars().all()
    cleared = [r for r in rows if "company_website" in r.context["changed"]]
    assert len(cleared) == 1
    assert cleared[0].context["prior"]["company_website"] == "https://gone.example"
    assert cleared[0].context["changed"]["company_website"] is None


@pytest.mark.asyncio
async def test_clearing_on_an_account_lead_is_fine_but_a_value_is_refused(
    session, seeded_world, actor_for
):
    w = seeded_world
    svc = LeadService(session, actor_for(w.user_rep_a1))
    lead = await svc.create(
        subject=f"Acct {uuid.uuid4().hex[:6]}",
        source_channel=await _channel(session, w),
        region_id=w.region_a1.id,
        account_id=w.account_a1.id,
    )
    await svc.update(lead.id, company_city=None)  # clearing: allowed
    with pytest.raises(Validation):
        await svc.update(lead.id, company_city="Oslo")


@pytest.mark.asyncio
async def test_setting_an_account_on_update_clears_the_company_details(
    session, seeded_world, actor_for
):
    w = seeded_world
    svc = LeadService(session, actor_for(w.user_rep_a1))
    lead = await svc.create(
        subject=f"Switch {uuid.uuid4().hex[:6]}",
        source_channel=await _channel(session, w),
        region_id=w.region_a1.id,
        company_name="Switch Co",
        company_website="https://switch.example",
        company_employee_count=12,
    )
    await svc.update(lead.id, account_id=w.account_a1.id)
    assert lead.company_website is None
    assert lead.company_employee_count is None
    row = (await session.execute(
        select(AuditLog).where(
            AuditLog.entity_id == lead.id, AuditLog.action == "lead.updated"
        )
    )).scalars().one()
    assert row.context["prior"]["company_website"] == "https://switch.example"
    assert row.context["changed"]["company_website"] is None
    assert row.context["prior"]["company_employee_count"] == 12
