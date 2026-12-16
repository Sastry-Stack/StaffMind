"""The four D365 files, imported in order, cross-linked, end to end.

`test_d365_export_headers.py` proves the COLUMNS resolve. This proves the ROWS
land: an account import followed by contacts, leads and opportunities that
find their accounts, carry their money in the right currency, and put historical
wins on the book without firing live side-effects.

Written as real xlsx-shaped CSV (same canonical path — the parser converts both
into the same `cleaned_rows`), with the org's actual data SHAPE reproduced
rather than its data:

  * a contact with no Company Name (58% of the real file) and one with no
    email (10%);
  * a lead with no Parent Account (32%) and one with a Parent Contact;
  * an opportunity with an Actual Revenue that DISAGREES with its Expected TCV,
    which is the case the whole closed-amount column exists for;
  * a D365 sales-stage label carrying its ordering prefix ("3-Propose"), which
    was refused outright before.

Deliberately NOT asserted here: that the import fabricates anything it cannot
read. Every honest gap is its own test, because a gap that silently becomes a
default is the failure mode this file is guarding.
"""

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
    """Upload, accept, commit — the whole operator journey in one call.

    `source_channel` is an UPLOAD-level choice, not a column: "source" sits in
    NOT_IMPORTABLE precisely because a lead's channel is chosen once for the
    whole file, and the parameter registers an unknown value as a lead source
    on first use. A per-row `source_channel` column is refused with
    "Add it in Settings → Lead Sources first", which is the honest answer to a
    channel nobody declared.
    """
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
    """Step 1 of the real order. Everything else matches against these."""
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


# ── accounts ─────────────────────────────────────────────────────────────────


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
    # An empty cell is an empty cell, not a zero or a placeholder.
    harbour = (
        await session.execute(
            select(Account).where(Account.name == accounts_imported[1])
        )
    ).scalars().one()
    assert harbour.phone is None


# ── contacts: the two real shapes ────────────────────────────────────────────


@pytest.mark.asyncio
async def test_a_contact_finds_its_account_by_company_name(
    session, seeded_world, tag, accounts_imported
):
    """The cross-file link the org asked about. D365 gives the company as a
    display NAME, so the contact import has to resolve it against accounts
    imported minutes earlier."""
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
    """10% of the real file. Email was the old dedup key, so before 0072 this
    person was the one a re-run duplicated."""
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
    # NULL, never "" — an empty string would make every address-less contact
    # compare equal and collapse them into one.
    assert contact.email is None


@pytest.mark.asyncio
async def test_an_unmatched_company_imports_the_person_unlinked(
    session, seeded_world, tag, accounts_imported
):
    """Org decision 2026-09-08: keep the PERSON, drop the label.

    This used to refuse the row. That trade was backwards — a contact you have
    on file is worth more than the company name attached to them, the name is
    recoverable from the audit trail, and the person is recoverable from
    nowhere. It is also consistent with the 58% of a real export that carries
    no company at all, which imports unparented.

    What is NOT done: creating the company. A contacts file must not invent
    companies — one typo would spawn a second account and quietly reparent
    half the file to it.
    """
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

    # No company was invented to make the row fit.
    made = (
        await session.execute(
            select(func.count(Account.id)).where(
                Account.name == f"Definitely Not Ours {tag}"
            )
        )
    ).scalar_one()
    assert made == 0

    # And the dropped name is RECORDED. A misspelling of a company we DO hold
    # looks identical here to a company we genuinely do not, and only one of
    # those is worth the operator's time — so the string is kept where it can
    # be acted on rather than discarded.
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
    """This test asserted the OPPOSITE until 0076, and the reason it gave was
    the constraint rather than the intent: "`opportunities.account_id` is a NOT
    NULL FK — a deal with no customer cannot be stored". The org changed the
    constraint (2026-09-09), because a deal that already exists in Dynamics
    whose account has not been migrated yet is real, has a value, and was being
    dropped on the floor.

    So the asymmetry with contacts is now smaller than it was: a contact with
    no company imports unparented, a deal with no customer imports UNLINKED,
    and both keep the name the file gave so a human can finish the job. The
    remaining difference is that a lead CREATES the missing account and a deal
    does not — one typo should not spawn a company.
    """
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
    assert row.tcv_amount == 50000  # the value the refusal used to discard


