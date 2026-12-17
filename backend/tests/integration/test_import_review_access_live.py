
from __future__ import annotations

import uuid

import pytest

from tests.integration.conftest import ensure_region

from src.core.exceptions import NotFound, PermissionDenied
from src.services.base import ActorContext
from src.services.bulk_import_service import BulkImportService

pytestmark = pytest.mark.integration


def _actor(w, role, user):
    return ActorContext(
        org_id=user.org_id,
        user_id=user.id,
        role=role,
        region_id=user.region_id,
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


async def _upload_as(session, actor, *, subject=None):
    subject = subject or f"Access {uuid.uuid4().hex[:8]}"
    svc = BulkImportService(session, actor)
    job = await svc.upload_csv(
        entity_type="lead",
        file_bytes=(
            "subject,source_channel,company_name\n"
            f"{subject},inbound_marketing,Acme Rockets\n"
        ).encode(),
        file_name="mine.csv",
    )
    return svc, job, subject


@pytest.mark.asyncio
async def test_the_uploader_can_read_their_own_job_and_rows(session, seeded_world):
    w = seeded_world
    await _source_channel(session, w.org_a.id)
    await ensure_region(session, w.org_a.id)
    rep = _actor(w, "sales_rep", w.user_rep_a1)

    svc, job, _subject = await _upload_as(session, rep)

    assert (await svc.get_job(job.id)).id == job.id
    assert len(await svc.list_rows(job.id)) == 1
    assert job.id in {j.id for j in await svc.list_jobs()}


@pytest.mark.asyncio
async def test_the_uploader_can_triage_their_own_rows_without_an_admin(
    session, seeded_world
):
    w = seeded_world
    await _source_channel(session, w.org_a.id)
    await ensure_region(session, w.org_a.id)
    rep = _actor(w, "sales_rep", w.user_rep_a1)

    _svc, first, subject = await _upload_as(session, rep)
    assert first.rows_committed == 1

    svc, second, _ = await _upload_as(session, rep, subject=subject)
    held = (await svc.list_rows(second.id))[0]
    assert held.status == "duplicate"

    reviewed = await svc.review_row(held.id, accept=False)
    assert reviewed.status == "rejected"


@pytest.mark.asyncio
async def test_a_lead_duplicate_cannot_be_forced_in_and_the_ui_must_not_offer_it(
    session, seeded_world
):
    w = seeded_world
    await _source_channel(session, w.org_a.id)
    await ensure_region(session, w.org_a.id)
    rep = _actor(w, "sales_rep", w.user_rep_a1)

    _svc, _first, subject = await _upload_as(session, rep)
    svc, second, _ = await _upload_as(session, rep, subject=subject)
    held = (await svc.list_rows(second.id))[0]
    assert held.status == "duplicate"

    await svc.review_row(held.id, accept=True)
    counts = await svc.commit_job(second.id)
    assert (counts["committed"], counts["failed"]) == (0, 1)
    failed = (await svc.list_rows(second.id))[0]
    assert failed.status == "failed"
    assert "already exists" in (failed.validation_error or "")


@pytest.mark.asyncio
async def test_the_importer_calls_a_duplicate_exactly_what_the_service_refuses(
    session, seeded_world
):
    from sqlalchemy import select

    from src.models.lead import Lead

    w = seeded_world
    await _source_channel(session, w.org_a.id)
    await ensure_region(session, w.org_a.id)
    rep = _actor(w, "sales_rep", w.user_rep_a1)
    subject = f"Access {uuid.uuid4().hex[:8]}"

    svc = BulkImportService(session, rep)
    first = await svc.upload_csv(
        entity_type="lead",
        file_bytes=(
            "subject,source_channel,company_name\n"
            f"{subject},inbound_marketing,Acme Rockets\n"
        ).encode(),
        file_name="one.csv",
    )
    assert first.rows_committed == 1

    second = await svc.upload_csv(
        entity_type="lead",
        file_bytes=(
            "subject,source_channel,company_name\n"
            f"{subject},inbound_marketing,Entirely Other Ltd\n"
        ).encode(),
        file_name="two.csv",
    )
    assert (second.rows_committed, second.rows_failed) == (0, 0)
    assert (await svc.list_rows(second.id))[0].status == "duplicate"

    lead = (
        await session.execute(select(Lead).where(Lead.subject == subject))
    ).scalars().one()
    lead.is_deleted = True
    await session.flush()

    third = await svc.upload_csv(
        entity_type="lead",
        file_bytes=(
            "subject,source_channel,company_name\n"
            f"{subject},inbound_marketing,Third Co\n"
        ).encode(),
        file_name="three.csv",
    )
    assert (third.rows_committed, third.rows_failed) == (0, 0)
    assert (await svc.list_rows(third.id))[0].status == "duplicate"


@pytest.mark.asyncio
async def test_another_rep_cannot_see_or_triage_someone_elses_import(
    session, seeded_world
):
    w = seeded_world
    await _source_channel(session, w.org_a.id)
    await ensure_region(session, w.org_a.id)
    mine = _actor(w, "sales_rep", w.user_rep_a1)
    theirs = _actor(w, "sales_rep", w.user_rep_a2)

    svc_mine, job, _subject = await _upload_as(session, mine)
    row = (await svc_mine.list_rows(job.id))[0]

    other = BulkImportService(session, theirs)
    with pytest.raises(NotFound):
        await other.get_job(job.id)
    assert job.id not in {j.id for j in await other.list_jobs()}
    with pytest.raises(NotFound):
        await other.review_row(row.id, accept=True)
    with pytest.raises(NotFound):
        await other.commit_job(job.id)


@pytest.mark.asyncio
async def test_an_admin_can_still_triage_anyone_s_import(session, seeded_world):
    w = seeded_world
    await _source_channel(session, w.org_a.id)
    await ensure_region(session, w.org_a.id)
    rep = _actor(w, "sales_rep", w.user_rep_a1)
    admin = _actor(w, "org_admin", w.user_exec_a)

    svc_rep, job, _subject = await _upload_as(session, rep)

    as_admin = BulkImportService(session, admin)
    assert (await as_admin.get_job(job.id)).id == job.id
    assert job.id in {j.id for j in await as_admin.list_jobs()}


@pytest.mark.asyncio
async def test_a_role_that_may_not_import_is_still_refused(session, seeded_world):
    w = seeded_world
    await _source_channel(session, w.org_a.id)
    pre_sales = _actor(w, "pre_sales", w.user_rep_a1)

    svc = BulkImportService(session, pre_sales)
    for entity, body in (
        ("account", b"name,region\nAcme,US\n"),
        ("opportunity", b"name,account_name\nAcme Deal,Acme\n"),
    ):
        with pytest.raises(PermissionDenied):
            await svc.upload_csv(
                entity_type=entity, file_bytes=body, file_name=f"{entity}s.csv",
            )


@pytest.mark.asyncio
async def test_a_rep_may_now_import_every_entity_the_role_can_create(
    session, seeded_world,
):
    w = seeded_world
    svc = BulkImportService(session, _actor(w, "sales_rep", w.user_rep_a1))

    for entity in ("account", "contact", "lead", "opportunity"):
        svc._assert_may_import(entity)


@pytest.mark.asyncio
async def test_an_external_partner_gets_no_bulk_write_into_org_records(
    session, seeded_world,
):
    w = seeded_world
    svc = BulkImportService(session, _actor(w, "restricted_partner", w.user_rep_a1))

    for entity in ("account", "contact", "opportunity"):
        with pytest.raises(PermissionDenied):
            svc._assert_may_import(entity)

    svc._assert_may_import("lead")


@pytest.mark.asyncio
async def test_a_job_never_crosses_the_org_boundary(session, seeded_world):
    w = seeded_world
    await _source_channel(session, w.org_a.id)
    await ensure_region(session, w.org_a.id)
    mine = _actor(w, "sales_rep", w.user_rep_a1)
    _svc, job, _subject = await _upload_as(session, mine)

    foreign = ActorContext(
        org_id=w.org_b.id,
        user_id=uuid.uuid4(),
        role="org_admin",
        region_id=w.region_b1.id,
        is_restricted_partner=False,
    )
    with pytest.raises(NotFound):
        await BulkImportService(session, foreign).get_job(job.id)

@pytest.mark.asyncio
async def test_a_subject_repeated_inside_one_file_is_skipped_not_failed(
    session, seeded_world
):
    w = seeded_world
    await _source_channel(session, w.org_a.id)
    await ensure_region(session, w.org_a.id)
    rep = _actor(w, "sales_rep", w.user_rep_a1)
    subject = f"Access {uuid.uuid4().hex[:8]}"

    svc = BulkImportService(session, rep)
    job = await svc.upload_csv(
        entity_type="lead",
        file_bytes=(
            "subject,source_channel,company_name\n"
            f"{subject},inbound_marketing,Acme Rockets\n"
            f"{subject},inbound_marketing,Acme Rockets\n"
            f"{subject},inbound_marketing,Entirely Other Ltd\n"
        ).encode(),
        file_name="repeat.csv",
    )

    assert (job.rows_committed, job.rows_failed) == (2, 0)
    rows = await svc.list_rows(job.id)
    assert [r.status for r in rows] == ["committed", "duplicate", "committed"]
    assert "earlier row in this file" in (rows[1].validation_error or "")

    assert rows[0].raw_data["subject"] == f"{subject} — Acme Rockets"
    assert rows[2].raw_data["subject"] == f"{subject} — Entirely Other Ltd"
    assert rows[2].raw_data["original_subject"] == subject


@pytest.mark.asyncio
async def test_a_rejected_row_does_not_reserve_its_subject(session, seeded_world):
    w = seeded_world
    await _source_channel(session, w.org_a.id)
    await ensure_region(session, w.org_a.id)
    rep = _actor(w, "sales_rep", w.user_rep_a1)
    subject = f"Access {uuid.uuid4().hex[:8]}"

    svc = BulkImportService(session, rep)
    job = await svc.upload_csv(
        entity_type="lead",
        file_bytes=(
            "subject,source_channel,company_name,mql_status\n"
            f"{subject},inbound_marketing,Acme Rockets,nonsense\n"
            f"{subject},inbound_marketing,Acme Rockets,Approved\n"
        ).encode(),
        file_name="reject-then-use.csv",
    )

    assert (job.rows_committed, job.rows_rejected) == (1, 1)
    rows = await svc.list_rows(job.id)
    assert [r.status for r in rows] == ["rejected", "committed"]


@pytest.mark.asyncio
async def test_the_uploader_can_delete_their_own_job(session, seeded_world):
    from sqlalchemy import func, select

    from src.models.bulk_import import BulkImportRow

    w = seeded_world
    await _source_channel(session, w.org_a.id)
    await ensure_region(session, w.org_a.id)
    rep = _actor(w, "sales_rep", w.user_rep_a1)

    svc, job, _subject = await _upload_as(session, rep)
    job_id = job.id
    assert len(await svc.list_rows(job_id)) == 1

    await svc.delete_job(job_id)

    assert job_id not in {j.id for j in await svc.list_jobs()}
    with pytest.raises(NotFound):
        await svc.get_job(job_id)
    assert (
        await session.execute(
            select(func.count()).select_from(BulkImportRow)
            .where(BulkImportRow.job_id == job_id)
        )
    ).scalar_one() == 0


@pytest.mark.asyncio
async def test_deleting_the_job_keeps_the_records_it_imported(
    session, seeded_world
):
    from sqlalchemy import select

    from src.models.lead import Lead

    w = seeded_world
    await _source_channel(session, w.org_a.id)
    await ensure_region(session, w.org_a.id)
    rep = _actor(w, "sales_rep", w.user_rep_a1)

    svc, job, subject = await _upload_as(session, rep)
    assert job.rows_committed == 1

    await svc.delete_job(job.id)

    lead = (
        await session.execute(select(Lead).where(Lead.subject == subject))
    ).scalars().one()
    assert lead.is_deleted is False


@pytest.mark.asyncio
async def test_the_audit_trail_outlives_the_deleted_job(session, seeded_world):
    from sqlalchemy import select

    from src.models.audit_log import AuditLog

    w = seeded_world
    await _source_channel(session, w.org_a.id)
    await ensure_region(session, w.org_a.id)
    rep = _actor(w, "sales_rep", w.user_rep_a1)

    svc, job, _subject = await _upload_as(session, rep)
    job_id = job.id
    await svc.delete_job(job_id)

    rows = (
        await session.execute(
            select(AuditLog)
            .where(AuditLog.entity_id == job_id)
            .where(AuditLog.entity_type == "bulk_import_jobs")
        )
    ).scalars().all()
    actions = {r.action for r in rows}
    assert "bulk_import.uploaded" in actions
    assert "bulk_import.job_deleted" in actions
    deleted = next(r for r in rows if r.action == "bulk_import.job_deleted")
    assert deleted.context["imported_records_kept"] is True
    assert deleted.context["file_name"] == "mine.csv"


@pytest.mark.asyncio
async def test_another_rep_cannot_delete_someone_elses_history(
    session, seeded_world
):
    w = seeded_world
    await _source_channel(session, w.org_a.id)
    await ensure_region(session, w.org_a.id)
    mine = _actor(w, "sales_rep", w.user_rep_a1)
    theirs = _actor(w, "sales_rep", w.user_rep_a2)

    svc, job, _subject = await _upload_as(session, mine)

    with pytest.raises(NotFound):
        await BulkImportService(session, theirs).delete_job(job.id)
    assert (await svc.get_job(job.id)).id == job.id


@pytest.mark.asyncio
async def test_an_admin_can_clear_anyone_s_history(session, seeded_world):
    w = seeded_world
    await _source_channel(session, w.org_a.id)
    await ensure_region(session, w.org_a.id)
    rep = _actor(w, "sales_rep", w.user_rep_a1)
    admin = _actor(w, "org_admin", w.user_exec_a)

    _svc, job, _subject = await _upload_as(session, rep)
    await BulkImportService(session, admin).delete_job(job.id)

    with pytest.raises(NotFound):
        await BulkImportService(session, admin).get_job(job.id)


@pytest.mark.asyncio
async def test_deleting_never_crosses_the_org_boundary(session, seeded_world):
    w = seeded_world
    await _source_channel(session, w.org_a.id)
    await ensure_region(session, w.org_a.id)
    mine = _actor(w, "sales_rep", w.user_rep_a1)
    svc, job, _subject = await _upload_as(session, mine)

    foreign = ActorContext(
        org_id=w.org_b.id,
        user_id=uuid.uuid4(),
        role="org_admin",
        region_id=w.region_b1.id,
        is_restricted_partner=False,
    )
    with pytest.raises(NotFound):
        await BulkImportService(session, foreign).delete_job(job.id)
    assert (await svc.get_job(job.id)).id == job.id
