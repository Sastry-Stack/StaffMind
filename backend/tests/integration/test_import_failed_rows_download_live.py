
from __future__ import annotations

import csv
import io

import pytest
from sqlalchemy import select

from src.models.audit_log import AuditLog
from src.services.base import ActorContext
from src.services.bulk_import_service import BulkImportService

pytestmark = pytest.mark.integration


def _admin(w, user=None):
    u = user or w.user_exec_a
    return ActorContext(
        org_id=u.org_id, user_id=u.id, role="org_admin",
        region_id=u.region_id, is_restricted_partner=False,
    )


def _csv(*lines: str) -> str:
    return "\n".join(lines) + "\n"


async def _job_with_refusals(session, actor):
    svc = BulkImportService(session, actor)
    text = _csv(
        "Company Name,Annual Revenue,Sector",
        '"Ridgeline Manufacturing","250M-1B","Industrial"',
        '"Foundry Partners","massive","Industrial"',
        '"Cascade Metals","<50M","Industrial"',
    )
    job = await svc.upload_csv(
        entity_type="account",
        file_bytes=text.encode("utf-8"),
        file_name="companies.csv",
        column_mapping={
            "Company Name": "name",
            "Annual Revenue": "revenue_band",
            "Sector": "industry",
        },
    )
    await svc.bulk_review(job.id, accept_all_pending=True, accept_duplicates=False)
    counts = await svc.commit_job(job.id)
    return job, counts


@pytest.mark.asyncio
async def test_the_refused_rows_come_back_as_the_senders_own_columns(
    session, seeded_world
):
    from src.routers.bulk_import import download_failed_rows

    w = seeded_world
    actor = _admin(w)
    job, counts = await _job_with_refusals(session, actor)
    assert (counts["committed"], counts["failed"]) == (2, 1), counts

    resp = await download_failed_rows(actor, session, job.id)
    body = b"".join([chunk async for chunk in resp.body_iterator]).decode("utf-8")
    reader = csv.DictReader(io.StringIO(body))

    assert reader.fieldnames is not None
    assert reader.fieldnames[:3] == ["name", "industry", "revenue_band"], (
        f"Not the mapping screen's order: {reader.fieldnames}"
    )
    assert reader.fieldnames[-3:] == ["_row", "_status", "_reason"]

    rows = list(reader)
    assert len(rows) == 1, rows
    bad = rows[0]
    assert bad["name"] == "Foundry Partners"
    assert bad["revenue_band"] == "massive"
    assert bad["_row"] == "2"
    assert bad["_status"] == "failed"
    assert "massive" in bad["_reason"] and "revenue band" in bad["_reason"]


@pytest.mark.asyncio
async def test_every_download_leaves_an_audit_row(session, seeded_world):
    from src.routers.bulk_import import download_failed_rows

    w = seeded_world
    actor = _admin(w)
    job, _ = await _job_with_refusals(session, actor)

    before = (
        await session.execute(
            select(AuditLog).where(AuditLog.action == "export.generated")
        )
    ).scalars().all()

    resp = await download_failed_rows(actor, session, job.id)
    _ = b"".join([chunk async for chunk in resp.body_iterator])

    after = (
        await session.execute(
            select(AuditLog).where(AuditLog.action == "export.generated")
        )
    ).scalars().all()
    assert len(after) == len(before) + 1

    new_rows = [r for r in after if r.id not in {b.id for b in before}]
    assert len(new_rows) == 1, "the download must write exactly one audit row"
    row = new_rows[0]
    assert row.user_id == actor.user_id
    assert row.context["dataset"] == "import-account-unresolved"
    assert row.context["row_count"] == 1
    assert row.context["filters"]["job_id"] == str(job.id)


@pytest.mark.asyncio
async def test_a_possible_duplicate_reads_as_a_duplicate_not_an_error(
    session, seeded_world
):
    from src.routers.bulk_import import download_failed_rows
    from src.models.account import Account
    from src.services.account_service import normalize_name

    w = seeded_world
    actor = _admin(w)
    session.add(Account(
        org_id=w.org_a.id, name="Ridgeline Manufacturing",
        normalized_name=normalize_name("Ridgeline Manufacturing"),
        region_id=w.region_a1.id,
    ))
    await session.flush()

    svc = BulkImportService(session, actor)
    job = await svc.upload_csv(
        entity_type="account",
        file_bytes=_csv("name", '"Ridgeline Manufacturing"').encode("utf-8"),
        file_name="companies.csv",
    )
    resp = await download_failed_rows(actor, session, job.id)
    body = b"".join([chunk async for chunk in resp.body_iterator]).decode("utf-8")
    rows = list(csv.DictReader(io.StringIO(body)))

    assert len(rows) == 1
    assert rows[0]["_status"] == "duplicate"
    assert "duplicate" in rows[0]["_reason"].lower()


@pytest.mark.asyncio
async def test_a_clean_import_downloads_a_header_and_no_rows(
    session, seeded_world
):
    from src.routers.bulk_import import download_failed_rows

    w = seeded_world
    actor = _admin(w)
    svc = BulkImportService(session, actor)
    job = await svc.upload_csv(
        entity_type="account",
        file_bytes=_csv("name", '"Brand New Company Ltd"').encode("utf-8"),
        file_name="companies.csv",
    )
    await svc.bulk_review(job.id, accept_all_pending=True, accept_duplicates=False)
    assert (await svc.commit_job(job.id))["failed"] == 0

    resp = await download_failed_rows(actor, session, job.id)
    body = b"".join([chunk async for chunk in resp.body_iterator]).decode("utf-8")
    assert body.strip() != ""
    assert list(csv.DictReader(io.StringIO(body))) == []


@pytest.mark.asyncio
async def test_another_orgs_import_is_not_downloadable(session, seeded_world):
    from src.core.exceptions import NotFound, PermissionDenied
    from src.routers.bulk_import import download_failed_rows

    w = seeded_world
    job, _ = await _job_with_refusals(session, _admin(w))

    import uuid as _uuid

    from src.models.user import User

    outsider = User(
        org_id=w.org_b.id, email=f"b-{_uuid.uuid4().hex[:6]}@ex.com",
        first_name="Ola", last_name="Nord", role="org_admin",
        region_id=w.region_b1.id, is_active=True,
    )
    session.add(outsider)
    await session.flush()
    other_org = ActorContext(
        org_id=w.org_b.id, user_id=outsider.id, role="org_admin",
        region_id=w.region_b1.id, is_restricted_partner=False,
    )
    with pytest.raises((NotFound, PermissionDenied)):
        await download_failed_rows(other_org, session, job.id)
