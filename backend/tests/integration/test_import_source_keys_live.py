
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import func, select

from src.models.account import Account
from src.models.contact import Contact
from src.services.base import ActorContext
from src.services.bulk_import_service import BulkImportService

pytestmark = pytest.mark.integration

GUID_A = "11111111-1111-1111-1111-111111111111"
GUID_B = "22222222-2222-2222-2222-222222222222"


def _admin(w):
    u = w.user_exec_a
    return ActorContext(
        org_id=u.org_id, user_id=u.id, role="org_admin",
        region_id=u.region_id, is_restricted_partner=False,
    )


def _csv(*lines: str) -> str:
    return "\n".join(lines) + "\n"


async def _analyze(session, actor, entity_type, csv_text, *, source_system=None):
    return await BulkImportService(session, actor).analyze_file(
        entity_type=entity_type,
        file_bytes=csv_text.encode("utf-8"),
        file_name=f"{entity_type}.csv",
        source_system=source_system,
    )


async def _upload(session, actor, entity_type, csv_text, *, source_system=None):
    return await BulkImportService(session, actor).upload_csv(
        entity_type=entity_type,
        file_bytes=csv_text.encode("utf-8"),
        file_name=f"{entity_type}.csv",
        source_system=source_system,
    )


async def _accounts_named(session, org_id, name):
    return (
        await session.execute(
            select(func.count(Account.id))
            .where(Account.org_id == org_id)
            .where(Account.name == name)
        )
    ).scalar_one()


def _accounts_csv(w, *, tag, with_system=False):
    header = "name,region,source_record_id"
    rows = [f"Acme {tag},{w.region_a1.code},{GUID_A}"]
    if with_system:
        header += ",source_system"
        rows = [f"{r},dynamics" for r in rows]
    return _csv(header, *rows)


@pytest.mark.asyncio
async def test_a_second_upload_of_the_same_accounts_creates_nothing(
    session, seeded_world
):
    w = seeded_world
    actor = _admin(w)
    tag = uuid.uuid4().hex[:6]
    csv_text = _accounts_csv(w, tag=tag)

    job1 = await _upload(session, actor, "account", csv_text, source_system="dynamics")
    svc = BulkImportService(session, actor)
    await svc.bulk_review(job1.id, accept_all_pending=True)
    await svc.commit_job(job1.id)
    await session.flush()
    assert await _accounts_named(session, w.org_a.id, f"Acme {tag}") == 1

    job2 = await _upload(session, actor, "account", csv_text, source_system="dynamics")
    await session.flush()
    assert job2.rows_pending_review == 0
    assert await _accounts_named(session, w.org_a.id, f"Acme {tag}") == 1


@pytest.mark.asyncio
async def test_the_second_upload_names_the_source_it_came_from(
    session, seeded_world
):
    from src.models.bulk_import import BulkImportRow

    w = seeded_world
    actor = _admin(w)
    tag = uuid.uuid4().hex[:6]
    csv_text = _accounts_csv(w, tag=tag)
    job1 = await _upload(session, actor, "account", csv_text, source_system="dynamics")
    svc = BulkImportService(session, actor)
    await svc.bulk_review(job1.id, accept_all_pending=True)
    await svc.commit_job(job1.id)
    job2 = await _upload(session, actor, "account", csv_text, source_system="dynamics")
    await session.flush()

    rows = (
        await session.execute(
            select(BulkImportRow).where(BulkImportRow.job_id == job2.id)
        )
    ).scalars().all()
    assert len(rows) == 1
    assert rows[0].status == "duplicate"
    assert "dynamics" in rows[0].validation_error
    assert GUID_A in rows[0].validation_error
    assert rows[0].matched_entity_id is not None


@pytest.mark.asyncio
async def test_a_soft_deleted_account_still_blocks_a_re_import(
    session, seeded_world
):
    w = seeded_world
    actor = _admin(w)
    tag = uuid.uuid4().hex[:6]
    csv_text = _accounts_csv(w, tag=tag)
    svc = BulkImportService(session, actor)
    job1 = await _upload(session, actor, "account", csv_text, source_system="dynamics")
    await svc.bulk_review(job1.id, accept_all_pending=True)
    await svc.commit_job(job1.id)
    await session.flush()

    acct = (
        await session.execute(
            select(Account)
            .where(Account.org_id == w.org_a.id)
            .where(Account.name == f"Acme {tag}")
        )
    ).scalar_one()
    acct.is_deleted = True
    await session.flush()

    job2 = await _upload(session, actor, "account", csv_text, source_system="dynamics")
    await session.flush()
    assert job2.rows_pending_review == 0
    assert await _accounts_named(session, w.org_a.id, f"Acme {tag}") == 1


