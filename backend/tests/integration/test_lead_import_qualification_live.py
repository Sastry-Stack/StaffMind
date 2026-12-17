
from __future__ import annotations

import uuid

import pytest

from tests.integration.conftest import ensure_region
from sqlalchemy import func, select

from src.models.account import Account
from src.models.audit_log import AuditLog
from src.models.lead import Lead, LeadStatus, MqlStatus, SqlStatus
from src.services.base import ActorContext
from src.services.bulk_import_service import BulkImportService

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


async def _source_channel(session, org_id, code="inbound_marketing"):
    from src.models.lead_source import LeadSource

    sc = LeadSource(
        org_id=org_id, code=code, label="Inbound Marketing", is_active=True,
    )
    session.add(sc)
    await session.flush()
    return sc


def _subject() -> str:
    return f"Import lead {uuid.uuid4().hex[:8]}"


async def _upload(session, actor, csv_text, name="leads.csv"):
    svc = BulkImportService(session, actor)
    job = await svc.upload_csv(
        entity_type="lead", file_bytes=csv_text.encode("utf-8"), file_name=name,
    )
    return svc, job


async def _lead(session, subject):
    return (
        await session.execute(select(Lead).where(Lead.subject == subject))
    ).scalars().one()


@pytest.mark.asyncio
async def test_both_gates_approved_in_the_sheet_qualifies_the_lead(
    session, seeded_world
):
    w = seeded_world
    await _source_channel(session, w.org_a.id)
    await ensure_region(session, w.org_a.id)
    subj = _subject()

    _svc, job = await _upload(
        session, _admin(w),
        "subject,source_channel,company_name,mql_status,sql_status\n"
        f"{subj},inbound_marketing,Acme Rockets,Approved,Approved\n",
    )
    assert (job.rows_committed, job.rows_failed) == (1, 0)

    lead = await _lead(session, subj)
    assert lead.mql_status == MqlStatus.APPROVED
    assert lead.sql_status == SqlStatus.APPROVED
    assert lead.status == LeadStatus.QUALIFIED
    assert lead.mql_approved_by is not None
    assert lead.sql_approved_at is not None


@pytest.mark.asyncio
async def test_only_sql_approved_leaves_the_lead_at_new(session, seeded_world):
    w = seeded_world
    await _source_channel(session, w.org_a.id)
    await ensure_region(session, w.org_a.id)
    subj = _subject()

    _svc, job = await _upload(
        session, _admin(w),
        "subject,source_channel,company_name,mql_status,sql_status\n"
        f"{subj},inbound_marketing,Acme Rockets,Pending,Approved\n",
    )
    assert job.rows_committed == 1

    lead = await _lead(session, subj)
    assert lead.sql_status == SqlStatus.APPROVED
    assert lead.status == LeadStatus.NEW
    assert lead.mql_approved_by is None


@pytest.mark.asyncio
async def test_a_rejected_gate_in_the_sheet_closes_the_lead(session, seeded_world):
    w = seeded_world
    await _source_channel(session, w.org_a.id)
    await ensure_region(session, w.org_a.id)
    subj = _subject()

    _svc, job = await _upload(
        session, _admin(w),
        "subject,source_channel,company_name,status,mql_status\n"
        f"{subj},inbound_marketing,Acme Rockets,Engaged,Rejected\n",
    )
    assert job.rows_committed == 1

    lead = await _lead(session, subj)
    assert lead.mql_status == MqlStatus.REJECTED
    assert lead.status == LeadStatus.DISQUALIFIED


@pytest.mark.asyncio
async def test_a_stage_alone_imports_without_touching_the_gates(
    session, seeded_world
):
    w = seeded_world
    await _source_channel(session, w.org_a.id)
    await ensure_region(session, w.org_a.id)
    subj = _subject()

    _svc, job = await _upload(
        session, _admin(w),
        "subject,source_channel,company_name,status\n"
        f"{subj},inbound_marketing,Acme Rockets,Contacted\n",
    )
    assert job.rows_committed == 1

    lead = await _lead(session, subj)
    assert lead.status == LeadStatus.ATTEMPTING_CONTACT
    assert lead.mql_status == MqlStatus.PENDING
    assert lead.sql_status == SqlStatus.PENDING


