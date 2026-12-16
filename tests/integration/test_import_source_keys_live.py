"""Re-running an import must create NOTHING — for all four entities.

Migration 0055 made leads and opportunities idempotent: a
`(source_system, source_record_id)` pair plus a partial UNIQUE index, so a
second upload of the same export is refused BY THE DATABASE rather than by a
Python pre-check two concurrent uploads could both pass.

`accounts` and `contacts` never got it. Verified against the live schema before
this work: the only indexes on either table were org/region/account/domain/name
lookups and their primary keys — **no unique constraint of any kind**. So a
second upload of the real D365 export created a second copy of all 1,019
accounts and all 3,044 contacts, and nothing refused it. The Python fallbacks
were weaker than they looked:

  * accounts — the `normalized_name` probe filters `is_deleted = FALSE`, so a
    SOFT-DELETED account did not even block a re-create. The import quietly
    built a live twin of a record someone had deliberately removed.
  * contacts — dedup keyed on EMAIL, and 0066 made email optional. 299 of the
    3,044 real contacts (10%) have no address, so they fell back to
    `(first_name, last_name, account_id)` — which collapses two genuinely
    different "John Smith" at one account into one row. 0066's own docstring
    asked for `source_record_id` and left it undone.

0072 closes it. These tests pin the behaviour that closing it buys, plus the
two design decisions inside it that are not obvious:

  1. **A soft-deleted row keeps its key CLAIMED.** The index does not exclude
     it, so a re-import reports "already imported, and since deleted — restore
     it from the recycle bin". Without that sentence the operator re-uploads,
     sees "skipped", and concludes the importer is broken.
  2. **A source system is declared per FILE, not per row.** Making a 1,019-row
     export idempotent used to mean hand-adding a column and pasting
     "dynamics" into every cell — busywork whose only outcomes are "skipped it"
     (silent duplicates next run) and "typo'd one row" (that row outside the
     index).
"""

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


# ─────────────────────────────────────────────── accounts are re-runnable now


@pytest.mark.asyncio
async def test_a_second_upload_of_the_same_accounts_creates_nothing(
    session, seeded_world
):
    """The whole point. Before 0072 this produced two "Acme" accounts."""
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
    # Held as a duplicate at UPLOAD — not created, not even offered for review
    # as a clean row.
    assert job2.rows_pending_review == 0
    assert await _accounts_named(session, w.org_a.id, f"Acme {tag}") == 1


@pytest.mark.asyncio
async def test_the_second_upload_names_the_source_it_came_from(
    session, seeded_world
):
    """The row's refusal has to say WHY, or a reviewer sees "duplicate" beside
    a name they do not recognise as already imported."""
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
    # And it points at the record it matched, so the reviewer can go look.
    assert rows[0].matched_entity_id is not None


@pytest.mark.asyncio
async def test_a_soft_deleted_account_still_blocks_a_re_import(
    session, seeded_world
):
    """The decision worth pinning.

    The partial unique index does NOT exclude soft-deleted rows, deliberately:
    the alternative is that re-importing silently builds a live twin of a
    record someone deliberately removed, and the recycle bin then holds a row
    whose identity is taken. Before 0072 the account probe filtered
    `is_deleted = FALSE`, so that is exactly what happened.
    """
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
    # No live twin was created.
    assert await _accounts_named(session, w.org_a.id, f"Acme {tag}") == 1


@pytest.mark.asyncio
async def test_the_preview_tells_you_to_use_the_recycle_bin(
    session, seeded_world
):
    """"Skipped" and "skipped, and you need the recycle bin" are different
    ACTIONS, so they are different sentences. Re-importing will not resurrect a
    soft-deleted record, and an operator who is not told that will keep
    re-uploading."""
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


# ─────────────────────────────────────────────────────── contacts, same story


@pytest.mark.asyncio
async def test_a_contact_with_no_email_is_still_re_runnable(
    session, seeded_world
):
    """The 10% of the real export that broke the old dedup.

    Contact dedup keyed on email; 0066 made email optional. An address-less
    contact fell back to `(first_name, last_name, account_id)`. This row has no
    email at all, so before 0072 the ONLY thing standing between two uploads
    and two rows was a name comparison.
    """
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
    """The failure the email fallback caused, now impossible.

    Two genuinely different "John Smith" at one account are two rows in D365
    with two different GUIDs. Keyed on `(first, last, account)` they collapsed
    into one; keyed on the source id they stay two.
    """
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


# ────────────────────────────────── the source system is declared, not typed


@pytest.mark.asyncio
async def test_the_declared_source_system_applies_to_the_whole_file(
    session, seeded_world
):
    """No `source_system` COLUMN in the file, and the rows are still
    provenanced. A source system is a property of the file: every row in a
    D365 export came from D365."""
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
    """Per-row is more specific than per-file, and a genuine multi-source
    consolidation file is the case that needs it."""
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
    """Back-compat, asserted. A file with a source id but no declared system is
    NOT provenanced — `_stamp_source` refuses a half pair, because a row that
    looks provenanced to a human while sitting outside the unique index is the
    worst of both."""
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


# ────────────────────────────────────── two rows, one GUID, caught in preview


@pytest.mark.asyncio
async def test_a_repeated_source_id_inside_one_file_is_caught_in_the_preview(
    session, seeded_world
):
    """The probe queries the DATABASE, not the sheet.

    So two rows sharing a GUID both passed it and the second failed at COMMIT
    on the unique index — reported after the reviewer had already accepted the
    job. A within-file pass names it before anything is written, which is when
    a duplicate is still something you fix in the spreadsheet.
    """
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
    # The SECOND row is the one flagged; the first is legitimately importable.
    assert entry["row"] == 2
    assert "earlier row" in entry["reason"].lower()
    # And it is subtracted from what the button offers to import.
    assert preview["importable_rows"] == 1


@pytest.mark.asyncio
async def test_the_preview_reports_a_re_run_as_nothing_new(
    session, seeded_world
):
    """Reported 2026-08-21 for the name-based path, now true for the GUID path:
    the screen must not promise an import the commit then skips wholesale."""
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
    """A re-imported account matches on BOTH its GUID and its normalised name.

    It must produce ONE preview entry, not two: the importable total is
    computed by subtracting `len(duplicates)`, so a row counted twice would
    understate what the import can do — and two sentences about one row read as
    two problems.
    """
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
    # The GUID explanation wins — it is the exact one, and it is the reason the
    # import will actually skip the row.
    assert "already imported" in preview["duplicate_rows"][0]["reason"].lower()


@pytest.mark.asyncio
async def test_the_preview_shows_a_name_not_a_bare_guid(
    session, seeded_world
):
    """A preview listing 1,019 GUIDs tells the reviewer nothing they can act
    on. The row is identified the way a human identifies it."""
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


# ───────────────────────────────────────────── accepting clean rows is narrow


@pytest.mark.asyncio
async def test_accepting_the_clean_rows_does_not_sweep_in_the_duplicates(
    session, seeded_world
):
    """`bulk_review` keeps duplicates behind their own switch.

    An operator clearing a 1,019-row review queue must not silently re-create
    the rows the importer just protected them from — so `accept_all_pending`
    covers `pending_review` and nothing else.
    """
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

    # A second file: one already-imported row, one genuinely new one.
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
