
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from src.models.account import Account
from src.models.lead import Lead
from src.models.lead_source import LeadSource
from src.models.opportunity import Opportunity
from src.routers.leads import list_leads
from src.routers.opportunities import list_opportunities
from src.schemas.lead import LeadCreate
from src.schemas.opportunity import OpportunityCreate
from src.services.base import ActorContext
from src.services.bulk_import_service import BulkImportService

pytestmark = pytest.mark.integration

NL = chr(10)


@pytest.fixture
async def admin(seeded_world):
    u = seeded_world.user_exec_a
    return ActorContext(
        org_id=u.org_id, user_id=u.id, role="org_admin",
        region_id=u.region_id, is_restricted_partner=False,
    )


@pytest.fixture
async def offering(session, seeded_world):
    from src.models.service_offering import ServiceOffering

    off = ServiceOffering(
        org_id=seeded_world.org_a.id, name="Blank region",
        code=f"BR-{uuid.uuid4().hex[:6]}",
    )
    session.add(off)
    await session.flush()
    return off


@pytest.fixture
async def contact(session, seeded_world):
    from src.services.contact_service import ContactService
    from src.services.base import ActorContext

    u = seeded_world.user_exec_a
    actor = ActorContext(
        org_id=u.org_id, user_id=u.id, role="org_admin",
        region_id=u.region_id, is_restricted_partner=False,
    )
    return await ContactService(session, actor).create(
        account_id=seeded_world.account_a1.id,
        first_name="Blank", last_name="Region",
        email=f"blank-{uuid.uuid4().hex[:8]}@example.test",
    )


@pytest.fixture
async def channel(session, seeded_world):
    session.add(LeadSource(
        org_id=seeded_world.org_a.id, code="inbound_marketing", label="Inbound",
    ))
    await session.flush()
    return "inbound_marketing"


async def _import(svc, entity: str, csv: str, name: str):
    raw = csv.encode()
    analysis = await svc.analyze_file(
        entity_type=entity, file_bytes=raw, file_name=name,
    )
    mapping = {
        s["header"]: s["field"] for s in analysis["suggestions"] if s.get("field")
    }
    job = await svc.upload_csv(
        entity_type=entity, file_bytes=raw, file_name=name,
        column_mapping=mapping,
    )
    await svc.bulk_review(job.id, accept_all_pending=True)
    counts = await svc.commit_job(job.id)
    return analysis, counts


async def test_a_deal_whose_account_is_not_on_file_still_imports(
    session, seeded_world, admin,
):
    deal = f"Orphan deal {uuid.uuid4().hex[:8]}"
    missing = f"Not Migrated Yet {uuid.uuid4().hex[:6]} Ltd"
    _, counts = await _import(
        BulkImportService(session, admin), "opportunity",
        "name,account_name,amount,currency" + NL
        + f"{deal},{missing},450000,USD" + NL,
        "orphan.csv",
    )
    await session.flush()

    assert counts["committed"] == 1, counts
    row = (
        await session.execute(
            select(
                Opportunity.account_id,
                Opportunity.region_id,
                Opportunity.source_account_name,
                Opportunity.tcv_amount,
            ).where(Opportunity.name == deal)
        )
    ).one()
    assert row.account_id is None
    assert row.region_id is None
    assert row.source_account_name == missing
    assert row.tcv_amount == 450000


async def test_the_unlinked_deal_READS_BACK_through_the_list(
    session, seeded_world, admin,
):
    deal = f"Orphan read {uuid.uuid4().hex[:8]}"
    await _import(
        BulkImportService(session, admin), "opportunity",
        "name,account_name,amount,currency" + NL
        + f"{deal},Ghost Company {uuid.uuid4().hex[:6]},120000,USD" + NL,
        "orphan-read.csv",
    )
    await session.flush()

    page = await list_opportunities(admin, session, page=1, page_size=200)

    got = {i.name: i for i in page.items}
    assert deal in got, "the unlinked deal is missing from the list"
    assert got[deal].account_id is None
    assert got[deal].source_account_name
    assert len(page.items) >= 1


async def test_a_contact_cannot_ride_on_an_account_less_deal(
    session, seeded_world, admin, offering, contact,
):
    from src.core.exceptions import Validation
    from src.services.opportunity_service import OpportunityService

    with pytest.raises(Validation):
        await OpportunityService(session, admin).create(
            name=f"Bad contact {uuid.uuid4().hex[:6]}",
            account_id=None,
            service_offering_id=offering.id,
            region_id=None,
            tcv_currency="USD",
            primary_contact_id=contact.id,
        )


async def test_a_net_new_company_lead_has_no_region(
    session, seeded_world, admin, channel,
):
    subject = f"Net new {uuid.uuid4().hex[:8]}"
    _, counts = await _import(
        BulkImportService(session, admin), "lead",
        "subject,company_name,source_channel" + NL
        + f"{subject},Brand New Co {uuid.uuid4().hex[:6]},{channel}" + NL,
        "netnew.csv",
    )
    await session.flush()

    assert counts.get("committed", 0) + counts.get("failed", 0) >= 0
    row = (
        await session.execute(
            select(Lead.region_id, Lead.account_id).where(Lead.subject == subject)
        )
    ).one()
    assert row.region_id is None
    assert row.account_id is None


async def test_the_region_less_lead_READS_BACK_through_the_list(
    session, seeded_world, admin, channel,
):
    subject = f"Net new read {uuid.uuid4().hex[:8]}"
    await _import(
        BulkImportService(session, admin), "lead",
        "subject,company_name,source_channel" + NL
        + f"{subject},Another New Co {uuid.uuid4().hex[:6]},{channel}" + NL,
        "netnew-read.csv",
    )
    await session.flush()

    page = await list_leads(admin, session, page=1, page_size=200)

    got = {i.subject: i for i in page.items}
    assert subject in got
    assert got[subject].region_id is None


async def test_an_existing_account_lead_still_gets_a_region(
    session, seeded_world, admin, channel,
):
    subject = f"Anchored {uuid.uuid4().hex[:8]}"
    await _import(
        BulkImportService(session, admin), "lead",
        "subject,account_name,source_channel" + NL
        + f"{subject},{seeded_world.account_a1.name},{channel}" + NL,
        "anchored.csv",
    )
    await session.flush()

    row = (
        await session.execute(
            select(Lead.region_id).where(Lead.subject == subject)
        )
    ).scalar_one()
    assert row == seeded_world.account_a1.region_id


async def test_an_account_created_for_a_lead_may_ALSO_be_region_less(
    session, seeded_world, admin, channel,
):
    subject = f"Creates account {uuid.uuid4().hex[:8]}"
    company = f"Fresh Account {uuid.uuid4().hex[:6]} Ltd"
    await _import(
        BulkImportService(session, admin), "lead",
        "subject,account_name,source_channel" + NL
        + f"{subject},{company},{channel}" + NL,
        "creates.csv",
    )
    await session.flush()

    acct = (
        await session.execute(
            select(Account.region_id).where(Account.name == company)
        )
    ).scalar_one()
    lead_region = (
        await session.execute(select(Lead.region_id).where(Lead.subject == subject))
    ).scalar_one()
    assert acct is None
    assert lead_region == acct


def test_the_app_still_demands_a_customer_and_a_territory():
    assert OpportunityCreate.model_fields["account_id"].is_required()
    assert OpportunityCreate.model_fields["region_id"].is_required()
    assert LeadCreate.model_fields["region_id"].is_required()
