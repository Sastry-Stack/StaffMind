
from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from src.models.account import Account
from src.models.contact import Contact
from src.models.lead import Lead
from src.models.opportunity import CloseOutcome, Opportunity, OppHeat, OppStage
from src.models.service_offering import ServiceOffering
from src.services.base import ActorContext
from src.core.exceptions import Validation
from src.services.bulk_import_service import BulkImportService
from src.services.lead_service import LeadService

pytestmark = pytest.mark.integration

NL = chr(10)
SYSTEM = "dynamics"


def _admin(w):
    u = w.user_exec_a
    return ActorContext(
        org_id=u.org_id, user_id=u.id, role="org_admin",
        region_id=u.region_id, is_restricted_partner=False,
    )


async def _import(
    session, actor, entity, csv_text, *,
    accept_dupes=False, source_channel=None,
):
    svc = BulkImportService(session, actor)
    job = await svc.upload_csv(
        entity_type=entity,
        file_bytes=csv_text.encode("utf-8"),
        file_name=f"D365 {entity}s.csv",
        source_system=SYSTEM,
        source_channel=source_channel,
    )
    await svc.bulk_review(
        job.id, accept_all_pending=True, accept_duplicates=accept_dupes,
    )
    counts = await svc.commit_job(job.id)
    await session.flush()
    return job, counts


async def _errors(session, job_id):
    from src.models.bulk_import import BulkImportRow

    rows = (
        await session.execute(
            select(BulkImportRow).where(BulkImportRow.job_id == job_id)
        )
    ).scalars().all()
    return [
        (r.row_number, r.status, r.validation_error)
        for r in rows
        if r.validation_error
    ]


@pytest.fixture
async def offering(session, seeded_world):
    off = ServiceOffering(
        org_id=seeded_world.org_a.id, name="Cloud",
        code=f"CLD-{uuid.uuid4().hex[:6]}",
    )
    session.add(off)
    await session.flush()
    return off


@pytest.fixture
def tag():
    return uuid.uuid4().hex[:6]


@pytest.fixture
async def accounts_imported(session, seeded_world, tag):
    w = seeded_world
    csv_text = NL.join([
        "source_record_id,name,phone,address_city,region,owner_email",
        f"acct-{tag}-1,Ridgeline Manufacturing {tag},+1 415 555 0100,Akron,"
        f"{w.region_a1.code},{w.user_rep_a1.email}",
        f"acct-{tag}-2,Harbour Logistics {tag},,Rotterdam,"
        f"{w.region_a1.code},{w.user_rep_a1.email}",
        "",
    ])
    job, counts = await _import(session, _admin(w), "account", csv_text)
    assert counts["committed"] == 2, await _errors(session, job.id)
    return f"Ridgeline Manufacturing {tag}", f"Harbour Logistics {tag}"


@pytest.mark.asyncio
async def test_accounts_land_with_their_provenance(
    session, seeded_world, tag, accounts_imported
):
    ridgeline, _ = accounts_imported
    acct = (
        await session.execute(
            select(Account).where(Account.name == ridgeline)
        )
    ).scalars().one()
    assert acct.source_system == SYSTEM
    assert acct.source_record_id == f"acct-{tag}-1"
    assert acct.address_city == "Akron"
    assert acct.phone == "+1 415 555 0100"
    harbour = (
        await session.execute(
            select(Account).where(Account.name == accounts_imported[1])
        )
    ).scalars().one()
    assert harbour.phone is None


@pytest.mark.asyncio
async def test_a_contact_finds_its_account_by_company_name(
    session, seeded_world, tag, accounts_imported
):
    w = seeded_world
    ridgeline, _ = accounts_imported
    csv_text = NL.join([
        "source_record_id,first_name,last_name,email,phone,account_name",
        f"cont-{tag}-1,Dana,Whitfield,dana@ridgeline.test,+1 415 555 0111,"
        f"{ridgeline}",
        "",
    ])
    job, counts = await _import(session, _admin(w), "contact", csv_text)
    assert counts["committed"] == 1, await _errors(session, job.id)

    contact = (
        await session.execute(
            select(Contact).where(Contact.source_record_id == f"cont-{tag}-1")
        )
    ).scalars().one()
    acct = (
        await session.execute(
            select(Account).where(Account.name == ridgeline)
        )
    ).scalars().one()
    assert contact.account_id == acct.id