@pytest.mark.asyncio
async def test_the_preview_says_which_of_the_three_things_will_happen(
    session, seeded_world, tag, accounts_imported
):
    """"Not found" alone leaves the operator unable to tell whether the rows
    arrive. Three entities, three real answers, so the preview carries which
    one applies rather than a boolean that could only say two."""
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
    # WAS "refused" until 0076. Still not "created" — a deal never spawns a
    # company — so the three answers are now created / imported_unlinked /
    # imported_unlinked, and the screen still has to say WHICH.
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


# ── leads: both legitimate branches ──────────────────────────────────────────


@pytest.mark.asyncio
async def test_a_lead_against_an_existing_account_attaches_its_contact(
    session, seeded_world, tag, accounts_imported
):
    """"Parent Contact for lead" is a display name resolved on that account."""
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
    # Leads AUTO-COMMIT at upload (AUTO_COMMIT_ENTITIES), so `commit_job`
    # finds nothing left and reports 0. What matters is the record, and that
    # nothing was refused on the way.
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
    # The status label D365 actually ships, which used to refuse the row.
    assert lead.status.value == "attempting_contact"
    # A lead's currency is nullable and MEANS "inherit the region default at
    # convert time", so a stated one must be kept as stated.
    assert lead.currency == "EUR"


@pytest.mark.asyncio
async def test_an_ambiguous_parent_contact_is_left_unset_not_guessed(
    session, seeded_world, tag, accounts_imported
):
    """Two people at one company can legitimately share a name. Attaching the
    lead to one of them would silently pick the wrong human, so the lead
    imports with no contact and the skip is audited."""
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
    # Leads AUTO-COMMIT at upload (AUTO_COMMIT_ENTITIES), so `commit_job`
    # finds nothing left and reports 0. What matters is the record, and that
    # nothing was refused on the way.
    assert not await _errors(session, job.id)

    lead = (
        await session.execute(
            select(Lead).where(Lead.source_record_id == f"lead-{tag}-2")
        )
    ).scalars().one()
    assert lead.primary_contact_id is None
    # Audited, not silent: "the name was there and we did not use it" is
    # exactly the omission that gets found months later.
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
    """32% of the real leads have no Parent Account. Rule 11: the two lead
    shapes are an exclusive choice, and this branch must be complete on its
    own — a blank currency here means "inherit at convert", not "USD"."""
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
    # Leads AUTO-COMMIT at upload (AUTO_COMMIT_ENTITIES), so `commit_job`
    # finds nothing left and reports 0. What matters is the record, and that
    # nothing was refused on the way.
    assert not await _errors(session, job.id)

    lead = (
        await session.execute(
            select(Lead).where(Lead.source_record_id == f"lead-{tag}-3")
        )
    ).scalars().one()
    assert lead.account_id is None
    assert lead.company_name == f"Northwind Foods {tag}"
    # Left NULL, not defaulted. The model documents NULL as "inherit the
    # region default at convert time", so substituting USD here would be
    # inventing a currency decision nobody made.
    assert lead.currency is None


# ── opportunities: the historical book ───────────────────────────────────────


@pytest.mark.asyncio
async def test_a_won_deal_books_what_it_closed_at_not_what_it_hoped_for(
    session, seeded_world, tag, accounts_imported, offering
):
    """The case the closed-amount column exists for. 141 of the 486 real rows
    carry an Actual Revenue, and here it DISAGREES with Expected TCV."""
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
    # The pursuit estimate SURVIVED — that is the whole point of two columns.
    assert opp.tcv_amount == Decimal("250000.00")
    # Dated from the ACTUAL close (Sep), not the expected one (Jun): a deal
    # expected in Q2 and won in Q3 must not file its revenue in Q2.
    assert opp.close_outcome_at.date().isoformat() == "2026-09-15"
    # Coherent closed state, even though the stage came in prefixed.
    assert opp.stage == OppStage.CLOSING
    assert opp.has_promise is False


