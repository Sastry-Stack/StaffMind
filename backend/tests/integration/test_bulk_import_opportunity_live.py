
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
    from src.models.lead_source import LeadSource

    sc = LeadSource(
        org_id=org_id, code=code, label=code.replace("_", " ").title(), is_active=True,
    )
    session.add(sc)
    await session.flush()
    return sc


async def _run(session, actor, entity_type: str, csv_text: str) -> dict:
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
    assert opp.stage == OppStage.DEVELOPING
    assert opp.close_outcome is None
    assert opp.tcv_amount == Decimal("250000.00")
    assert opp.probability_pct == 40
    assert opp.owner_user_id == rep.id
    assert opp.owner_user_id != admin.user_id
    assert opp.source_system == "dynamics"
    assert opp.source_record_id == "D365-001"


@pytest.mark.asyncio
async def test_historical_win_imports_without_firing_close_won_side_effects(
    session, seeded_world
):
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

    await session.refresh(acct)
    assert acct.account_status == AccountStatus.PROSPECT

    handoffs = (
        await session.execute(
            select(func.count()).select_from(CustomerSuccessHandoff)
            .where(CustomerSuccessHandoff.opportunity_id == opp.id)
        )
    ).scalar_one()
    assert handoffs == 0

    actuals = (
        await session.execute(
            select(func.count()).select_from(RevenueActual)
            .where(RevenueActual.opportunity_id == opp.id)
        )
    ).scalar_one()
    assert actuals == 0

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

    svc = BulkImportService(session, admin)
    job2 = await svc.upload_csv(
        entity_type="opportunity",
        file_bytes=csv_text.encode("utf-8"),
        file_name="again.csv",
    )
    rows = await svc.list_rows(job2.id)
    assert [r.status for r in rows] == ["duplicate"]
    assert "Already imported" in (rows[0].validation_error or "")

    await svc.bulk_review(job2.id, accept_duplicates=True)
    counts = await svc.commit_job(job2.id)
    assert counts["committed"] == 0
    assert counts["failed"] == 1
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
    assert rows[0].status == "pending_review"

    await svc.bulk_review(job.id, accept_all_pending=True)
    counts = await svc.commit_job(job.id)
    assert counts["committed"] == 1
    assert counts["failed"] == 1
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


@pytest.mark.asyncio
async def test_net_new_company_lead_imports_without_an_account(session, seeded_world):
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
    assert lead.account_id is None
    assert lead.company_name == "Acme Rockets"
    assert lead.contact_email == "wile@acmerockets.test"
    assert lead.primary_contact_id is None


@pytest.mark.asyncio
async def test_lead_with_both_or_neither_branch_is_refused(session, seeded_world):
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
    err = (rows[1].validation_error or "").lower()
    assert "person" in err and "account" in err and "company" in err


@pytest.mark.asyncio
async def test_region_comes_from_the_file_not_the_importing_admin(
    session, seeded_world
):
    w = seeded_world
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
    assert (job.rows_committed, job.rows_failed) == (1, 1), (
        job.rows_committed, job.rows_failed,
    )

    rows = await svc.list_rows(job.id)
    assert rows[0].status == "committed"
    assert rows[1].status == "failed"
    assert "Region not found" in (rows[1].validation_error or "")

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
    from src.models.opportunity import Opportunity

    w = seeded_world
    admin = _admin(w)
    await _offering(session, w.org_a.id)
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
    assert row.org_id == w.org_a.id
    assert row.account_id is None
    assert row.source_account_name == "B1 Inc"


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


@pytest.mark.asyncio
async def test_us_format_dates_are_detected_from_the_whole_file(
    session, seeded_world
):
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
    assert by_name["Ambiguous alone"].expected_close_date == _date(2026, 8, 1)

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
                b"A,Northwind Traders,8/31/2026\n"
                b"B,Northwind Traders,31/8/2026\n"
            ),
            file_name="mixed.csv",
        )
    assert "mixes date formats" in str(mixed.value)

    jobs = await svc.list_jobs()
    assert [j for j in jobs if j.file_name in ("ambiguous.csv", "mixed.csv")] == []


@pytest.mark.asyncio
async def test_owner_resolves_by_full_name_when_no_email_column(
    session, seeded_world
):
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
    assert (counts["committed"], counts["failed"]) == (0, 1)
    rows = await svc.list_rows(job.id)
    assert "matches more than one active user" in (rows[0].validation_error or "")