@pytest.mark.asyncio
async def test_a_contact_with_no_email_still_imports_and_stays_identifiable(
    session, seeded_world, tag, accounts_imported
):
    w = seeded_world
    ridgeline, _ = accounts_imported
    csv_text = NL.join([
        "source_record_id,first_name,last_name,email,account_name",
        f"cont-{tag}-2,Marcus,Ilic,,{ridgeline}",
        "",
    ])
    job, counts = await _import(session, _admin(w), "contact", csv_text)
    assert counts["committed"] == 1, await _errors(session, job.id)
    contact = (
        await session.execute(
            select(Contact).where(Contact.source_record_id == f"cont-{tag}-2")
        )
    ).scalars().one()
    assert contact.email is None


@pytest.mark.asyncio
async def test_an_unmatched_company_imports_the_person_unlinked(
    session, seeded_world, tag, accounts_imported
):
    from src.models.audit_log import AuditLog

    w = seeded_world
    csv_text = NL.join([
        "source_record_id,first_name,last_name,email,account_name",
        f"cont-{tag}-9,Nobody,Here,nobody@nowhere.test,Definitely Not Ours {tag}",
        "",
    ])
    job, counts = await _import(session, _admin(w), "contact", csv_text)
    assert counts["committed"] == 1, await _errors(session, job.id)

    contact = (
        await session.execute(
            select(Contact).where(Contact.source_record_id == f"cont-{tag}-9")
        )
    ).scalars().one()
    assert contact.account_id is None
    assert contact.email == "nobody@nowhere.test"

    made = (
        await session.execute(
            select(func.count(Account.id)).where(
                Account.name == f"Definitely Not Ours {tag}"
            )
        )
    ).scalar_one()
    assert made == 0

    audits = (
        await session.execute(
            select(AuditLog)
            .where(AuditLog.entity_id == contact.id)
            .where(AuditLog.action == "bulk_import.contact_account_unresolved")
        )
    ).scalars().all()
    assert audits
    assert audits[-1].context["named_account"] == f"Definitely Not Ours {tag}"


@pytest.mark.asyncio
async def test_an_opportunity_with_no_matching_account_imports_unlinked(
    session, seeded_world, tag, accounts_imported, offering
):
    from src.models.opportunity import Opportunity

    w = seeded_world
    ghost = f"Definitely Not Ours {tag}"
    csv_text = NL.join([
        "source_record_id,name,account_name,amount,currency,"
        "expected_close_date,service_offering,region",
        f"opp-{tag}-ghost,Ghost deal {tag},{ghost},50000,"
        f"USD,2027-01-31,Cloud,{w.region_a1.code}",
        "",
    ])
    job, counts = await _import(session, _admin(w), "opportunity", csv_text)
    assert counts["committed"] == 1, await _errors(session, job.id)

    row = (
        await session.execute(
            select(Opportunity.account_id, Opportunity.source_account_name,
                   Opportunity.tcv_amount)
            .where(Opportunity.name == f"Ghost deal {tag}")
        )
    ).one()
    assert row.account_id is None
    assert row.source_account_name == ghost
    assert row.tcv_amount == 50000


@pytest.mark.asyncio
async def test_the_preview_says_which_of_the_three_things_will_happen(
    session, seeded_world, tag, accounts_imported
):
    w = seeded_world
    ghost = f"Definitely Not Ours {tag}"
    svc = BulkImportService(session, _admin(w))

    contact_csv = NL.join([
        "first_name,last_name,email,account_name",
        f"A,B,a.b@x.test,{ghost}",
        "",
    ])
    plan = (await svc.analyze_file(
        entity_type="contact", file_bytes=contact_csv.encode(),
        file_name="c.csv",
    ))["account_plan"]
    assert plan["will_create"] == [ghost]
    assert plan["unmatched_effect"] == "imported_unlinked"

    opp_csv = NL.join([
        "name,account_name,amount,currency,expected_close_date",
        f"Deal,{ghost},1000,USD,2027-01-31",
        "",
    ])
    plan = (await svc.analyze_file(
        entity_type="opportunity", file_bytes=opp_csv.encode(),
        file_name="o.csv",
    ))["account_plan"]
    assert plan["unmatched_effect"] == "imported_unlinked"

    lead_csv = NL.join([
        "subject,account_name",
        f"Enquiry {tag},{ghost}",
        "",
    ])
    plan = (await svc.analyze_file(
        entity_type="lead", file_bytes=lead_csv.encode(),
        file_name="l.csv",
    ))["account_plan"]
    assert plan["unmatched_effect"] == "created"


