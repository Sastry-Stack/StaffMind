"""Live-Postgres integration test — who may view and triage an import.

Org decision 2026-08-20: "this review status also can give rights to the
uploaded person, not strict to admin — the user who uploaded, they can view and
take actions on the go."

What was wrong was wrong in BOTH directions at once:

  - the API was too generous on reads. `list_jobs` and `get_job` were org-scoped
    only, with no role or ownership check, so any authenticated user could page
    through a colleague's uploaded spreadsheet contents.
  - the API was too generous on writes. review/commit checked only the ROLE, so
    any sales rep could accept rows out of someone else's file.
  - and the UI was too strict. `/settings/bulk-import` was admin-only while
    `Import leads` was open to every lead-writing role, so the modal told a rep
    to open a page that bounced them to Today.

The rule now: whoever may import that entity type may triage THEIR OWN upload;
admins may triage anyone's. A job that is not yours reads as absent (NotFound,
the F-06 shape used everywhere else) rather than announcing itself with a 403.
"""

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
    """One lead file with a duplicate-prone subject, uploaded by `actor`."""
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
    """The point of the request: a rep who imports does not need an admin to
    look at the result."""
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
    """"Take actions on the go" — the review actions run under the uploader's
    own permission. Rejecting a duplicate is the action that means something:
    "yes, we already have this, drop it."

    Accepting it does NOT, which the next test pins.
    """
    w = seeded_world
    await _source_channel(session, w.org_a.id)
    await ensure_region(session, w.org_a.id)
    rep = _actor(w, "sales_rep", w.user_rep_a1)

    _svc, first, subject = await _upload_as(session, rep)
    assert first.rows_committed == 1

    # The same file again: the row is now a duplicate, held for review.
    svc, second, _ = await _upload_as(session, rep, subject=subject)
    held = (await svc.list_rows(second.id))[0]
    assert held.status == "duplicate"

    # The uploader dispositions it themselves — no admin involved.
    reviewed = await svc.review_row(held.id, accept=False)
    assert reviewed.status == "rejected"


@pytest.mark.asyncio
async def test_a_lead_duplicate_cannot_be_forced_in_and_the_ui_must_not_offer_it(
    session, seeded_world
):
    """Accepting a duplicate LEAD can never succeed, so the button is disabled.

    Lead subjects are unique ORG-WIDE (`LeadService._assert_subject_unique`),
    which is a harder rule than "this looks like a duplicate". Accepting the row
    therefore does not import it — it flips straight to `failed` carrying "a lead
    named X already exists". The affordance existed and could not work.

    This test keeps the honest behaviour documented: if `LeadService` ever drops
    the org-wide rule, this fails and the disabled button should come back.
    """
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
    # Compared key-by-key, not as a whole dict: `commit_job` gained a
    # `remaining` field when the commit became chunkable (2026-09-09),
    # and a test that pins the RESPONSE SHAPE fails on a field it does
    # not care about. What this test is about is the counts.
    assert (counts["committed"], counts["failed"]) == (0, 1)
    failed = (await svc.list_rows(second.id))[0]
    assert failed.status == "failed"
    assert "already exists" in (failed.validation_error or "")


@pytest.mark.asyncio
async def test_the_importer_calls_a_duplicate_exactly_what_the_service_refuses(
    session, seeded_world
):
    """The dedup and the service guard must agree, or the preview lies.

    The importer used to match (subject, account) while the guard is ORG-WIDE.
    So a subject already used on a DIFFERENT account was not flagged: the row
    counted as importable, and then failed at commit. Same for a subject held by
    a SOFT-DELETED lead — this query filtered `is_deleted`, the guard
    deliberately does not.
    """
    from sqlalchemy import select

    from src.models.lead import Lead

    w = seeded_world
    await _source_channel(session, w.org_a.id)
    await ensure_region(session, w.org_a.id)
    rep = _actor(w, "sales_rep", w.user_rep_a1)
    subject = f"Access {uuid.uuid4().hex[:8]}"

    # Land it against a NET-NEW company.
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

    # Same subject, DIFFERENT company: a different row by the old rule, the same
    # name by the org's rule. Must be held as a duplicate, not imported-then-
    # failed.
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

    # And a soft-deleted lead still holds its name.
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
    """The permission is "your own upload", not "any upload". Before this,
    review only checked the role — so every rep could accept rows out of a
    colleague's file."""
    w = seeded_world
    await _source_channel(session, w.org_a.id)
    await ensure_region(session, w.org_a.id)
    mine = _actor(w, "sales_rep", w.user_rep_a1)
    theirs = _actor(w, "sales_rep", w.user_rep_a2)

    svc_mine, job, _subject = await _upload_as(session, mine)
    row = (await svc_mine.list_rows(job.id))[0]

    other = BulkImportService(session, theirs)
    # Absent, not forbidden: "not yours" should not confirm that it exists.
    with pytest.raises(NotFound):
        await other.get_job(job.id)
    assert job.id not in {j.id for j in await other.list_jobs()}
    with pytest.raises(NotFound):
        await other.review_row(row.id, accept=True)
    with pytest.raises(NotFound):
        await other.commit_job(job.id)