@pytest.mark.asyncio
async def test_an_imported_gate_is_traceable_as_imported(session, seeded_world):
    w = seeded_world
    await _source_channel(session, w.org_a.id)
    await ensure_region(session, w.org_a.id)
    admin_actor = _admin(w)
    subj = _subject()

    _svc, job = await _upload(
        session, admin_actor,
        "subject,source_channel,company_name,sql_status\n"
        f"{subj},inbound_marketing,Acme Rockets,Approved\n",
    )
    assert job.rows_committed == 1

    lead = await _lead(session, subj)
    assert lead.sql_approved_by == admin_actor.user_id

    row = (
        await session.execute(
            select(AuditLog)
            .where(AuditLog.entity_id == lead.id)
            .where(AuditLog.action == "lead.qualification_imported")
        )
    ).scalars().one()
    assert row.context["source"] == "bulk_import"
    assert row.context["decided_in_source_system_by"] == "unknown"
    assert row.context["after"]["sql_status"] == "approved"


@pytest.mark.asyncio
async def test_converted_is_refused_rather_than_faked(session, seeded_world):
    w = seeded_world
    await _source_channel(session, w.org_a.id)
    await ensure_region(session, w.org_a.id)
    subj = _subject()

    svc, job = await _upload(
        session, _admin(w),
        "subject,source_channel,company_name,status\n"
        f"{subj},inbound_marketing,Acme Rockets,Converted\n",
    )
    assert (job.rows_committed, job.rows_rejected) == (0, 1)
    row = (await svc.list_rows(job.id))[0]
    assert "opportunity" in (row.validation_error or "").lower()


@pytest.mark.asyncio
async def test_an_unreadable_gate_value_is_refused_before_anything_is_created(
    session, seeded_world
):
    w = seeded_world
    await _source_channel(session, w.org_a.id)
    await ensure_region(session, w.org_a.id)
    name = f"Test {uuid.uuid4().hex[:6]}"
    subj = _subject()

    svc, job = await _upload(
        session, _admin(w),
        "subject,source_channel,account_name,mql_status\n"
        f"{subj},inbound_marketing,{name},banana\n",
    )
    assert (job.rows_committed, job.rows_rejected) == (0, 1)
    assert "banana" in ((await svc.list_rows(job.id))[0].validation_error or "")
    assert (
        await session.execute(
            select(func.count()).select_from(Account).where(Account.name == name)
        )
    ).scalar_one() == 0


@pytest.mark.asyncio
async def test_the_preview_says_which_accounts_map_and_which_are_created(
    session, seeded_world
):
    w = seeded_world
    await _source_channel(session, w.org_a.id)
    await ensure_region(session, w.org_a.id)
    existing = w.account_a1.name
    fresh = f"Test {uuid.uuid4().hex[:6]}"

    svc = BulkImportService(session, _admin(w))
    plan = (await svc.analyze_file(
        entity_type="lead",
        file_bytes=(
            "subject,account_name\n"
            f"One,{existing}\n"
            f"Two,{fresh}\n"
            f"Three,{fresh.lower()}\n"
        ).encode(),
        file_name="plan.csv",
        source_channel="inbound_marketing",
    ))["account_plan"]

    assert plan["matched"] == [existing]
    assert plan["will_create"] == [fresh]
    assert plan["unmatched_effect"] == "created"


@pytest.mark.asyncio
async def test_the_preview_does_not_promise_creation_for_opportunities(
    session, seeded_world
):
    w = seeded_world
    svc = BulkImportService(session, _admin(w))
    plan = (await svc.analyze_file(
        entity_type="opportunity",
        file_bytes=b"name,account_name\nDeal,Nowhere Ltd\n",
        file_name="opps.csv",
        column_mapping={"name": "name", "account_name": "account_name"},
    ))["account_plan"]

    assert plan["will_create"] == ["Nowhere Ltd"]
    assert plan["unmatched_effect"] == "imported_unlinked"


@pytest.mark.asyncio
async def test_the_preview_names_the_row_and_the_reason(session, seeded_world):
    w = seeded_world
    svc = BulkImportService(session, _admin(w))
    result = await svc.analyze_file(
        entity_type="lead",
        file_bytes=(
            "subject,company_name,mql_status\n"
            "Fine one,Acme Rockets,Approved\n"
            "Broken,Acme Balloons,new\n"
        ).encode(),
        file_name="rows.csv",
        source_channel="inbound_marketing",
    )

    assert result["total_rows"] == 2
    assert result["importable_rows"] == 1

    errors = result["row_errors"]
    assert len(errors) == 1
    assert errors[0]["row"] == 2
    assert errors[0]["field"] == "mql_status"
    assert "new" in errors[0]["message"]
    assert not result["row_errors_truncated"]