@pytest.mark.asyncio
async def test_a_lead_against_an_existing_account_attaches_its_contact(
    session, seeded_world, tag, accounts_imported
):
    w = seeded_world
    ridgeline, _ = accounts_imported
    await _import(session, _admin(w), "contact", NL.join([
        "source_record_id,first_name,last_name,email,account_name",
        f"cont-{tag}-3,Priya,Raman,priya@ridgeline.test,{ridgeline}",
        "",
    ]))
    csv_text = NL.join([
        "source_record_id,subject,account_name,parent_contact_name,status,"
        "currency,estimated_value",
        f"lead-{tag}-1,Plant retrofit enquiry {tag},{ridgeline},Priya Raman,"
        "Attempting to Contact,EUR,120000",
        "",
    ])
    job, counts = await _import(
        session, _admin(w), "lead", csv_text,
        source_channel="dynamics_migration",
    )
    assert not await _errors(session, job.id)

    lead = (
        await session.execute(
            select(Lead).where(Lead.source_record_id == f"lead-{tag}-1")
        )
    ).scalars().one()
    contact = (
        await session.execute(
            select(Contact).where(Contact.source_record_id == f"cont-{tag}-3")
        )
    ).scalars().one()
    assert lead.primary_contact_id == contact.id
    assert lead.status.value == "attempting_contact"
    assert lead.currency == "EUR"


@pytest.mark.asyncio
async def test_an_ambiguous_parent_contact_is_left_unset_not_guessed(
    session, seeded_world, tag, accounts_imported
):
    from src.models.audit_log import AuditLog

    w = seeded_world
    ridgeline, _ = accounts_imported
    await _import(session, _admin(w), "contact", NL.join([
        "source_record_id,first_name,last_name,email,account_name",
        f"cont-{tag}-4,Sam,Taylor,sam1@ridgeline.test,{ridgeline}",
        f"cont-{tag}-5,Sam,Taylor,sam2@ridgeline.test,{ridgeline}",
        "",
    ]))
    job, counts = await _import(
        session, _admin(w), "lead", source_channel="dynamics_migration",
        csv_text=NL.join([
        "source_record_id,subject,account_name,parent_contact_name",
        f"lead-{tag}-2,Ambiguous contact {tag},{ridgeline},Sam Taylor,"
        "",
    ]))
    assert not await _errors(session, job.id)

    lead = (
        await session.execute(
            select(Lead).where(Lead.source_record_id == f"lead-{tag}-2")
        )
    ).scalars().one()
    assert lead.primary_contact_id is None
    audits = (
        await session.execute(
            select(AuditLog)
            .where(AuditLog.org_id == w.org_a.id)
            .where(AuditLog.action == "bulk_import.lead_contact_unresolved")
        )
    ).scalars().all()
    assert audits
    assert audits[-1].context["matches"] == 2


@pytest.mark.asyncio
async def test_a_net_new_company_lead_needs_no_account_at_all(
    session, seeded_world, tag
):
    w = seeded_world
    csv_text = NL.join([
        "source_record_id,subject,company_name,contact_first_name,"
        "contact_last_name,contact_email,region,currency",
        f"lead-{tag}-3,Greenfield enquiry {tag},Northwind Foods {tag},Alex,"
        f"Moreau,alex@northwind.test,{w.region_a1.code},",
        "",
    ])
    job, counts = await _import(
        session, _admin(w), "lead", csv_text,
        source_channel="dynamics_migration",
    )
    assert not await _errors(session, job.id)

    lead = (
        await session.execute(
            select(Lead).where(Lead.source_record_id == f"lead-{tag}-3")
        )
    ).scalars().one()
    assert lead.account_id is None
    assert lead.company_name == f"Northwind Foods {tag}"
    assert lead.currency is None