@pytest.mark.asyncio
async def test_the_preview_tells_you_to_use_the_recycle_bin(
    session, seeded_world
):
    w = seeded_world
    actor = _admin(w)
    tag = uuid.uuid4().hex[:6]
    csv_text = _accounts_csv(w, tag=tag)
    svc = BulkImportService(session, actor)
    job1 = await _upload(session, actor, "account", csv_text, source_system="dynamics")
    await svc.bulk_review(job1.id, accept_all_pending=True)
    await svc.commit_job(job1.id)

    live = await _analyze(session, actor, "account", csv_text, source_system="dynamics")
    assert len(live["duplicate_rows"]) == 1
    assert "already imported" in live["duplicate_rows"][0]["reason"].lower()
    assert "recycle bin" not in live["duplicate_rows"][0]["reason"].lower()

    acct = (
        await session.execute(
            select(Account)
            .where(Account.org_id == w.org_a.id)
            .where(Account.name == f"Acme {tag}")
        )
    ).scalar_one()
    acct.is_deleted = True
    await session.flush()

    deleted = await _analyze(
        session, actor, "account", csv_text, source_system="dynamics"
    )
    assert len(deleted["duplicate_rows"]) == 1
    assert "recycle bin" in deleted["duplicate_rows"][0]["reason"].lower()


@pytest.mark.asyncio
async def test_a_contact_with_no_email_is_still_re_runnable(
    session, seeded_world
):
    w = seeded_world
    actor = _admin(w)
    svc = BulkImportService(session, actor)
    csv_text = _csv(
        "first_name,last_name,account_name,source_record_id",
        f"Jane,Doe,{w.account_a1.name},{GUID_B}",
    )
    job1 = await _upload(session, actor, "contact", csv_text, source_system="dynamics")
    await svc.bulk_review(job1.id, accept_all_pending=True)
    await svc.commit_job(job1.id)
    await session.flush()

    count = (
        await session.execute(
            select(func.count(Contact.id))
            .where(Contact.org_id == w.org_a.id)
            .where(Contact.source_record_id == GUID_B)
        )
    ).scalar_one()
    assert count == 1

    job2 = await _upload(session, actor, "contact", csv_text, source_system="dynamics")
    await session.flush()
    assert job2.rows_pending_review == 0
    count_after = (
        await session.execute(
            select(func.count(Contact.id))
            .where(Contact.org_id == w.org_a.id)
            .where(Contact.source_record_id == GUID_B)
        )
    ).scalar_one()
    assert count_after == 1


@pytest.mark.asyncio
async def test_two_different_people_with_the_same_name_both_import(
    session, seeded_world
):
    w = seeded_world
    actor = _admin(w)
    svc = BulkImportService(session, actor)
    csv_text = _csv(
        "first_name,last_name,account_name,source_record_id",
        f"John,Smith,{w.account_a1.name},{GUID_A}",
        f"John,Smith,{w.account_a1.name},{GUID_B}",
    )
    job = await _upload(session, actor, "contact", csv_text, source_system="dynamics")
    await svc.bulk_review(job.id, accept_all_pending=True, accept_duplicates=True)
    await svc.commit_job(job.id)
    await session.flush()

    count = (
        await session.execute(
            select(func.count(Contact.id))
            .where(Contact.org_id == w.org_a.id)
            .where(Contact.last_name == "Smith")
            .where(Contact.source_record_id.in_([GUID_A, GUID_B]))
        )
    ).scalar_one()
    assert count == 2


@pytest.mark.asyncio
async def test_the_declared_source_system_applies_to_the_whole_file(
    session, seeded_world
):
    w = seeded_world
    actor = _admin(w)
    svc = BulkImportService(session, actor)
    tag = uuid.uuid4().hex[:6]
    job = await _upload(
        session, actor, "account", _accounts_csv(w, tag=tag),
        source_system="dynamics",
    )
    await svc.bulk_review(job.id, accept_all_pending=True)
    await svc.commit_job(job.id)
    await session.flush()

    acct = (
        await session.execute(
            select(Account)
            .where(Account.org_id == w.org_a.id)
            .where(Account.name == f"Acme {tag}")
        )
    ).scalar_one()
    assert acct.source_system == "dynamics"
    assert acct.source_record_id == GUID_A


@pytest.mark.asyncio
async def test_a_per_row_column_beats_the_declared_value(
    session, seeded_world
):
    w = seeded_world
    actor = _admin(w)
    svc = BulkImportService(session, actor)
    tag = uuid.uuid4().hex[:6]
    job = await _upload(
        session, actor, "account", _accounts_csv(w, tag=tag, with_system=True),
        source_system="salesforce",
    )
    await svc.bulk_review(job.id, accept_all_pending=True)
    await svc.commit_job(job.id)
    await session.flush()

    acct = (
        await session.execute(
            select(Account)
            .where(Account.org_id == w.org_a.id)
            .where(Account.name == f"Acme {tag}")
        )
    ).scalar_one()
    assert acct.source_system == "dynamics"