@pytest.mark.asyncio
async def test_the_preview_reason_is_the_same_sentence_the_import_gives(
    session, seeded_world
):
    w = seeded_world
    await _source_channel(session, w.org_a.id)
    await ensure_region(session, w.org_a.id)
    subj = _subject()
    csv = (
        "subject,source_channel,company_name,sql_status\n"
        f"{subj},inbound_marketing,Acme Rockets,maybe\n"
    )

    svc = BulkImportService(session, _admin(w))
    predicted = (await svc.analyze_file(
        entity_type="lead", file_bytes=csv.encode(), file_name="one.csv",
    ))["row_errors"][0]["message"]

    _svc, job = await _upload(session, _admin(w), csv)
    actual = (await _svc.list_rows(job.id))[0].validation_error

    assert predicted == actual


@pytest.mark.asyncio
async def test_a_row_number_in_the_preview_matches_the_review_page(
    session, seeded_world
):
    w = seeded_world
    await _source_channel(session, w.org_a.id)
    await ensure_region(session, w.org_a.id)
    good_a, good_b, bad = _subject(), _subject(), _subject()
    csv = (
        "subject,source_channel,company_name,mql_status\n"
        f"{good_a},inbound_marketing,Acme Rockets,Approved\n"
        f"{bad},inbound_marketing,Acme Balloons,nonsense\n"
        f"{good_b},inbound_marketing,Acme Kites,Pending\n"
    )

    svc = BulkImportService(session, _admin(w))
    predicted = (await svc.analyze_file(
        entity_type="lead", file_bytes=csv.encode(), file_name="three.csv",
    ))["row_errors"]
    assert [e["row"] for e in predicted] == [2]

    _svc, job = await _upload(session, _admin(w), csv)
    refused = [r for r in await _svc.list_rows(job.id) if r.status == "rejected"]
    assert [r.row_number for r in refused] == [2]
    assert (job.rows_committed, job.rows_rejected) == (2, 1)


@pytest.mark.asyncio
async def test_other_refusals_also_carry_their_row_and_reason(
    session, seeded_world
):
    w = seeded_world
    svc = BulkImportService(session, _admin(w))
    result = await svc.analyze_file(
        entity_type="lead",
        file_bytes=(
            "subject,company_name,account_name\n"
            "Both branches,Acme Rockets,Northwind Traders\n"
            "Neither,,\n"
            ",Acme Balloons,\n"
        ).encode(),
        file_name="branches.csv",
        source_channel="inbound_marketing",
    )
    assert result["importable_rows"] == 0
    by_row = {e["row"]: e for e in result["row_errors"]}
    assert "two different" in by_row[1]["message"]
    assert "Acme Rockets" in by_row[1]["message"]
    assert "Northwind Traders" in by_row[1]["message"]
    row2 = by_row[2]["message"].lower()
    assert "person" in row2 and "account" in row2 and "company" in row2
    assert by_row[3]["field"] == "subject"


@pytest.mark.asyncio
async def test_the_list_is_capped_but_the_counts_are_not(session, seeded_world):
    from src.services.bulk_import_service import _MAX_PREVIEW_ERRORS

    w = seeded_world
    bad_rows = _MAX_PREVIEW_ERRORS + 5
    lines = "".join(
        f"Row {i},Acme Rockets,nonsense\n" for i in range(bad_rows)
    )
    svc = BulkImportService(session, _admin(w))
    result = await svc.analyze_file(
        entity_type="lead",
        file_bytes=("subject,company_name,mql_status\n" + lines).encode(),
        file_name="many.csv",
        source_channel="inbound_marketing",
    )

    assert result["importable_rows"] == 0
    assert len(result["row_errors"]) == _MAX_PREVIEW_ERRORS
    assert result["row_errors_truncated"] is True
    counted = sum(i["count"] for i in result["row_issues"])
    assert counted == bad_rows


@pytest.mark.asyncio
async def test_the_preview_names_rows_already_on_file(session, seeded_world):
    w = seeded_world
    await _source_channel(session, w.org_a.id)
    await ensure_region(session, w.org_a.id)
    taken = _subject()
    fresh = _subject()

    _svc, job = await _upload(
        session, _admin(w),
        "subject,source_channel,company_name\n"
        f"{taken},inbound_marketing,Acme Rockets\n",
    )
    assert job.rows_committed == 1

    svc = BulkImportService(session, _admin(w))
    result = await svc.analyze_file(
        entity_type="lead",
        file_bytes=(
            "subject,company_name\n"
            f"{taken},Acme Rockets\n"
            f"{fresh},Acme Rockets\n"
        ).encode(),
        file_name="dupes.csv",
        source_channel="inbound_marketing",
    )

    dupes = result["duplicate_rows"]
    assert [d["row"] for d in dupes] == [1]
    assert dupes[0]["value"] == taken
    assert "already exists" in dupes[0]["reason"]
    assert result["importable_rows"] == 1