@pytest.mark.asyncio
async def test_a_won_deal_books_what_it_closed_at_not_what_it_hoped_for(
    session, seeded_world, tag, accounts_imported, offering
):
    w = seeded_world
    ridgeline, _ = accounts_imported
    csv_text = NL.join([
        "source_record_id,name,account_name,amount,currency,stage,"
        "expected_close_date,close_outcome,actual_close_date,won_amount,"
        "service_offering,region",
        f"opp-{tag}-1,Plant modernisation {tag},{ridgeline},250000,USD,"
        f"4-Close,2026-06-30,Won,2026-09-15,220000,Cloud,{w.region_a1.code}",
        "",
    ])
    job, counts = await _import(session, _admin(w), "opportunity", csv_text)
    assert counts["committed"] == 1, await _errors(session, job.id)

    opp = (
        await session.execute(
            select(Opportunity).where(
                Opportunity.source_record_id == f"opp-{tag}-1"
            )
        )
    ).scalars().one()
    assert opp.close_outcome == CloseOutcome.WON
    assert opp.won_amount == Decimal("220000.00")
    assert opp.won_amount_source == "d365_import"
    assert opp.tcv_amount == Decimal("250000.00")
    assert opp.close_outcome_at.date().isoformat() == "2026-09-15"
    assert opp.stage == OppStage.CLOSING
    assert opp.has_promise is False


@pytest.mark.asyncio
async def test_a_prefixed_sales_stage_is_read_not_refused(
    session, seeded_world, tag, accounts_imported, offering
):
    w = seeded_world
    ridgeline, _ = accounts_imported
    csv_text = NL.join([
        "source_record_id,name,account_name,amount,currency,stage,"
        "expected_close_date,heat,probability,service_offering,region",
        f"opp-{tag}-2,Retrofit phase two {tag},{ridgeline},400000,USD,"
        f"3-Propose,2026-12-31,Warm,60,Cloud,{w.region_a1.code}",
        "",
    ])
    job, counts = await _import(session, _admin(w), "opportunity", csv_text)
    assert counts["committed"] == 1, await _errors(session, job.id)

    opp = (
        await session.execute(
            select(Opportunity).where(
                Opportunity.source_record_id == f"opp-{tag}-2"
            )
        )
    ).scalars().one()
    assert opp.stage == OppStage.PROPOSING
    assert opp.heat == OppHeat.WARM


@pytest.mark.asyncio
async def test_an_imported_open_deal_carries_its_probability_but_no_promise(
    session, seeded_world, tag, accounts_imported, offering
):
    w = seeded_world
    ridgeline, _ = accounts_imported
    csv_text = NL.join([
        "source_record_id,name,account_name,amount,currency,stage,"
        "expected_close_date,close_outcome,probability,service_offering,region",
        f"opp-{tag}-3,Live pursuit {tag},{ridgeline},900000,USD,2-Develop,"
        f"2027-03-31,Open,75,Cloud,{w.region_a1.code}",
        "",
    ])
    job, counts = await _import(session, _admin(w), "opportunity", csv_text)
    assert counts["committed"] == 1, await _errors(session, job.id)

    opp = (
        await session.execute(
            select(Opportunity).where(
                Opportunity.source_record_id == f"opp-{tag}-3"
            )
        )
    ).scalars().one()
    assert opp.close_outcome is None
    assert opp.probability_pct == 75
    assert opp.has_promise is False


@pytest.mark.asyncio
async def test_an_unreadable_outcome_refuses_the_row(
    session, seeded_world, tag, accounts_imported, offering
):
    w = seeded_world
    ridgeline, _ = accounts_imported
    csv_text = NL.join([
        "source_record_id,name,account_name,amount,currency,"
        "expected_close_date,close_outcome,service_offering,region",
        f"opp-{tag}-4,Mystery status {tag},{ridgeline},100000,USD,2026-12-31,"
        f"Awaiting Legal,Cloud,{w.region_a1.code}",
        "",
    ])
    job, counts = await _import(session, _admin(w), "opportunity", csv_text)
    assert counts["committed"] == 0
    assert "awaiting legal" in str(await _errors(session, job.id)).lower()


@pytest.mark.asyncio
async def test_a_closed_amount_on_an_open_deal_is_a_contradiction(
    session, seeded_world, tag, accounts_imported, offering
):
    w = seeded_world
    ridgeline, _ = accounts_imported
    csv_text = NL.join([
        "source_record_id,name,account_name,amount,currency,"
        "expected_close_date,close_outcome,won_amount,service_offering,region",
        f"opp-{tag}-5,Contradiction {tag},{ridgeline},100000,USD,2026-12-31,"
        f"Open,95000,Cloud,{w.region_a1.code}",
        "",
    ])
    job, counts = await _import(session, _admin(w), "opportunity", csv_text)
    assert counts["committed"] == 0
    assert "closed amount" in str(await _errors(session, job.id)).lower()