@pytest.mark.asyncio
async def test_an_admin_can_still_triage_anyone_s_import(session, seeded_world):
    """Oversight is not removed — an admin remains able to finish an import the
    uploader abandoned."""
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
    """Widening WHO owns a job must not widen WHAT they may import.

    RE-POINTED 2026-11-17. This test used to assert that a `sales_rep` could
    not import accounts, because every entity but `lead` was admin-only. The
    org has since extended the create-gate principle to all four entities, so
    that assertion would now pass vacuously against nothing - a rep importing
    accounts is the FEATURE.

    The boundary it guards is still real, it just moved: an import gate mirrors
    its entity's CREATE gate, so a role that may not create that entity may not
    bulk-load it either. `pre_sales` may write contacts and may not write
    pipeline, which makes it the actor that still proves the rule.
    """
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
    """The 2026-11-17 widening itself, stated as a permission rather than an
    upload: `_assert_may_import` is the ONE gate for upload / review / commit,
    so proving it admits the role proves the whole journey is reachable.

    Asserted directly rather than through `upload_csv` so the test pins the
    GATE and not a file format - a header change in the account catalogue
    should not be able to make this read as a permission regression.
    """
    w = seeded_world
    svc = BulkImportService(session, _actor(w, "sales_rep", w.user_rep_a1))

    for entity in ("account", "contact", "lead", "opportunity"):
        svc._assert_may_import(entity)  # must not raise


@pytest.mark.asyncio
async def test_an_external_partner_gets_no_bulk_write_into_org_records(
    session, seeded_world,
):
    """`restricted_partner` can write pipeline on the accounts it is
    allow-listed to. That is not the same as loading a file of records the org
    then keys everything else to, so the three entities widened on 2026-11-17
    deliberately exclude it.

    Leads are asserted in the SAME test as still permitted - the carve-out is a
    decision not to GRANT three new paths, never a quiet removal of the one
    that has been live since 2026-08-19.
    """
    w = seeded_world
    svc = BulkImportService(session, _actor(w, "restricted_partner", w.user_rep_a1))

    for entity in ("account", "contact", "opportunity"):
        with pytest.raises(PermissionDenied):
            svc._assert_may_import(entity)

    svc._assert_may_import("lead")  # unchanged, and must stay that way


@pytest.mark.asyncio
async def test_a_job_never_crosses_the_org_boundary(session, seeded_world):
    """Iron Rule 4 still outranks ownership: an admin of another org cannot read
    this job even though their role would allow it in their own."""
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
    """A file listing the same subject twice is an ordinary mistake.

    Dedup runs at UPLOAD, before any row is committed — so for a repeat inside
    one file neither row existed yet, both were marked importable, the first
    created the lead and the second FAILED at commit quoting the service guard
    ("a lead named X already exists"). A user reading that had to work out that
    their own file was the cause.

    Now the upload knows which subjects the earlier rows will claim, so the
    repeat is a `duplicate` — skipped, with a sentence naming the real reason —
    and the job reports NO failures.

    THE SAME TOPIC AT A DIFFERENT COMPANY IS NOT A REPEAT (org, 2026-09-08).
    It used to be, because a lead's name is unique org-wide and "AI" is "AI"
    whoever it belongs to. But a Dynamics Topic is a CATEGORY, not a name, and
    that reading refused 476 real leads over a shared label — so a colliding
    topic is now composed with the party it belongs to before it is deduped.
    Row 3 below therefore claims a different name and imports. Rows 1 and 2 are
    the same topic AND the same company, so they still compose to the same
    thing, and the repeat is still caught here rather than at commit.
    """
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

    # And the composition is what made room for row 3 — asserted rather than
    # inferred from the count, so a future change that lets a bare repeat
    # through cannot pass this test by arriving at the same number.
    assert rows[0].raw_data["subject"] == f"{subject} — Acme Rockets"
    assert rows[2].raw_data["subject"] == f"{subject} — Entirely Other Ltd"
    assert rows[2].raw_data["original_subject"] == subject


@pytest.mark.asyncio
async def test_a_rejected_row_does_not_reserve_its_subject(session, seeded_world):
    """A row refused for an unrelated reason must not block a later valid row
    from using that subject — it was never going to create anything."""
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
            # Refused on the gate value, so it claims nothing.
            f"{subject},inbound_marketing,Acme Rockets,nonsense\n"
            f"{subject},inbound_marketing,Acme Rockets,Approved\n"
        ).encode(),
        file_name="reject-then-use.csv",
    )

    assert (job.rows_committed, job.rows_rejected) == (1, 1)
    rows = await svc.list_rows(job.id)
    assert [r.status for r in rows] == ["rejected", "committed"]

# ── Clearing the history ────────────────────────────────────────────────────
#
# "Recent jobs — can able to delete the past history if they want" (2026-08-20).
# A working week of retries makes the list unreadable, and the noise is the
# reason nobody reads it.
#
# The danger in a Delete button sitting next to an import that created 40 leads
# is that it reads as "undo the import". These tests hold the line: the receipt
# goes, the records stay, and the audit trail survives both.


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
    # The child rows went with it — the FK is ON DELETE CASCADE, so the database
    # is the policy rather than a cleanup loop that can be forgotten.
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
    """The one thing this must never do. `committed_entity_id` is a plain column
    with no foreign key, so nothing cascades into the leads — deleting the
    receipt is not undoing the purchase."""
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
    """`audit_logs` carries no FK to this table and the deletion row is written
    BEFORE the delete — so "who imported what, and when" survives the tidy-up.
    The same arrangement the recycle-bin purge uses."""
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
    # Still there for its owner.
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