@pytest.mark.asyncio
async def test_the_preview_catches_a_subject_repeated_within_the_file(
    session, seeded_world
):
    w = seeded_world
    subj = _subject()
    svc = BulkImportService(session, _admin(w))
    result = await svc.analyze_file(
        entity_type="lead",
        file_bytes=(
            "subject,company_name\n"
            f"{subj},Acme Rockets\n"
            f"{subj},Other Ltd\n"
            f"{subj},Third Co\n"
        ).encode(),
        file_name="repeat.csv",
        source_channel="inbound_marketing",
    )
    assert result["duplicate_rows"] == []
    assert result["importable_rows"] == 3


@pytest.mark.asyncio
async def test_the_same_topic_at_the_same_company_is_still_a_duplicate(
    session, seeded_world
):
    w = seeded_world
    subj = _subject()
    svc = BulkImportService(session, _admin(w))
    result = await svc.analyze_file(
        entity_type="lead",
        file_bytes=(
            "subject,company_name\n"
            f"{subj},Acme Rockets\n"
            f"{subj},Acme Rockets\n"
        ).encode(),
        file_name="same-party.csv",
        source_channel="inbound_marketing",
    )
    assert [d["row"] for d in result["duplicate_rows"]] == [2]
    assert "earlier row" in result["duplicate_rows"][0]["reason"]
    assert result["importable_rows"] == 1


@pytest.mark.asyncio
async def test_a_row_is_never_counted_against_the_total_twice(
    session, seeded_world
):
    w = seeded_world
    await _source_channel(session, w.org_a.id)
    await ensure_region(session, w.org_a.id)
    taken = _subject()
    _svc, job = await _upload(
        session, _admin(w),
        "subject,source_channel,company_name\n"
        f"{taken},inbound_marketing,Acme Rockets\n",
    )
    assert job.rows_committed == 1

    svc = BulkImportService(session, _admin(w))
    result = await svc.analyze_file(
        entity_type="lead",
        file_bytes=(
            "subject,company_name,mql_status\n"
            f"{taken},Acme Rockets,nonsense\n"
        ).encode(),
        file_name="both.csv",
        source_channel="inbound_marketing",
    )
    reported = len(result["duplicate_rows"]) + len(result["row_errors"])
    assert reported == 1, (result["duplicate_rows"], result["row_errors"])
    assert result["importable_rows"] == 0


@pytest.mark.asyncio
async def test_the_prediction_matches_what_the_import_then_does(
    session, seeded_world
):
    w = seeded_world
    await _source_channel(session, w.org_a.id)
    await ensure_region(session, w.org_a.id)
    taken, fresh = _subject(), _subject()
    _svc, first = await _upload(
        session, _admin(w),
        "subject,source_channel,company_name\n"
        f"{taken},inbound_marketing,Acme Rockets\n",
    )
    assert first.rows_committed == 1

    csv = (
        "subject,source_channel,company_name\n"
        f"{taken},inbound_marketing,Acme Rockets\n"
        f"{fresh},inbound_marketing,Acme Rockets\n"
    )
    svc = BulkImportService(session, _admin(w))
    predicted = (await svc.analyze_file(
        entity_type="lead", file_bytes=csv.encode(), file_name="p.csv",
    ))["importable_rows"]

    _svc2, job = await _upload(session, _admin(w), csv)
    assert job.rows_committed == predicted


@pytest.mark.asyncio
async def test_an_exact_account_match_IS_predicted_and_similarity_is_declared(
    session, seeded_world
):
    w = seeded_world
    svc = BulkImportService(session, _admin(w))
    result = await svc.analyze_file(
        entity_type="account",
        file_bytes=f"name,region\n{w.account_a1.name},US\n".encode(),
        file_name="accts.csv",
        column_mapping={"name": "name", "region": "region"},
    )
    assert len(result["duplicate_rows"]) == 1
    assert result["duplicate_rows"][0]["value"] == w.account_a1.name
    assert result["importable_rows"] == 0
    assert "similar" in (result["duplicate_note"] or "").lower()
