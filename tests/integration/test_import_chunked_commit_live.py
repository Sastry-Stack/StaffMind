"""A migration does not fit in one HTTP request.

2026-09-09, from a real import: "when i am trying to commit the accounts i
faced one backend timeout (but they got commited), facing the same backend
timeout issue when i am trying to import the contacts".

Measured rather than guessed: a commit costs ~12-18 ms per row — three inserts
(the entity, its audit row, the import row's status) and two guard reads that
run on a per-row service and so cannot be memoised away. Against a 15-second
client timeout that gives:

    1,001 accounts  ~16 s   over
    3,042 contacts  ~50 s   well over

And the failure mode was the worst available one: the browser reported an
error while every row had landed, so the obvious next move was to import the
file again. (Source keys would have caught the duplicate — but only because
that work happened to land first.)

So `commit_job` takes a `limit` and reports `remaining`, and the client loops.
Each request stays short, the user sees progress instead of a spinner, and no
proxy or ingress idle timeout can turn a working import into a failure.

Verified at the org's real size: 3,000 contacts commit in 12 chunks with the
slowest chunk at 3.9 s.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import func, select

from src.models.bulk_import import BulkImportRow
from src.models.contact import Contact
from src.schemas.account import AccountCreate
from src.services.account_service import AccountService
from src.services.base import ActorContext
from src.services.bulk_import_service import BulkImportService

pytestmark = pytest.mark.integration

NL = chr(10)
ROWS = 12


@pytest.fixture
async def admin(seeded_world):
    u = seeded_world.user_exec_a
    return ActorContext(
        org_id=u.org_id, user_id=u.id, role="org_admin",
        region_id=u.region_id, is_restricted_partner=False,
    )


@pytest.fixture
async def staged(session, seeded_world, admin):
    """A job with ROWS accepted contacts, ready to commit."""
    acct = f"Chunk Co {uuid.uuid4().hex[:8]}"
    await AccountService(session, admin).create(
        AccountCreate(name=acct, region_id=seeded_world.region_a1.id),
    )
    await session.flush()

    tag = uuid.uuid4().hex[:6]
    body = NL.join(
        f"F{i},L{i}{tag},f{i}.{tag}@example.test,{acct}" for i in range(ROWS)
    )
    csv = ("first_name,last_name,email,account_name" + NL + body + NL).encode()
    svc = BulkImportService(session, admin)
    job = await svc.upload_csv(
        entity_type="contact", file_bytes=csv, file_name="chunk.csv",
        column_mapping={
            "first_name": "first_name", "last_name": "last_name",
            "email": "email", "account_name": "account_name",
        },
    )
    await svc.bulk_review(job.id, accept_all_pending=True)
    return svc, job, tag


async def _accepted(session, job_id) -> int:
    return int(
        (
            await session.execute(
                select(func.count(BulkImportRow.id))
                .where(BulkImportRow.job_id == job_id)
                .where(BulkImportRow.status == "accepted")
            )
        ).scalar_one()
    )


async def test_a_limited_commit_stops_at_the_limit_and_says_what_is_left(
    session, staged,
):
    svc, job, _ = staged

    first = await svc.commit_job(job.id, limit=5)

    assert first["committed"] == 5
    assert first["remaining"] == ROWS - 5
    assert await _accepted(session, job.id) == ROWS - 5


async def test_looping_until_remaining_is_zero_commits_everything(
    session, staged,
):
    """What the client does. The loop condition is `remaining`, so it has to be
    exact — one row left behind is a row the user never sees again."""
    svc, job, tag = staged

    total = passes = 0
    while True:
        r = await svc.commit_job(job.id, limit=5)
        total += r["committed"]
        passes += 1
        if not r["remaining"]:
            break
        assert passes < 20, "loop did not terminate"

    assert total == ROWS
    assert passes == 3  # 5 + 5 + 2
    landed = int(
        (
            await session.execute(
                select(func.count(Contact.id)).where(Contact.last_name.like(f"%{tag}"))
            )
        ).scalar_one()
    )
    assert landed == ROWS


async def test_the_job_stays_COMMITTING_until_the_last_chunk(session, staged):
    """A job that says "committed" with rows still queued would end the
    client's loop halfway through the file — and would look finished to
    anybody reading the jobs list."""
    svc, job, _ = staged

    await svc.commit_job(job.id, limit=5)
    await session.refresh(job)
    assert job.status == "committing"

    while (await svc.commit_job(job.id, limit=5))["remaining"]:
        pass
    await session.refresh(job)
    assert job.status == "committed"


async def test_an_unlimited_commit_still_does_the_whole_job(session, staged):
    """Back-compat, and it is not incidental: every existing test, the
    auto-commit path inside `upload_csv`, and any script call it without a
    limit. `remaining` is 0 there, so a caller that ignores the field behaves
    exactly as before."""
    svc, job, _ = staged

    r = await svc.commit_job(job.id)

    assert r["committed"] == ROWS
    assert r["remaining"] == 0
    await session.refresh(job)
    assert job.status == "committed"


async def test_a_failed_row_does_not_stall_the_loop(
    session, seeded_world, admin,
):
    """A row that fails leaves `accepted` — so if a failure did not move the
    row out of that state, `remaining` would never reach zero and the client
    would loop until its own guard stopped it. The failure has to be terminal
    for the row."""
    tag = uuid.uuid4().hex[:6]
    # Two rows, one of which cannot commit: no name and no email at all.
    csv = (
        "first_name,last_name,email,account_name" + NL
        + f"Good,Row{tag},good.{tag}@example.test,{seeded_world.account_a1.name}" + NL
        + f",,,{seeded_world.account_a1.name}" + NL
    ).encode()
    svc = BulkImportService(session, admin)
    job = await svc.upload_csv(
        entity_type="contact", file_bytes=csv, file_name="mixed.csv",
        column_mapping={
            "first_name": "first_name", "last_name": "last_name",
            "email": "email", "account_name": "account_name",
        },
    )
    await svc.bulk_review(job.id, accept_all_pending=True)

    seen = 0
    for _ in range(10):
        r = await svc.commit_job(job.id, limit=1)
        seen += r["committed"] + r["failed"]
        if not r["remaining"]:
            break
    assert await _accepted(session, job.id) == 0
    assert seen >= 1


async def test_the_route_exposes_the_limit_and_the_remainder(session, staged):
    """Through the ROUTER, because the loop lives in the browser: a `limit`
    the endpoint drops, or a `remaining` its response model omits, breaks the
    client while every service test still passes."""
    from src.routers.bulk_import import commit_job as commit_route

    svc, job, _ = staged
    actor = svc.actor

    first = await commit_route(actor, session, job.id, limit=5)
    assert first.committed == 5
    assert first.remaining == ROWS - 5

    rest = await commit_route(actor, session, job.id, limit=None)
    assert rest.committed == ROWS - 5
    assert rest.remaining == 0