@pytest.mark.asyncio
async def test_a_prefixed_sales_stage_is_read_not_refused(
    session, seeded_world, tag, accounts_imported, offering
):
    """D365 sales processes export with their ordering prefix. All four of
    "1-Qualify", "2. Develop", "3) Propose", "4 Close" were REFUSED, which
    lost the whole deal over a number that carries nothing we keep."""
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
    # D365's "Rating" — the committer always read `heat`, the catalogue just
    # never offered the column.
    assert opp.heat == OppHeat.WARM


@pytest.mark.asyncio
async def test_an_imported_open_deal_carries_its_probability_but_no_promise(
    session, seeded_world, tag, accounts_imported, offering
):
    """An import does not manufacture a rep's forecast commitment.

    `create` defaults `has_promise=True`, so 75 imported open deals used to
    enter weighted pipeline, gap and coverage the instant the import finished
    with nobody having called any of them.
    """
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
    assert opp.probability_pct == 75   # a real fact, kept
    assert opp.has_promise is False    # a commitment, not manufactured


@pytest.mark.asyncio
async def test_an_unreadable_outcome_refuses_the_row(
    session, seeded_world, tag, accounts_imported, offering
):
    """It used to fall through as "open", so a CLOSED deal imported as live
    pipeline and nothing said so — which inflates weighted pipeline, gap and
    coverage."""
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
    """Refusing beats choosing which of the two facts to believe."""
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
    """Importing 144 historical wins must not raise 144 delivery handoffs,
    activate 144 accounts or write a single row of realized revenue.

    Historical state is set DIRECTLY under import authority for exactly this
    reason, and the audit row says so rather than leaving it to be inferred.
    """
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

    # No realized revenue invented. Ledger 4 comes from the Delivery/PMO feed;
    # fabricating it from a spreadsheet would put unverified numbers in the one
    # ledger that is meant to be the truth.
    actuals = (
        await session.execute(
            select(func.count(RevenueActual.id))
            .where(RevenueActual.opportunity_id == opp.id)
        )
    ).scalar_one()
    assert actuals == 0

    # No CS handoff, no delivery push.
    assert opp.handoff_pushed_at is None

    # The authority is ON THE RECORD, with what it booked and which date it
    # used — so a fiscal-period question is answerable later without the file.
    row = (
        await session.execute(
            select(AuditLog)
            .where(AuditLog.entity_id == opp.id)
            .where(AuditLog.action == "opportunity.created_via_import")
        )
    ).scalars().all()[-1]
    assert row.context["authority"] == "import"
    # Compared as a Decimal: the audit records the value BEFORE flush, so it
    # is "80000" where the column round-trips as "80000.00". A string compare
    # would fail on a difference that does not exist.
    assert Decimal(row.context["won_amount"]) == Decimal("80000")
    assert row.context["won_amount_source"] == "d365_import"
    assert row.context["close_outcome_at_from"] == "actual_close_date"


# ── the whole set, twice ─────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_re_running_every_file_creates_nothing(
    session, seeded_world, tag, accounts_imported, offering
):
    """The operator's real safety net: they will run this more than once.

    Accounts and contacts could not do this before 0072 — a second upload of
    the real export created a second copy of all 1,019 accounts and all 3,044
    contacts, and nothing refused it.
    """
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


# ── the thin rows a real export is full of ───────────────────────────────────
#
# Found by running the generated sample files through the real importer: over
# half of a Dynamics contact export was being REFUSED, and the lead preview
# disagreed with the lead commit. Both are here because both were invisible
# until the files were actually imported.