@pytest.mark.asyncio
async def test_omitting_it_leaves_the_import_exactly_as_it_was(
    session, seeded_world
):
    w = seeded_world
    actor = _admin(w)
    svc = BulkImportService(session, actor)
    tag = uuid.uuid4().hex[:6]
    job = await _upload(session, actor, "account", _accounts_csv(w, tag=tag))
    await svc.bulk_review(job.id, accept_all_pending=True)
    await svc.commit_job(job.id)
    await session.flush()

    acct = (
        await session.execute(
            select(Account)
            .where(Account.org_id == w.org_a.id)
            .where(Account.name == f"Acme {tag}")
        )
    ).scalar_one()
    assert acct.source_system is None
    assert acct.source_record_id is None


@pytest.mark.asyncio
async def test_a_repeated_source_id_inside_one_file_is_caught_in_the_preview(
    session, seeded_world
):
    w = seeded_world
    actor = _admin(w)
    tag = uuid.uuid4().hex[:6]
    csv_text = _csv(
        "name,region,source_record_id",
        f"Acme {tag},{w.region_a1.code},{GUID_A}",
        f"Acme {tag} Duplicate,{w.region_a1.code},{GUID_A}",
    )
    preview = await _analyze(
        session, actor, "account", csv_text, source_system="dynamics"
    )
    assert len(preview["duplicate_rows"]) == 1
    entry = preview["duplicate_rows"][0]
    assert entry["row"] == 2
    assert "earlier row" in entry["reason"].lower()
    assert preview["importable_rows"] == 1


@pytest.mark.asyncio
async def test_the_preview_reports_a_re_run_as_nothing_new(
    session, seeded_world
):
    w = seeded_world
    actor = _admin(w)
    svc = BulkImportService(session, actor)
    tag = uuid.uuid4().hex[:6]
    csv_text = _accounts_csv(w, tag=tag)
    job = await _upload(session, actor, "account", csv_text, source_system="dynamics")
    await svc.bulk_review(job.id, accept_all_pending=True)
    await svc.commit_job(job.id)

    preview = await _analyze(
        session, actor, "account", csv_text, source_system="dynamics"
    )
    assert preview["importable_rows"] == 0
    assert len(preview["duplicate_rows"]) == 1


@pytest.mark.asyncio
async def test_a_row_is_reported_once_even_when_both_tests_would_flag_it(
    session, seeded_world
):
    w = seeded_world
    actor = _admin(w)
    svc = BulkImportService(session, actor)
    tag = uuid.uuid4().hex[:6]
    csv_text = _accounts_csv(w, tag=tag)
    job = await _upload(session, actor, "account", csv_text, source_system="dynamics")
    await svc.bulk_review(job.id, accept_all_pending=True)
    await svc.commit_job(job.id)

    preview = await _analyze(
        session, actor, "account", csv_text, source_system="dynamics"
    )
    assert [e["row"] for e in preview["duplicate_rows"]] == [1]
    assert "already imported" in preview["duplicate_rows"][0]["reason"].lower()


@pytest.mark.asyncio
async def test_the_preview_shows_a_name_not_a_bare_guid(
    session, seeded_world
):
    w = seeded_world
    actor = _admin(w)
    svc = BulkImportService(session, actor)
    tag = uuid.uuid4().hex[:6]
    csv_text = _accounts_csv(w, tag=tag)
    job = await _upload(session, actor, "account", csv_text, source_system="dynamics")
    await svc.bulk_review(job.id, accept_all_pending=True)
    await svc.commit_job(job.id)

    preview = await _analyze(
        session, actor, "account", csv_text, source_system="dynamics"
    )
    assert preview["duplicate_rows"][0]["value"] == f"Acme {tag}"


@pytest.mark.asyncio
async def test_accepting_the_clean_rows_does_not_sweep_in_the_duplicates(
    session, seeded_world
):
    w = seeded_world
    actor = _admin(w)
    svc = BulkImportService(session, actor)
    tag = uuid.uuid4().hex[:6]
    first = await _upload(
        session, actor, "account", _accounts_csv(w, tag=tag), source_system="dynamics"
    )
    await svc.bulk_review(first.id, accept_all_pending=True)
    await svc.commit_job(first.id)
    await session.flush()

    mixed = _csv(
        "name,region,source_record_id",
        f"Acme {tag},{w.region_a1.code},{GUID_A}",
        f"Beta {tag},{w.region_a1.code},{GUID_B}",
    )
    job = await _upload(session, actor, "account", mixed, source_system="dynamics")
    await svc.bulk_review(job.id, accept_all_pending=True)
    await svc.commit_job(job.id)
    await session.flush()

    assert await _accounts_named(session, w.org_a.id, f"Acme {tag}") == 1
    assert await _accounts_named(session, w.org_a.id, f"Beta {tag}") == 1