@pytest.mark.asyncio
async def test_importing_historical_wins_fires_no_live_side_effects(
    session, seeded_world, tag, accounts_imported, offering
):
    from src.models.audit_log import AuditLog
    from src.models.revenue_actual import RevenueActual

    w = seeded_world
    ridgeline, _ = accounts_imported
    csv_text = NL.join([
        "source_record_id,name,account_name,amount,currency,"
        "expected_close_date,close_outcome,actual_close_date,won_amount,"
        "service_offering,region",
        f"opp-{tag}-6,Historical win {tag},{ridgeline},80000,USD,2025-06-30,"
        f"Won,2025-07-15,80000,Cloud,{w.region_a1.code}",
        "",
    ])
    job, counts = await _import(session, _admin(w), "opportunity", csv_text)
    assert counts["committed"] == 1, await _errors(session, job.id)

    opp = (
        await session.execute(
            select(Opportunity).where(
                Opportunity.source_record_id == f"opp-{tag}-6"
            )
        )
    ).scalars().one()

    actuals = (
        await session.execute(
            select(func.count(RevenueActual.id))
            .where(RevenueActual.opportunity_id == opp.id)
        )
    ).scalar_one()
    assert actuals == 0

    assert opp.handoff_pushed_at is None

    row = (
        await session.execute(
            select(AuditLog)
            .where(AuditLog.entity_id == opp.id)
            .where(AuditLog.action == "opportunity.created_via_import")
        )
    ).scalars().all()[-1]
    assert row.context["authority"] == "import"
    assert Decimal(row.context["won_amount"]) == Decimal("80000")
    assert row.context["won_amount_source"] == "d365_import"
    assert row.context["close_outcome_at_from"] == "actual_close_date"


@pytest.mark.asyncio
async def test_re_running_every_file_creates_nothing(
    session, seeded_world, tag, accounts_imported, offering
):
    w = seeded_world
    ridgeline, harbour = accounts_imported
    actor = _admin(w)

    contacts = NL.join([
        "source_record_id,first_name,last_name,email,account_name",
        f"cont-{tag}-7,Iris,Nakamura,iris@ridgeline.test,{ridgeline}",
        "",
    ])
    opps = NL.join([
        "source_record_id,name,account_name,amount,currency,"
        "expected_close_date,service_offering,region",
        f"opp-{tag}-7,Second run {tag},{harbour},50000,USD,2027-01-31,Cloud,"
        f"{w.region_a1.code}",
        "",
    ])
    await _import(session, actor, "contact", contacts)
    await _import(session, actor, "opportunity", opps)

    accounts = NL.join([
        "source_record_id,name,region",
        f"acct-{tag}-1,Ridgeline Manufacturing {tag},{w.region_a1.code}",
        f"acct-{tag}-2,Harbour Logistics {tag},{w.region_a1.code}",
        "",
    ])

    async def _count(model, prefix):
        return (
            await session.execute(
                select(func.count(model.id))
                .where(model.org_id == w.org_a.id)
                .where(model.source_record_id.like(f"{prefix}-{tag}-%"))
            )
        ).scalar_one()

    before = {
        "account": await _count(Account, "acct"),
        "contact": await _count(Contact, "cont"),
        "opportunity": await _count(Opportunity, "opp"),
    }

    for entity, text in (
        ("account", accounts), ("contact", contacts), ("opportunity", opps),
    ):
        job, counts = await _import(session, actor, entity, text)
        assert counts["committed"] == 0, (
            f"{entity} re-import created {counts['committed']} row(s)"
        )

    assert await _count(Account, "acct") == before["account"]
    assert await _count(Contact, "cont") == before["contact"]
    assert await _count(Opportunity, "opp") == before["opportunity"]


@pytest.mark.asyncio
async def test_a_contact_with_no_company_imports_unparented(
    session, seeded_world, tag, accounts_imported
):
    w = seeded_world
    csv_text = NL.join([
        "source_record_id,first_name,last_name,email,phone,account_name",
        f"cont-{tag}-thin,Peter,Nowak,peter.nowak@example.test,"
        "+48 22 555 0215,",
        "",
    ])
    job, counts = await _import(session, _admin(w), "contact", csv_text)
    assert counts["committed"] == 1, await _errors(session, job.id)

    contact = (
        await session.execute(
            select(Contact).where(
                Contact.source_record_id == f"cont-{tag}-thin"
            )
        )
    ).scalars().one()
    assert contact.account_id is None
    assert contact.email == "peter.nowak@example.test"
    assert contact.phone == "+48 22 555 0215"