@pytest.mark.asyncio
async def test_a_contact_with_no_company_imports_unparented(
    session, seeded_world, tag, accounts_imported
):
    """58% of the real file — 1,771 of 3,044 — has no Company Name.

    `contacts.account_id` has been nullable since 0065 and `list()` already
    handles an unparented contact, but `ContactService.create` still ANNOTATED
    account_id as required, so the importer refused every one of them. People
    the org has on file, with phone numbers, dropped because a type hint
    disagreed with the schema.
    """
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
    """`account_id IS NULL`, not `account_id = NULL`.

    In SQL a NULL never equals anything, so a dedup probe written as
    `account_id == None` matches no row — and every unparented contact would
    re-import as new on the second run, silently duplicating the 58%.
    """
    w = seeded_world
    csv_text = NL.join([
        "source_record_id,first_name,last_name,email,account_name",
        f"cont-{tag}-n1,Meera,Iyer,meera.iyer@example.test,",
        f"cont-{tag}-n2,Jonah,Bell,,",
        "",
    ])
    job, counts = await _import(session, _admin(w), "contact", csv_text)
    assert counts["committed"] == 2, await _errors(session, job.id)

    # Re-run: both are already held, and neither is created again.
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
    """543 of the org's 803 real leads look like this.

    Dynamics populates BOTH "Parent Account for lead" (the lookup) and
    "Company Name" (a free-text copy of it) for an existing-account lead. Rule
    11 makes the two lead shapes an exclusive choice, and the importer refused
    every row that set both — which is pedantry when the two name the SAME
    company. The resolved lookup wins; the redundant text is ignored.
    """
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
    # The existing-account branch, not a net-new company beside it.
    assert lead.account_id == acct.id
    assert lead.company_name is None


@pytest.mark.asyncio
async def test_two_different_companies_on_one_lead_are_still_refused(
    session, seeded_world, tag, accounts_imported
):
    """The ambiguity rule 11 exists for. There is no way to know which one the
    row means, so guessing is worse than refusing — and the refusal NAMES both
    so the operator can see the disagreement."""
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
    """The rule lived in TWO places and they disagreed.

    `_row_readiness` re-checked the both-columns rule inline while
    `_lead_branch` had learned to accept the same company twice — so the
    preview said "6 importable" and the import created 14. A preview that
    UNDER-promises is the same defect as one that over-promises; only the
    direction of the surprise differs. The readiness check now calls the one
    rule, so the two cannot drift again.
    """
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
    # The SAME fallback the import gets. Asking analyze a different question
    # from the one the commit answers is how a parity test passes while the
    # numbers disagree in production.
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


# ── the row cap is earned by provenance ──────────────────────────────────────


@pytest.mark.asyncio
async def test_an_unprovenanced_file_keeps_the_everyday_row_cap(
    session, seeded_world
):
    """1,000 rows is what stops a rep pasting a junk list into the review
    queue, and a file with no source key has no undo — so it keeps the smaller
    limit. The refusal says how to earn the larger one rather than only saying
    no."""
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
    """The real exports are 1,019 accounts and 3,044 contacts, so the old cap
    refused the migration outright — and "split the file" means hand-splitting
    3,044 rows and hoping the halves stay consistent.

    Provenance is the right thing to earn it on: every row carries a source
    key, so the batch is idempotent and a mistake is recoverable.
    """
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
    # Accepted, not refused — which is the whole point.
    assert job.total_rows == 1200

@pytest.mark.asyncio
async def test_the_route_schema_accepts_what_the_service_actually_returns(
    session, seeded_world, tag, accounts_imported
):
    """The response MODEL and the service payload must agree.

    Found the hard way: `account_plan.creates_supported` was replaced with
    `unmatched_effect` in the service, and `AnalyzeResponse` still declared the
    old field as required. Every test called `analyze_file` DIRECTLY, so the
    whole suite stayed green while the actual endpoint would have failed
    validation on its own output — visible only in the browser.

    This constructs the real response model from the real payload, which is the
    cheapest possible guard against that class of drift and needs no HTTP.
    """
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
        payload["fields"] = []  # added by the router, not the service
        # Raises if the service grew, renamed or dropped a field the model
        # declares — which is the entire point.
        response = AnalyzeResponse(**payload)
        assert response.account_plan.unmatched_effect in (
            "created", "imported_unlinked", "refused",
        ), (entity, response.account_plan.unmatched_effect)


