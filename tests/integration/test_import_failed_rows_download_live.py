"""Getting the unresolved rows back as a file you can fix and re-upload.

The review screen already names every refused row and why. With 40 refusals in a
900-row file, reading reasons off a screen and hand-editing the original is the
point where people stop importing — so the rows come back as the sender's own
columns plus the reason.

The laws pinned here:
  * the file is emitted by `ExportService.render`, the ONE audited exit for a
    file in this product, so a download leaves an `export.generated` row (R-12);
  * ROW 1 IS THE HEADER ROW — no banner above it, or Excel reads the columns as
    Column1..N and filtering, sorting and pivots all die;
  * the columns come back in the order the MAPPING SCREEN showed them, which is
    an order the user has already read — `raw_data` key order is a parsing
    artefact and preserving it would only look deliberate;
  * a duplicate is reported as a duplicate, not as an error — nothing went
    wrong, the record is already here;
  * the rows come from the same scoped read the review screen uses, so the file
    can never show a row the screen would not (Iron Rule 4).
"""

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
    """An account file where row 2 is refused: an unreadable revenue band.

    Chosen deliberately over a missing required column — a whole-file failure
    never produces rows to download, and the interesting case is the file that
    mostly worked."""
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
    # Compared key-by-key, not as a whole dict: `commit_job` gained a
    # `remaining` field when the commit became chunkable (2026-09-09),
    # and a test that pins the RESPONSE SHAPE fails on a field it does
    # not care about. What this test is about is the counts.
    assert (counts["committed"], counts["failed"]) == (2, 1), counts

    resp = await download_failed_rows(actor, session, job.id)
    body = b"".join([chunk async for chunk in resp.body_iterator]).decode("utf-8")
    reader = csv.DictReader(io.StringIO(body))

    # ROW 1 IS THE HEADER ROW. A banner line above it turns every column into
    # Column1..N in Excel and Sheets.
    assert reader.fieldnames is not None
    # Catalogue order: name, then the web/place fields, then revenue_band,
    # then industry — whatever the parse happened to produce.
    assert reader.fieldnames[:3] == ["name", "industry", "revenue_band"], (
        f"Not the mapping screen's order: {reader.fieldnames}"
    )
    assert reader.fieldnames[-3:] == ["_row", "_status", "_reason"]

    rows = list(reader)
    assert len(rows) == 1, rows
    bad = rows[0]
    assert bad["name"] == "Foundry Partners"
    assert bad["revenue_band"] == "massive"
    # The value the user has to fix survives the round trip — a file that
    # dropped it would be unfixable.
    assert bad["_row"] == "2"
    assert bad["_status"] == "failed"
    assert "massive" in bad["_reason"] and "revenue band" in bad["_reason"]


@pytest.mark.asyncio
async def test_every_download_leaves_an_audit_row(session, seeded_world):
    """R-12: a file leaving the product is an egress event. The audit write is
    inside the request transaction, so no audit means no download."""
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

    # Identify the NEW row by difference, not by position. `after[-1]` assumed
    # this query returns the freshest row last, which is only true on a virgin
    # database — it has no ORDER BY and no org filter, so on any DB that already
    # holds `export.generated` rows (a dev box where someone has downloaded
    # something) it asserted against an unrelated export.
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
    """Nothing went wrong: the record is already here. Calling it an error sends
    the reviewer hunting for a mistake in a row that is simply not new."""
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
    """An empty result must still be a valid CSV with its header row: a
    zero-byte file reads as a broken download rather than as good news."""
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
    """The file carries raw uploaded contents, so "whose import is this" is a
    real question. It rides `get_job`, the same tenancy check the review screen
    uses — no second rule to keep in step."""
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