@pytest.mark.asyncio
async def test_two_unparented_contacts_do_not_collapse_into_one(
    session, seeded_world, tag, accounts_imported
):
    w = seeded_world
    csv_text = NL.join([
        "source_record_id,first_name,last_name,email,account_name",
        f"cont-{tag}-n1,Meera,Iyer,meera.iyer@example.test,",
        f"cont-{tag}-n2,Jonah,Bell,,",
        "",
    ])
    job, counts = await _import(session, _admin(w), "contact", csv_text)
    assert counts["committed"] == 2, await _errors(session, job.id)

    job2, counts2 = await _import(session, _admin(w), "contact", csv_text)
    assert counts2["committed"] == 0
    total = (
        await session.execute(
            select(func.count(Contact.id))
            .where(Contact.org_id == w.org_a.id)
            .where(Contact.source_record_id.like(f"cont-{tag}-n%"))
        )
    ).scalar_one()
    assert total == 2


@pytest.mark.asyncio
async def test_the_same_company_stated_twice_is_one_fact_not_a_contradiction(
    session, seeded_world, tag, accounts_imported
):
    w = seeded_world
    ridgeline, _ = accounts_imported
    csv_text = NL.join([
        "source_record_id,subject,account_name,company_name",
        f"lead-{tag}-both,Both columns set {tag},{ridgeline},{ridgeline}",
        "",
    ])
    job, counts = await _import(
        session, _admin(w), "lead", csv_text,
        source_channel="dynamics_migration",
    )
    assert not await _errors(session, job.id)

    lead = (
        await session.execute(
            select(Lead).where(Lead.source_record_id == f"lead-{tag}-both")
        )
    ).scalars().one()
    acct = (
        await session.execute(
            select(Account).where(Account.name == ridgeline)
        )
    ).scalars().one()
    assert lead.account_id == acct.id
    assert lead.company_name is None


@pytest.mark.asyncio
async def test_two_different_companies_on_one_lead_are_still_refused(
    session, seeded_world, tag, accounts_imported
):
    w = seeded_world
    ridgeline, _ = accounts_imported
    csv_text = NL.join([
        "source_record_id,subject,account_name,company_name",
        f"lead-{tag}-conflict,Conflicting companies {tag},{ridgeline},"
        f"Northwind Foods {tag}",
        "",
    ])
    job, counts = await _import(
        session, _admin(w), "lead", csv_text,
        source_channel="dynamics_migration",
    )
    errors = str(await _errors(session, job.id))
    assert "two different" in errors.lower()
    assert ridgeline in errors
    made = (
        await session.execute(
            select(func.count(Lead.id)).where(
                Lead.source_record_id == f"lead-{tag}-conflict"
            )
        )
    ).scalar_one()
    assert made == 0


@pytest.mark.asyncio
async def test_the_preview_count_equals_what_the_import_creates(
    session, seeded_world, tag, accounts_imported
):
    w = seeded_world
    ridgeline, harbour = accounts_imported
    csv_text = NL.join([
        "source_record_id,subject,account_name,company_name",
        f"lead-{tag}-p1,Preview one {tag},{ridgeline},{ridgeline}",
        f"lead-{tag}-p2,Preview two {tag},{harbour},{harbour}",
        f"lead-{tag}-p3,Preview three {tag},,Greenfield Co {tag}",
        "",
    ])
    svc = BulkImportService(session, _admin(w))
    raw = csv_text.encode("utf-8")
    analysis = await svc.analyze_file(
        entity_type="lead", file_bytes=raw, file_name="leads.csv",
        source_system=SYSTEM, source_channel="dynamics_migration",
    )
    promised = analysis["importable_rows"]

    job, _ = await _import(
        session, _admin(w), "lead", csv_text,
        source_channel="dynamics_migration",
    )
    landed = (
        await session.execute(
            select(func.count(Lead.id))
            .where(Lead.org_id == w.org_a.id)
            .where(Lead.source_record_id.like(f"lead-{tag}-p%"))
        )
    ).scalar_one()
    assert promised == 3
    assert landed == promised, (
        f"preview promised {promised} and the import created {landed}"
    )


