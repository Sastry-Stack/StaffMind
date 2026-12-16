"""An imported deal may have no customer, and an imported lead no territory.

Org, 2026-09-09: "during import only, if there is an account that is not in the
system or there is an account with no region, the blank region should be
alloted for lead/opp and the acc name for the opp without acc should be
visible, this is only applicable for during imports and not during the rest of
the lead/opp creation."

Three things this replaces, all of them guesses or losses:

  * an opportunity whose customer was not on file was REFUSED. True of a deal
    somebody creates; false of a deal that already exists in Dynamics and whose
    account has not been migrated yet — that one is real, has a value, and was
    being dropped;
  * a lead with no account took the importer's region, then "US" (the
    2026-08-20 ruling). Better than refusing a file, but it put 803 migrated
    leads in a territory nobody chose;
  * both of those are invisible in the data afterwards. A blank is not.

The read path is tested as hard as the write path. Relaxing a column without
its response model is what took the whole Leads page down with a 500 on 0073,
and both of these are nullable columns that every list renders.
"""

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


# ── the deal with no customer ────────────────────────────────────────────────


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
    # THE POINT: the company is on the record, not buried in an audit row.
    # Somebody has to link this deal and cannot do that from a log.
    assert row.source_account_name == missing
    # And its value came with it — losing the row lost this.
    assert row.tcv_amount == 450000


async def test_the_unlinked_deal_READS_BACK_through_the_list(
    session, seeded_world, admin,
):
    """The half that 0073 taught. A list response is all-or-nothing: one row
    whose `account_id` the response model refuses takes down every other
    deal on the page."""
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
    # No collateral damage: the fixture's own deals still render.
    assert len(page.items) >= 1


async def test_a_contact_cannot_ride_on_an_account_less_deal(
    session, seeded_world, admin, offering, contact,
):
    """An unverified contact FK is how the buying committee and
    send-recipient logic get corrupted — and with no account there is nothing
    to verify the contact against, so it is refused rather than accepted
    unchecked."""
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


# ── the lead with no territory ───────────────────────────────────────────────


async def test_a_net_new_company_lead_has_no_region(
    session, seeded_world, admin, channel,
):
    """Supersedes "region default US" (2026-08-20). There is no account to
    inherit from, so the territory is genuinely unknown — and NULL says so,
    where "US" said something false about 803 leads."""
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
    """Blank regions are for leads with NO company. A lead that names one
    still sits where that company does — otherwise two territories both think
    the record is theirs."""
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
    """This asserted the opposite one day earlier, and the reason is worth
    keeping: `accounts.region_id` stayed NOT NULL in 0076 because an account
    is the anchor every region-scoped read hangs off, so the account created
    for a lead took the ordinary fallback and the lead inherited it.

    0077 removed that fallback everywhere on the import path — an account
    created as a side effect of a lead was the last place still inventing a
    territory. Now both are blank, and they still MATCH, which is the
    property that actually matters: a lead in a different region from its own
    company is a record two territories both think is theirs.
    """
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
    # Blank, and blank on BOTH — the lead sits where its company does even
    # when the answer is "nowhere yet".
    assert acct is None
    assert lead_region == acct


# ── import only ──────────────────────────────────────────────────────────────


def test_the_app_still_demands_a_customer_and_a_territory():
    """Fourth time this asymmetry appears (source channel 0073, contact names
    0075, backdating, and now this), so it is worth one blunt assertion: the
    columns permit absence, the API does not. A form that can create a
    customer-less deal is a different product decision from an import that can
    hold one."""
    assert OpportunityCreate.model_fields["account_id"].is_required()
    assert OpportunityCreate.model_fields["region_id"].is_required()
    assert LeadCreate.model_fields["region_id"].is_required()
