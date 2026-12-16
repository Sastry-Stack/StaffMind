"""Bulk import — opportunities, plus the two lead-importer gaps it exposed.

Before this, "import data from another source" was half-built in two places:

  * `BulkImportService` did account / contact / lead through a staged
    upload → dedup → review → commit flow with a real UI, but had NO
    opportunity support — so pipeline could only arrive through the
    Dynamics-specific one-shot migration, which has no review step.
  * The lead path REQUIRED `account_name`, so the net-new-company lead —
    the branch CLAUDE.md rule 11 names as the canonical exclusive choice, and
    the overwhelmingly common shape when importing from outside — could not be
    expressed at all.
  * Region came from the ACTOR unconditionally, so a leadership admin
    importing a multi-region file silently put every row in their own region,
    which then governs who can ever see it (Iron Rule 4).
  * Nothing was idempotent: re-uploading the same export duplicated leads and
    (had opportunities existed) would have duplicated PIPELINE, double-counting
    weighted pipeline / gap / coverage. An import bug becomes a revenue bug.

The laws pinned here:
  - opportunity import goes through OpportunityService.create (FK guards,
    short_id, validation) and then sets historical stage/outcome DIRECTLY under
    IMPORT AUTHORITY — never through close_won, so a historical win fires no
    account activation, no CS handoff, no delivery push;
  - an imported win writes NO revenue_actuals (Ledger 4 belongs to the PMO feed);
  - a closed imported deal never also reads as live pipeline;
  - (org, source_system, source_record_id) is unique in the DATABASE, so a
    re-upload is refused even if two uploads race;
  - a lead is EITHER existing-account OR net-new-company, never both, never
    neither;
  - region comes from the file when named, and a region-scoped actor cannot
    import into someone else's region;
  - the owner comes from the file, never silently from the importing admin.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from src.core.exceptions import Validation
from src.models.account import Account, AccountStatus
from src.models.audit_log import AuditLog
from src.models.lead import Lead
from src.models.opportunity import CloseOutcome, Opportunity, OppStage
from src.models.service_offering import ServiceOffering
from src.services.base import ActorContext
from src.services.bulk_import_service import (
    AUTO_COMMIT_ENTITIES,
    BulkImportService,
)

pytestmark = pytest.mark.integration


def _admin(w, *, region_id=..., user=None):
    """org_admin actor — the only role permitted to bulk-import."""
    u = user or w.user_exec_a
    return ActorContext(
        org_id=u.org_id,
        user_id=u.id,
        role="org_admin",
        region_id=u.region_id if region_id is ... else region_id,
        is_restricted_partner=False,
    )


async def _account(session, org_id, region_id, name="Northwind Traders"):
    from src.services.account_service import normalize_name

    a = Account(
        org_id=org_id, name=name, normalized_name=normalize_name(name),
        region_id=region_id, account_status=AccountStatus.PROSPECT,
    )
    session.add(a)
    await session.flush()
    return a


async def _offering(session, org_id, name="Cloud"):
    off = ServiceOffering(org_id=org_id, name=name, code=f"C-{uuid.uuid4().hex[:6]}")
    session.add(off)
    await session.flush()
    return off


async def _source_channel(session, org_id, code="inbound_marketing"):
    """Leads validate source_channel against the org's `lead_sources` catalogue
    (LeadService._validate_source_channel), not against a Python enum."""
    from src.models.lead_source import LeadSource

    sc = LeadSource(
        org_id=org_id, code=code, label=code.replace("_", " ").title(), is_active=True,
    )
    session.add(sc)
    await session.flush()
    return sc


async def _run(session, actor, entity_type: str, csv_text: str) -> dict:
    """upload → accept everything → commit. Returns the commit counts.

    Entities in AUTO_COMMIT_ENTITIES (leads, since 2026-08-20) commit INSIDE
    `upload_csv`, so there is nothing left for bulk_review/commit_job to do and
    calling them would report zeros for an import that in fact succeeded. For
    those the counts are read off the job — the same numbers, arrived at by the
    route the product now takes.
    """
    svc = BulkImportService(session, actor)
    job = await svc.upload_csv(
        entity_type=entity_type,
        file_bytes=csv_text.encode("utf-8"),
        file_name=f"{entity_type}s.csv",
    )
    if entity_type in AUTO_COMMIT_ENTITIES:
        return {
            "job": job,
            "committed": job.rows_committed,
            "failed": job.rows_failed,
        }
    await svc.bulk_review(job.id, accept_all_pending=True, accept_duplicates=False)
    counts = await svc.commit_job(job.id)
    return {"job": job, **counts}


# ── Opportunity import ───────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_open_opportunity_imports_with_stage_owner_and_provenance(
    session, seeded_world
):
    w = seeded_world
    admin = _admin(w)
    await _account(session, w.org_a.id, w.region_a1.id)
    await _offering(session, w.org_a.id)
    rep = w.user_rep_a1

    csv_text = (
        "name,account_name,amount,currency,stage,probability,close_date,"
        "service_offering,owner_email,source_system,source_record_id\n"
        f"Northwind Cloud Migration,Northwind Traders,\"$250,000.00\",USD,Develop,"
        f"40,2026-09-30,Cloud,{rep.email},dynamics,D365-001\n"
    )
    res = await _run(session, admin, "opportunity", csv_text)
    assert res["committed"] == 1, res
    assert res["failed"] == 0

    opp = (
        await session.execute(
            select(Opportunity).where(Opportunity.org_id == w.org_a.id)
        )
    ).scalars().one()
    assert opp.stage == OppStage.DEVELOPING          # "Develop" → developing
    assert opp.close_outcome is None                 # still open
    assert opp.tcv_amount == Decimal("250000.00")    # "$250,000.00" parsed
    assert opp.probability_pct == 40
    # The owner came from the FILE, not from the importing admin.
    assert opp.owner_user_id == rep.id
    assert opp.owner_user_id != admin.user_id
    assert opp.source_system == "dynamics"
    assert opp.source_record_id == "D365-001"


@pytest.mark.asyncio
async def test_historical_win_imports_without_firing_close_won_side_effects(
    session, seeded_world
):
    """The whole reason imported closes bypass close_won.

    Importing history must not fire the live win chain: no PROSPECT →
    ACTIVE_CUSTOMER activation, no CS handoff, and above all no revenue_actuals
    — realized revenue is the PMO feed's to state (Ledger 4), and inventing it
    from a CSV would poison the one ledger meant to be the truth.
    """
    from src.models.customer_success_handoff import CustomerSuccessHandoff
    from src.models.revenue_actual import RevenueActual

    w = seeded_world
    admin = _admin(w)
    acct = await _account(session, w.org_a.id, w.region_a1.id)
    await _offering(session, w.org_a.id)

    csv_text = (
        "name,account_name,amount,currency,stage,status,close_date\n"
        "Northwind FY25 Renewal,Northwind Traders,90000,USD,Close,Won,2026-03-31\n"
    )
    res = await _run(session, admin, "opportunity", csv_text)
    assert res["committed"] == 1, res

    opp = (
        await session.execute(
            select(Opportunity).where(Opportunity.org_id == w.org_a.id)
        )
    ).scalars().one()
    assert opp.close_outcome == CloseOutcome.WON
    assert opp.close_outcome_at is not None

    # 1. the account was NOT activated by an imported historical win
    await session.refresh(acct)
    assert acct.account_status == AccountStatus.PROSPECT

    # 2. no CS handoff was raised
    handoffs = (
        await session.execute(
            select(func.count()).select_from(CustomerSuccessHandoff)
            .where(CustomerSuccessHandoff.opportunity_id == opp.id)
        )
    ).scalar_one()
    assert handoffs == 0

    # 3. no realized revenue was fabricated
    actuals = (
        await session.execute(
            select(func.count()).select_from(RevenueActual)
            .where(RevenueActual.opportunity_id == opp.id)
        )
    ).scalar_one()
    assert actuals == 0

    # 4. the unusual authority is on the record
    audit = (
        await session.execute(
            select(AuditLog)
            .where(AuditLog.entity_id == opp.id)
            .where(AuditLog.action == "opportunity.created_via_import")
        )
    ).scalars().first()
    assert audit is not None
    assert audit.context["authority"] == "import"


@pytest.mark.asyncio
async def test_closed_import_never_also_reads_as_live_pipeline(session, seeded_world):
    """A closed deal carrying a promise + probability would be counted by
    weighted pipeline AND by bookings — the double-count this guards."""
    w = seeded_world
    admin = _admin(w)
    await _account(session, w.org_a.id, w.region_a1.id)
    await _offering(session, w.org_a.id)

    csv_text = (
        "name,account_name,amount,currency,stage,status,probability,close_date\n"
        "Lost Bid,Northwind Traders,50000,USD,Close,Lost,80,2026-02-01\n"
    )
    res = await _run(session, admin, "opportunity", csv_text)
    assert res["committed"] == 1, res

    opp = (
        await session.execute(
            select(Opportunity).where(Opportunity.org_id == w.org_a.id)
        )
    ).scalars().one()
    assert opp.close_outcome == CloseOutcome.LOST
    assert opp.has_promise is False
    # The CSV said 80 — a lost deal is 0, not 80.
    assert opp.probability_pct == 0


@pytest.mark.asyncio
async def test_reimport_of_same_source_record_is_flagged_duplicate(
    session, seeded_world
):
    w = seeded_world
    admin = _admin(w)
    await _account(session, w.org_a.id, w.region_a1.id)
    await _offering(session, w.org_a.id)

    csv_text = (
        "name,account_name,amount,currency,source_system,source_record_id\n"
        "Northwind Cloud,Northwind Traders,100000,USD,dynamics,D365-777\n"
    )
    first = await _run(session, admin, "opportunity", csv_text)
    assert first["committed"] == 1

    # Second upload of the identical export: the row is recognised BEFORE
    # commit and parked as a duplicate rather than creating a second deal.
    svc = BulkImportService(session, admin)
    job2 = await svc.upload_csv(
        entity_type="opportunity",
        file_bytes=csv_text.encode("utf-8"),
        file_name="again.csv",
    )
    rows = await svc.list_rows(job2.id)
    assert [r.status for r in rows] == ["duplicate"]
    assert "Already imported" in (rows[0].validation_error or "")

    # And accepting the duplicate anyway cannot create a second row — the
    # partial unique index refuses it at the DATABASE.
    await svc.bulk_review(job2.id, accept_duplicates=True)
    counts = await svc.commit_job(job2.id)
    assert counts["committed"] == 0
    assert counts["failed"] == 1
    # The reviewer gets a sentence, not a raw IntegrityError with SQL in it.
    rows2 = await svc.list_rows(job2.id)
    assert "Already imported" in (rows2[0].validation_error or "")
    assert "SQL" not in (rows2[0].validation_error or "")

    total = (
        await session.execute(
            select(func.count()).select_from(Opportunity)
            .where(Opportunity.org_id == w.org_a.id)
        )
    ).scalar_one()
    assert total == 1


@pytest.mark.asyncio
async def test_unknown_account_and_unknown_stage_are_refused_not_guessed(
    session, seeded_world
):
    w = seeded_world
    admin = _admin(w)
    await _account(session, w.org_a.id, w.region_a1.id)
    await _offering(session, w.org_a.id)

    svc = BulkImportService(session, admin)
    job = await svc.upload_csv(
        entity_type="opportunity",
        file_bytes=(
            b"name,account_name,amount,currency,stage\n"
            b"Ghost Deal,Nonexistent Ltd,1000,USD,Develop\n"
            b"Weird Stage,Northwind Traders,1000,USD,Teleporting\n"
        ),
        file_name="bad.csv",
    )
    rows = await svc.list_rows(job.id)
    # Row 1: the unknown ACCOUNT is no longer a refusal (0076) — the deal
    # imports unlinked, carrying the name the file gave. What must still never
    # happen is the part this test was really about: it is not attached to a
    # GUESSED account. Asserted below on the committed row.
    assert rows[0].status == "pending_review"

    # Row 2's stage is only checked at commit; it must fail loudly rather
    # than silently landing at the default stage.
    await svc.bulk_review(job.id, accept_all_pending=True)
    counts = await svc.commit_job(job.id)
    assert counts["committed"] == 1   # the unlinked deal
    assert counts["failed"] == 1      # the unreadable stage
    rows = await svc.list_rows(job.id)
    assert any("Unknown stage" in (r.validation_error or "") for r in rows)

    from src.models.opportunity import Opportunity

    ghost = (
        await session.execute(
            select(Opportunity.account_id, Opportunity.source_account_name)
            .where(Opportunity.name == "Ghost Deal")
        )
    ).one()
    assert ghost.account_id is None, "attached to a guessed account"
    assert ghost.source_account_name == "Nonexistent Ltd"


@pytest.mark.asyncio
async def test_missing_offering_falls_back_and_named_missing_offering_refuses(
    session, seeded_world
):
    """No offering column ⇒ find-or-create 'Imported — Unspecified' so an
    import needs no mapping. A NAMED offering that doesn't exist is refused —
    silently substituting the fallback would mislabel the revenue."""
    w = seeded_world
    admin = _admin(w)
    await _account(session, w.org_a.id, w.region_a1.id)

    res = await _run(
        session, admin, "opportunity",
        "name,account_name,amount,currency\n"
        "No Offering Deal,Northwind Traders,1000,USD\n",
    )
    assert res["committed"] == 1, res
    fallback = (
        await session.execute(
            select(ServiceOffering)
            .where(ServiceOffering.org_id == w.org_a.id)
            .where(ServiceOffering.code == "IMPORTED")
        )
    ).scalars().one()
    assert fallback.name == "Imported — Unspecified"

    svc = BulkImportService(session, admin)
    job = await svc.upload_csv(
        entity_type="opportunity",
        file_bytes=(
            b"name,account_name,amount,currency,service_offering\n"
            b"Typo Offering,Northwind Traders,1000,USD,Clowd\n"
        ),
        file_name="typo.csv",
    )
    await svc.bulk_review(job.id, accept_all_pending=True)
    counts = await svc.commit_job(job.id)
    assert counts["failed"] == 1
    rows = await svc.list_rows(job.id)
    assert "Service offering not found" in (rows[0].validation_error or "")


# ── Lead importer: the two gaps ──────────────────────────────────────────────


@pytest.mark.asyncio
async def test_net_new_company_lead_imports_without_an_account(session, seeded_world):
    """Rule 11's canonical case, previously impossible: account_name was a
    required header and the commit raised when it did not resolve."""
    w = seeded_world
    admin = _admin(w)
    await _source_channel(session, w.org_a.id)

    res = await _run(
        session, admin, "lead",
        "subject,source_channel,company_name,contact_first_name,"
        "contact_last_name,contact_email\n"
        "Website enquiry,inbound_marketing,Acme Rockets,Wile,Coyote,"
        "wile@acmerockets.test\n",
    )
    assert res["committed"] == 1, res

    lead = (
        await session.execute(select(Lead).where(Lead.org_id == w.org_a.id))
    ).scalars().one()
    assert lead.account_id is None            # net-new: no account yet
    assert lead.company_name == "Acme Rockets"
    assert lead.contact_email == "wile@acmerockets.test"
    assert lead.primary_contact_id is None    # seeded on convert, not here


@pytest.mark.asyncio
async def test_lead_with_both_or_neither_branch_is_refused(session, seeded_world):
    """A row that names an account AND a company is ambiguous; a row that
    names NO PARTY AT ALL is incomplete. Both are refused rather than resolved
    by quietly preferring one column.

    "Neither" got narrower on 2026-09-09: a row with no company but a named
    PERSON is a legitimate third shape (an individual enquiry — 52 of the org's
    803 real leads), so the rows below name nobody either. That is the case the
    rule still exists for: a subject and nothing else.
    """
    w = seeded_world
    admin = _admin(w)
    await _source_channel(session, w.org_a.id)
    await _account(session, w.org_a.id, w.region_a1.id)

    svc = BulkImportService(session, admin)
    job = await svc.upload_csv(
        entity_type="lead",
        file_bytes=(
            b"subject,source_channel,account_name,company_name\n"
            b"Both set,inbound_marketing,Northwind Traders,Acme Rockets\n"
            b"Neither set,inbound_marketing,,\n"
        ),
        file_name="ambiguous.csv",
    )
    rows = await svc.list_rows(job.id)
    assert [r.status for r in rows] == ["rejected", "rejected"]
    assert "EITHER" in (rows[0].validation_error or "")
    # The message now names all three ways to identify a lead, because sending
    # the reader to look for a company a row legitimately does not have was the
    # old message's failing.
    err = (rows[1].validation_error or "").lower()
    assert "person" in err and "account" in err and "company" in err


@pytest.mark.asyncio
async def test_region_comes_from_the_file_not_the_importing_admin(
    session, seeded_world
):
    """A leadership admin importing a multi-region file previously put every
    row in their OWN region, which governs who can ever see it."""
    w = seeded_world
    # Leadership actor: region_id=None, so there is no personal region to
    # fall back on — the file must carry it.
    admin = _admin(w, region_id=None)
    await _source_channel(session, w.org_a.id)

    res = await _run(
        session, admin, "lead",
        "subject,source_channel,company_name,region\n"
        f"Region A2 lead,inbound_marketing,Acme Rockets,{w.region_a2.code}\n",
    )
    assert res["committed"] == 1, res
    lead = (
        await session.execute(select(Lead).where(Lead.org_id == w.org_a.id))
    ).scalars().one()
    assert lead.region_id == w.region_a2.id


@pytest.mark.asyncio
async def test_admin_may_target_any_region_but_an_unknown_one_is_refused(
    session, seeded_world
):
    """Bulk import is org_admin/super_admin only, and NEITHER role is in
    REGION_SCOPED_ROLES — so placing a row in another region of your own org is
    legitimate, and is exactly what the `region` column is for. What must never
    happen is a region name being silently ignored: an unresolvable region is
    refused rather than quietly defaulted to the admin's own.

    (`_resolve_region_id` still carries the region-scoped refusal as
    defence-in-depth should the role gate ever widen; it is inert for the
    current gate, which is why it is not asserted here.)
    """
    w = seeded_world
    admin = _admin(w, region_id=w.region_a1.id)
    await _source_channel(session, w.org_a.id)

    svc = BulkImportService(session, admin)
    job = await svc.upload_csv(
        entity_type="lead",
        file_bytes=(
            "subject,source_channel,company_name,region\n"
            f"Other region,inbound_marketing,Acme Rockets,{w.region_a2.code}\n"
            "Bad region,inbound_marketing,Acme Balloons,Atlantis\n"
        ).encode(),
        file_name="regions.csv",
    )
    # Leads commit on upload now — no review step to drive.
    assert (job.rows_committed, job.rows_failed) == (1, 1), (
        job.rows_committed, job.rows_failed,
    )

    rows = await svc.list_rows(job.id)
    assert rows[0].status == "committed"
    assert rows[1].status == "failed"
    # A NAMED region that does not resolve is still refused, even though this
    # path gained a US fallback for rows that name no region at all.
    assert "Region not found" in (rows[1].validation_error or "")

    # The committed row landed in the region the FILE named, not the admin's.
    lead = (
        await session.execute(
            select(Lead).where(Lead.org_id == w.org_a.id)
            .where(Lead.subject == "Other region")
        )
    ).scalars().one()
    assert lead.region_id == w.region_a2.id
    assert lead.region_id != admin.region_id


@pytest.mark.asyncio
async def test_unresolvable_owner_email_is_refused_not_silently_reassigned(
    session, seeded_world
):
    """A wrong owner is invisible in the data — every ranked queue, quota
    roll-up and notification would follow the importing admin instead of the
    real seller. So an unmatched email fails the row."""
    w = seeded_world
    admin = _admin(w)
    await _account(session, w.org_a.id, w.region_a1.id)
    await _offering(session, w.org_a.id)

    svc = BulkImportService(session, admin)
    job = await svc.upload_csv(
        entity_type="opportunity",
        file_bytes=(
            b"name,account_name,amount,currency,owner_email\n"
            b"Orphan Deal,Northwind Traders,1000,USD,ghost@nowhere.test\n"
        ),
        file_name="owner.csv",
    )
    await svc.bulk_review(job.id, accept_all_pending=True)
    counts = await svc.commit_job(job.id)
    assert counts["committed"] == 0
    assert counts["failed"] == 1
    rows = await svc.list_rows(job.id)
    assert "Owner not found" in (rows[0].validation_error or "")


@pytest.mark.asyncio
async def test_opportunity_import_mirrors_the_opportunity_create_gate(
    session, seeded_world,
):
    """RE-POINTED 2026-11-17, from `test_rep_cannot_bulk_import`.

    That test pinned "bulk write stays org_admin+", which the org reversed on
    2026-11-17: whoever may create one record may create many, opportunities
    included and explicitly so. Left as it was, it would have failed against
    the feature; deleted, nothing would guard the new rule.

    So it now pins the rule that replaced it - the import gate IS the create
    gate for this entity. A rep may; `pre_sales`, which cannot write pipeline,
    may not. Both halves are needed: the refusal alone would also pass against
    a rule that forbade opportunity import outright.

    What did NOT change is the thing worth saying out loud here: an imported
    opportunity carries TCV into weighted pipeline and forecast, so it still
    lands `ready_for_review` rather than auto-committing (`AUTO_COMMIT_ENTITIES`
    does not contain it). Widening who may upload never widened what lands
    unreviewed.
    """
    w = seeded_world
    from src.core.exceptions import PermissionDenied

    def _as(role: str) -> ActorContext:
        return ActorContext(
            org_id=w.org_a.id, user_id=w.user_rep_a1.id, role=role,
            region_id=w.region_a1.id, is_restricted_partner=False,
        )

    BulkImportService(session, _as("sales_rep"))._assert_may_import("opportunity")

    for refused in ("pre_sales", "restricted_partner"):
        with pytest.raises(PermissionDenied):
            BulkImportService(session, _as(refused))._assert_may_import("opportunity")

    assert "opportunity" not in AUTO_COMMIT_ENTITIES


@pytest.mark.asyncio
async def test_opportunity_import_is_org_scoped(session, seeded_world):
    """An account in ANOTHER org must not resolve, even by exact name.

    The OUTCOME changed in 0076; the isolation did not. An unmatched account no
    longer refuses the row — the deal imports unlinked — so "rejected" would
    prove nothing about tenancy any more. What proves it is that the deal is
    attached to NOTHING: org_b's "B1 Inc" is invisible to
    `_resolve_account_id` (it filters `org_id`), so the name lands in
    `source_account_name` as text and the FK stays null.

    If tenancy ever leaked, this row would come back linked to org_b's account,
    and that is what fails here.
    """
    from src.models.opportunity import Opportunity

    w = seeded_world
    admin = _admin(w)
    await _offering(session, w.org_a.id)
    # "B1 Inc" exists, but in org_b.
    svc = BulkImportService(session, admin)
    job = await svc.upload_csv(
        entity_type="opportunity",
        file_bytes=b"name,account_name,amount,currency\nCross-org,B1 Inc,1000,USD\n",
        file_name="crossorg.csv",
    )
    await svc.bulk_review(job.id, accept_all_pending=True)
    await svc.commit_job(job.id)
    await session.flush()

    row = (
        await session.execute(
            select(
                Opportunity.org_id,
                Opportunity.account_id,
                Opportunity.source_account_name,
            ).where(Opportunity.name == "Cross-org")
        )
    ).one()
    assert row.org_id == w.org_a.id             # created in the IMPORTER's org
    assert row.account_id is None               # and linked to nothing
    assert row.source_account_name == "B1 Inc"  # the name is kept as text only


@pytest.mark.asyncio
async def test_missing_required_headers_fail_the_whole_upload(session, seeded_world):
    w = seeded_world
    admin = _admin(w)
    with pytest.raises(Validation) as e:
        await BulkImportService(session, admin).upload_csv(
            entity_type="opportunity",
            file_bytes=b"name,amount\nNo account,1000\n",
            file_name="short.csv",
        )
    assert "account_name" in str(e.value)


# ── Real-world export shapes: dates and owner names ──────────────────────────


@pytest.mark.asyncio
async def test_us_format_dates_are_detected_from_the_whole_file(
    session, seeded_world
):
    """A spreadsheet export carries M/D/YYYY, which `date.fromisoformat`
    refuses outright. The format is inferred ONCE per file from unambiguous
    evidence (8/31 can only be M/D) and applied to every row — including the
    rows that are ambiguous on their own (8/1), which is exactly why the
    decision is made file-wide instead of per row.
    """
    from datetime import date as _date

    w = seeded_world
    admin = _admin(w)
    await _account(session, w.org_a.id, w.region_a1.id)
    await _offering(session, w.org_a.id)

    res = await _run(
        session, admin, "opportunity",
        "name,account_name,amount,currency,stage,close_date\n"
        "Unambiguous,Northwind Traders,1000,USD,Close,8/31/2026\n"
        "Ambiguous alone,Northwind Traders,2000,USD,Develop,8/1/2026\n",
    )
    assert res["committed"] == 2, res

    by_name = {
        o.name: o
        for o in (
            await session.execute(
                select(Opportunity).where(Opportunity.org_id == w.org_a.id)
            )
        ).scalars().all()
    }
    assert by_name["Unambiguous"].expected_close_date == _date(2026, 8, 31)
    # Read as August 1st under the file's detected M/D convention — NOT 8 Jan.
    assert by_name["Ambiguous alone"].expected_close_date == _date(2026, 8, 1)

    # The inference is on the record.
    audit = (
        await session.execute(
            select(AuditLog)
            .where(AuditLog.action == "bulk_import.uploaded")
            .order_by(AuditLog.created_at.desc())
        )
    ).scalars().first()
    assert audit.context["date_format"] == "mdy"


@pytest.mark.asyncio
async def test_day_first_dates_are_detected_too(session, seeded_world):
    from datetime import date as _date

    w = seeded_world
    admin = _admin(w)
    await _account(session, w.org_a.id, w.region_a1.id)
    await _offering(session, w.org_a.id)

    res = await _run(
        session, admin, "opportunity",
        "name,account_name,amount,currency,close_date\n"
        "Day first,Northwind Traders,1000,USD,31/08/2026\n",
    )
    assert res["committed"] == 1, res
    opp = (
        await session.execute(
            select(Opportunity).where(Opportunity.org_id == w.org_a.id)
        )
    ).scalars().one()
    assert opp.expected_close_date == _date(2026, 8, 31)


@pytest.mark.asyncio
async def test_undecidable_and_mixed_date_files_are_refused_whole(
    session, seeded_world
):
    """Never guess. A file whose dates are all ambiguous, or which mixes both
    conventions, is refused entirely — a half-import with some months shifted
    is far worse than an upload that failed."""
    w = seeded_world
    admin = _admin(w)
    await _account(session, w.org_a.id, w.region_a1.id)

    svc = BulkImportService(session, admin)
    with pytest.raises(Validation) as amb:
        await svc.upload_csv(
            entity_type="opportunity",
            file_bytes=(
                b"name,account_name,close_date\n"
                b"A,Northwind Traders,8/1/2026\n"
                b"B,Northwind Traders,2/3/2026\n"
            ),
            file_name="ambiguous.csv",
        )
    assert "ambiguous" in str(amb.value).lower()
    assert "YYYY-MM-DD" in str(amb.value)

    with pytest.raises(Validation) as mixed:
        await svc.upload_csv(
            entity_type="opportunity",
            file_bytes=(
                b"name,account_name,close_date\n"
                b"A,Northwind Traders,8/31/2026\n"   # only M/D
                b"B,Northwind Traders,31/8/2026\n"   # only D/M
            ),
            file_name="mixed.csv",
        )
    assert "mixes date formats" in str(mixed.value)

    # A refused file leaves NO job behind to clutter Recent jobs.
    jobs = await svc.list_jobs()
    assert [j for j in jobs if j.file_name in ("ambiguous.csv", "mixed.csv")] == []


@pytest.mark.asyncio
async def test_owner_resolves_by_full_name_when_no_email_column(
    session, seeded_world
):
    """Exports name people, not addresses. `owner_name` matches
    first_name + last_name; email still wins when both are present."""
    w = seeded_world
    admin = _admin(w)
    await _account(session, w.org_a.id, w.region_a1.id)
    await _offering(session, w.org_a.id)
    rep = w.user_rep_a1
    full_name = f"{rep.first_name} {rep.last_name}"

    res = await _run(
        session, admin, "opportunity",
        "name,account_name,amount,currency,owner_name\n"
        f"Named owner,Northwind Traders,1000,USD,{full_name}\n"
        # Extra internal whitespace must still match.
        f"Spaced name,Northwind Traders,1000,USD,{rep.first_name}   {rep.last_name}\n",
    )
    assert res["committed"] == 2, res
    for opp in (
        await session.execute(
            select(Opportunity).where(Opportunity.org_id == w.org_a.id)
        )
    ).scalars().all():
        assert opp.owner_user_id == rep.id


@pytest.mark.asyncio
async def test_ambiguous_owner_name_is_refused_not_resolved_to_the_first_hit(
    session, seeded_world
):
    """Two active namesakes ⇒ refuse. Picking one would silently hand a rep's
    pipeline to their namesake, and nothing in the data would show it."""
    from src.models.user import User, UserRole

    w = seeded_world
    admin = _admin(w)
    await _account(session, w.org_a.id, w.region_a1.id)
    await _offering(session, w.org_a.id)
    rep = w.user_rep_a1
    twin = User(
        org_id=w.org_a.id, email=f"twin-{uuid.uuid4().hex[:6]}@example.com",
        first_name=rep.first_name, last_name=rep.last_name,
        role=UserRole.SALES_REP, region_id=w.region_a1.id,
    )
    session.add(twin)
    await session.flush()

    svc = BulkImportService(session, admin)
    job = await svc.upload_csv(
        entity_type="opportunity",
        file_bytes=(
            "name,account_name,amount,currency,owner_name\n"
            f"Whose deal,Northwind Traders,1000,USD,{rep.first_name} {rep.last_name}\n"
        ).encode(),
        file_name="twins.csv",
    )
    await svc.bulk_review(job.id, accept_all_pending=True)
    counts = await svc.commit_job(job.id)
    # Compared key-by-key, not as a whole dict: `commit_job` gained a
    # `remaining` field when the commit became chunkable (2026-09-09),
    # and a test that pins the RESPONSE SHAPE fails on a field it does
    # not care about. What this test is about is the counts.
    assert (counts["committed"], counts["failed"]) == (0, 1)
    rows = await svc.list_rows(job.id)
    assert "matches more than one active user" in (rows[0].validation_error or "")