@pytest.mark.asyncio
async def test_an_unprovenanced_file_keeps_the_everyday_row_cap(
    session, seeded_world
):
    w = seeded_world
    rows = [f"Bulk Co {i},{w.region_a1.code}" for i in range(1001)]
    csv_text = NL.join(["name,region", *rows, ""])
    svc = BulkImportService(session, _admin(w))
    with pytest.raises(Validation) as exc:
        await svc.upload_csv(
            entity_type="account",
            file_bytes=csv_text.encode("utf-8"),
            file_name="big.csv",
        )
    assert "1000" in str(exc.value) or "1,000" in str(exc.value)
    assert "source system" in str(exc.value)


@pytest.mark.asyncio
async def test_a_provenanced_file_may_carry_a_migration_sized_batch(
    session, seeded_world
):
    w = seeded_world
    rows = [
        f"acct-cap-{i},Cap Co {i},{w.region_a1.code}" for i in range(1200)
    ]
    csv_text = NL.join(["source_record_id,name,region", *rows, ""])
    svc = BulkImportService(session, _admin(w))
    job = await svc.upload_csv(
        entity_type="account",
        file_bytes=csv_text.encode("utf-8"),
        file_name="big.csv",
        source_system=SYSTEM,
    )
    assert job.total_rows == 1200

@pytest.mark.asyncio
async def test_the_route_schema_accepts_what_the_service_actually_returns(
    session, seeded_world, tag, accounts_imported
):
    from src.routers.bulk_import import AnalyzeResponse

    w = seeded_world
    ridgeline, _ = accounts_imported
    for entity, csv_text in (
        ("account", NL.join([
            "name,region", f"Schema Co {tag},{w.region_a1.code}", "",
        ])),
        ("contact", NL.join([
            "first_name,last_name,email,account_name",
            f"Ada,Byron,ada.byron@x.test,{ridgeline}", "",
        ])),
        ("lead", NL.join([
            "subject,account_name", f"Schema enquiry {tag},{ridgeline}", "",
        ])),
        ("opportunity", NL.join([
            "name,account_name,amount,currency,expected_close_date",
            f"Schema deal {tag},{ridgeline},1000,USD,2027-01-31", "",
        ])),
    ):
        payload = await BulkImportService(session, _admin(w)).analyze_file(
            entity_type=entity,
            file_bytes=csv_text.encode("utf-8"),
            file_name=f"{entity}.csv",
            source_system=SYSTEM,
        )
        payload["fields"] = []
        response = AnalyzeResponse(**payload)
        assert response.account_plan.unmatched_effect in (
            "created", "imported_unlinked", "refused",
        ), (entity, response.account_plan.unmatched_effect)


@pytest.mark.asyncio
async def test_a_rows_own_lead_source_wins_over_the_file_wide_choice(
    session, seeded_world, tag, accounts_imported
):
    w = seeded_world
    ridgeline, _ = accounts_imported
    csv_text = NL.join([
        "source_record_id,subject,account_name,source_channel",
        f"lead-{tag}-src1,Row source {tag},{ridgeline},Trade Show",
        f"lead-{tag}-src2,File source {tag},{ridgeline},",
        "",
    ])
    job, _ = await _import(
        session, _admin(w), "lead", csv_text,
        source_channel="inbound_marketing",
    )
    assert not await _errors(session, job.id)

    stated = (
        await session.execute(
            select(Lead).where(Lead.source_record_id == f"lead-{tag}-src1")
        )
    ).scalars().one()
    blank = (
        await session.execute(
            select(Lead).where(Lead.source_record_id == f"lead-{tag}-src2")
        )
    ).scalars().one()
    assert stated.source_channel == "trade_show"
    assert blank.source_channel == "inbound_marketing"


@pytest.mark.asyncio
async def test_a_per_row_source_is_registered_so_it_stays_reportable(
    session, seeded_world, tag, accounts_imported
):
    from src.models.lead_source import LeadSource

    w = seeded_world
    ridgeline, _ = accounts_imported
    csv_text = NL.join([
        "source_record_id,subject,account_name,source_channel",
        f"lead-{tag}-new,Novel channel {tag},{ridgeline},Word of Mouth",
        "",
    ])
    job, _ = await _import(session, _admin(w), "lead", csv_text)
    assert not await _errors(session, job.id)

    registered = (
        await session.execute(
            select(LeadSource)
            .where(LeadSource.org_id == w.org_a.id)
            .where(LeadSource.code == "word_of_mouth")
        )
    ).scalars().one()
    assert registered.is_active