# ── per-row Lead Source ──────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_a_rows_own_lead_source_wins_over_the_file_wide_choice(
    session, seeded_world, tag, accounts_imported
):
    """Org decision 2026-09-08: the ROW wins, the upload choice fills blanks.

    The importer used to stamp the file-wide Source over EVERY row, which threw
    away the channel the source system had recorded. A Dynamics lead export
    carries Lead Source per row — mostly empty, real where it is set — so
    forcing all 803 leads onto one channel discards the only information that
    column had.

    A default and an override is not two competing truths. This asserts both
    halves at once, because either alone would pass while the other was broken.
    """
    w = seeded_world
    ridgeline, _ = accounts_imported
    csv_text = NL.join([
        "source_record_id,subject,account_name,source_channel",
        # states its own channel...
        f"lead-{tag}-src1,Row source {tag},{ridgeline},Trade Show",
        # ...and this one does not, so it takes the file's.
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
    # Slugified on the way in, so it lands under a REGISTERED channel rather
    # than an unvalidated string — `LeadService.create` refuses an unknown code.
    assert stated.source_channel == "trade_show"
    assert blank.source_channel == "inbound_marketing"


@pytest.mark.asyncio
async def test_a_per_row_source_is_registered_so_it_stays_reportable(
    session, seeded_world, tag, accounts_imported
):
    """A channel the org does not hold yet is REGISTERED on first use — the
    same find-or-create the upload-level picker and the email-inbound door
    already use. The alternative is that every row of the import fails at
    commit, since `LeadService.create` validates the code against
    `lead_sources`.

    The side benefit is the one that matters afterwards: the value stays usable
    in the Leads source filter and the funnel instead of becoming a dead
    string.
    """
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
    """A missing Source is not a reason to refuse a row (0073).

    This test previously asserted the opposite, and the history is the point:
    a leads file with a mapped Source column and no fallback once previewed as
    "140 importable" and created 42, so a `no_source` refusal was added to make
    the preview honest. The org then ruled that the refusal itself was wrong —
    keep the lead, leave the field empty — which makes the count the same
    either way. Both readings were internally consistent; only one matches
    what the org wants.

    So the fallback now changes the VALUE a lead lands with, never whether it
    lands at all.
    """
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
    # And no row carries a source-shaped refusal any more.
    assert not [i for i in without["row_issues"] if "source" in i["code"]]


@pytest.mark.asyncio
async def test_the_preview_number_equals_what_the_import_creates(
    session, seeded_world, tag, accounts_imported
):
    """The parity claim, on the shape that broke it.

    Whatever the preview promises for a leads file with a mostly-blank Source
    column must be what lands — and it must not depend on whether a fallback
    was chosen, because that decision changes values rather than row counts.
    """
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
    """Org decision 2026-09-08, and the reversal of what this file asserted an
    hour earlier.

    It used to be a REFUSAL — 98 of 140 rows in the sample shape, rejected over
    a label D365 never recorded. The org's ruling is the same one it has made
    about every other unknown field in this migration: keep the record, leave
    the field empty. `leads.source_channel` is nullable since 0073.
    """
    w = seeded_world
    ridgeline, _ = accounts_imported
    csv_text = NL.join([
        "source_record_id,subject,account_name,source_channel",
        f"lead-{tag}-nosrc,No source at all {tag},{ridgeline},",
        "",
    ])
    # No fallback either — the case that used to reject the row.
    job, _ = await _import(session, _admin(w), "lead", csv_text)
    assert not await _errors(session, job.id)

    lead = (
        await session.execute(
            select(Lead).where(Lead.source_record_id == f"lead-{tag}-nosrc")
        )
    ).scalars().one()
    # NULL, not "" — an empty string is a value pretending to be data, and it
    # would sit in the source filter as a blank option.
    assert lead.source_channel is None


@pytest.mark.asyncio
async def test_a_source_less_lead_is_absent_from_the_source_filter(
    session, seeded_world, tag, accounts_imported
):
    """The cost of NULL, asserted rather than assumed.

    In SQL a NULL never equals anything, so a source-less lead cannot match
    `source_channel.in_([...])`. That is correct — it has no channel — but it
    means these leads are invisible to every source-based filter and count,
    and that is worth a test so nobody discovers it as a missing row.
    """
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

    # ...but it IS in the unfiltered list, so it is not lost — only unattributed.
    everything, _ = await svc.list(limit=200)
    all_ids = {
        i.source_record_id for i in everything
        if getattr(i, "source_record_id", None)
    }
    assert f"lead-{tag}-f2" in all_ids