@pytest.mark.asyncio
async def test_the_source_never_changes_how_many_rows_can_import(
    session, seeded_world, tag, accounts_imported
):
    w = seeded_world
    ridgeline, _ = accounts_imported
    csv_text = NL.join([
        "source_record_id,subject,account_name,source_channel",
        f"lead-{tag}-has,Has a source {tag},{ridgeline},Trade Show",
        f"lead-{tag}-blank,Blank source {tag},{ridgeline},",
        "",
    ])
    svc = BulkImportService(session, _admin(w))
    raw = csv_text.encode("utf-8")

    without = await svc.analyze_file(
        entity_type="lead", file_bytes=raw, file_name="leads.csv",
        source_system=SYSTEM,
    )
    with_fallback = await svc.analyze_file(
        entity_type="lead", file_bytes=raw, file_name="leads.csv",
        source_system=SYSTEM, source_channel="inbound_marketing",
    )
    assert without["importable_rows"] == 2, without["row_issues"]
    assert with_fallback["importable_rows"] == 2
    assert not [i for i in without["row_issues"] if "source" in i["code"]]


@pytest.mark.asyncio
async def test_the_preview_number_equals_what_the_import_creates(
    session, seeded_world, tag, accounts_imported
):
    w = seeded_world
    ridgeline, _ = accounts_imported
    csv_text = NL.join([
        "source_record_id,subject,account_name,source_channel",
        f"lead-{tag}-p1,Promise one {tag},{ridgeline},Web",
        f"lead-{tag}-p2,Promise two {tag},{ridgeline},",
        "",
    ])
    svc = BulkImportService(session, _admin(w))
    promised = (await svc.analyze_file(
        entity_type="lead", file_bytes=csv_text.encode("utf-8"),
        file_name="leads.csv", source_system=SYSTEM,
    ))["importable_rows"]

    await _import(session, _admin(w), "lead", csv_text)
    landed = (
        await session.execute(
            select(func.count(Lead.id))
            .where(Lead.org_id == w.org_a.id)
            .where(Lead.source_record_id.like(f"lead-{tag}-p%"))
        )
    ).scalar_one()
    assert promised == 2
    assert landed == promised, (
        f"preview promised {promised} and the import created {landed}"
    )


@pytest.mark.asyncio
async def test_a_lead_with_no_source_anywhere_imports_with_the_field_empty(
    session, seeded_world, tag, accounts_imported
):
    w = seeded_world
    ridgeline, _ = accounts_imported
    csv_text = NL.join([
        "source_record_id,subject,account_name,source_channel",
        f"lead-{tag}-nosrc,No source at all {tag},{ridgeline},",
        "",
    ])
    job, _ = await _import(session, _admin(w), "lead", csv_text)
    assert not await _errors(session, job.id)

    lead = (
        await session.execute(
            select(Lead).where(Lead.source_record_id == f"lead-{tag}-nosrc")
        )
    ).scalars().one()
    assert lead.source_channel is None


@pytest.mark.asyncio
async def test_a_source_less_lead_is_absent_from_the_source_filter(
    session, seeded_world, tag, accounts_imported
):
    w = seeded_world
    ridgeline, _ = accounts_imported
    csv_text = NL.join([
        "source_record_id,subject,account_name,source_channel",
        f"lead-{tag}-f1,Filtered has {tag},{ridgeline},Web",
        f"lead-{tag}-f2,Filtered none {tag},{ridgeline},",
        "",
    ])
    await _import(session, _admin(w), "lead", csv_text)

    svc = LeadService(session, _admin(w))
    items, _ = await svc.list(source_channel="web", limit=50)
    ids = {i.source_record_id for i in items if getattr(i, "source_record_id", None)}
    assert f"lead-{tag}-f1" in ids
    assert f"lead-{tag}-f2" not in ids

    everything, _ = await svc.list(limit=200)
    all_ids = {
        i.source_record_id for i in everything
        if getattr(i, "source_record_id", None)
    }
    assert f"lead-{tag}-f2" in all_ids
