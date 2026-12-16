"""An import may put its OPEN deals in the forecast — if a human ticks the box.

Org, 2026-09-09: "so during bulk import, check the box for adding it into the
forecast."

The rule this bends, and the reason it is a checkbox rather than a default:
`has_promise` is the deal owner's own forecast commitment (RD §G, H-8), which
is why "Has Promise" sits in `NOT_IMPORTABLE` and why the importer sets it
False. The org's first real migration showed the cost of that being the only
option — 486 opportunities imported, 74 open, and the Forecast page read:

    in_pipeline  0.00        won_to_date  3,796,110.00

Every deal present, none counted. Correct, and useless for somebody migrating
a live book they already forecast on.

So the importer still never assumes a promise. What is new is that a person can
state it, per file, with the consequence written beside the box — and the
statement is attributable: the job records the choice, and every deal it
touches gets an audit row.

THE ONE THING IT MAY NEVER DO is promise a CLOSED deal. A closed row carrying a
promise is counted by weighted pipeline AND by bookings, which is the exact
double count the committer already guards against.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from src.models.audit_log import AuditLog
from src.models.bulk_import import BulkImportJob
from src.models.opportunity import Opportunity
from src.models.service_offering import ServiceOffering
from src.services.base import ActorContext
from src.services.bulk_import_service import BulkImportService

pytestmark = pytest.mark.integration

NL = chr(10)


@pytest.fixture
async def admin(seeded_world):
    u = seeded_world.user_exec_a
    return ActorContext(
        org_id=u.org_id, user_id=u.id, role="org_admin",
        region_id=u.region_id, is_restricted_partner=False,
    )


@pytest.fixture
async def offering(session, seeded_world):
    off = ServiceOffering(
        org_id=seeded_world.org_a.id, name="Promise",
        code=f"PR-{uuid.uuid4().hex[:6]}",
    )
    session.add(off)
    await session.flush()
    return off


async def _import(session, admin, csv: str, *, promise: bool):
    raw = csv.encode()
    svc = BulkImportService(session, admin)
    analysis = await svc.analyze_file(
        entity_type="opportunity", file_bytes=raw, file_name="p.csv",
    )
    mapping = {
        s["header"]: s["field"] for s in analysis["suggestions"] if s.get("field")
    }
    job = await svc.upload_csv(
        entity_type="opportunity", file_bytes=raw, file_name="p.csv",
        column_mapping=mapping, promise_open_deals=promise,
    )
    await svc.bulk_review(job.id, accept_all_pending=True)
    counts = await svc.commit_job(job.id)
    await session.flush()
    return job, counts


def _open_deal(name: str, account: str) -> str:
    return (
        "name,account_name,amount,currency,probability" + NL
        + f"{name},{account},500000,USD,60" + NL
    )


async def test_OFF_by_default_nothing_lands_in_the_forecast(
    session, seeded_world, admin, offering,
):
    """The behaviour that must not change for an import that does not ask."""
    name = f"Unpromised {uuid.uuid4().hex[:8]}"
    _, counts = await _import(
        session, admin,
        _open_deal(name, seeded_world.account_a1.name),
        promise=False,
    )

    assert counts["committed"] == 1
    got = (
        await session.execute(
            select(Opportunity.has_promise).where(Opportunity.name == name)
        )
    ).scalar_one()
    assert got is False


async def test_TICKED_the_open_deal_counts_in_the_forecast(
    session, seeded_world, admin, offering,
):
    name = f"Promised {uuid.uuid4().hex[:8]}"
    _, counts = await _import(
        session, admin,
        _open_deal(name, seeded_world.account_a1.name),
        promise=True,
    )

    assert counts["committed"] == 1
    row = (
        await session.execute(
            select(Opportunity.has_promise, Opportunity.probability_pct)
            .where(Opportunity.name == name)
        )
    ).one()
    assert row.has_promise is True
    # The file's own probability is what weights it — the box says "count
    # these", not "count these at some number we made up".
    assert row.probability_pct == 60


async def test_a_CLOSED_deal_is_never_promised_however_the_box_is_set(
    session, seeded_world, admin, offering,
):
    """The invariant the checkbox may not touch. A closed deal carrying a
    promise is counted by weighted pipeline AND by bookings — the same deal,
    twice, in two different numbers."""
    won = f"Won deal {uuid.uuid4().hex[:8]}"
    lost = f"Lost deal {uuid.uuid4().hex[:8]}"
    acct = seeded_world.account_a1.name
    csv = (
        "name,account_name,amount,currency,probability,status,close_date" + NL
        + f"{won},{acct},400000,USD,60,Won,2026-03-31" + NL
        + f"{lost},{acct},300000,USD,60,Lost,2026-04-30" + NL
    )
    _, counts = await _import(session, admin, csv, promise=True)

    assert counts["committed"] == 2, counts
    rows = (
        await session.execute(
            select(Opportunity.name, Opportunity.has_promise, Opportunity.close_outcome)
            .where(Opportunity.name.in_([won, lost]))
        )
    ).all()
    assert len(rows) == 2
    for r in rows:
        assert r.close_outcome is not None
        assert r.has_promise is False, r.name


async def test_a_mixed_file_promises_only_the_open_rows(
    session, seeded_world, admin, offering,
):
    """The real shape of a migration: 486 deals, 74 of them open."""
    acct = seeded_world.account_a1.name
    tag = uuid.uuid4().hex[:6]
    csv = (
        "name,account_name,amount,currency,probability,status,close_date" + NL
        + f"Open {tag},{acct},500000,USD,50,,2027-01-31" + NL
        + f"Closed {tag},{acct},500000,USD,50,Won,2026-02-28" + NL
    )
    await _import(session, admin, csv, promise=True)

    promised = (
        await session.execute(
            select(Opportunity.name)
            .where(Opportunity.name.like(f"%{tag}"))
            .where(Opportunity.has_promise.is_(True))
        )
    ).scalars().all()
    assert promised == [f"Open {tag}"]


async def test_the_promise_is_ATTRIBUTABLE_on_each_deal(
    session, seeded_world, admin, offering,
):
    """"Why is this deal in the forecast when nobody called it?" has to be
    answerable on the deal itself — not inferred from the fact that an import
    happened that day."""
    name = f"Audited {uuid.uuid4().hex[:8]}"
    await _import(
        session, admin,
        _open_deal(name, seeded_world.account_a1.name),
        promise=True,
    )

    opp_id = (
        await session.execute(
            select(Opportunity.id).where(Opportunity.name == name)
        )
    ).scalar_one()
    rows = (
        await session.execute(
            select(AuditLog.action, AuditLog.user_id, AuditLog.context)
            .where(AuditLog.entity_id == opp_id)
            .where(AuditLog.action == "bulk_import.deal_promised")
        )
    ).all()

    assert len(rows) == 1
    assert rows[0].user_id == admin.user_id      # WHO said it
    assert "forecast" in str(rows[0].context)    # and what it does


async def test_the_JOB_records_the_choice(session, seeded_world, admin, offering):
    """On the job, not just in the audit trail: an import that moved the
    forecast should be identifiable from the jobs list. A number that changed
    for a reason nobody can see is worse than one that did not change.

    It also has to survive the review step — an opportunity import commits
    after upload, so a local variable would have been gone by then.
    """
    job, _ = await _import(
        session, admin,
        _open_deal(f"Job flag {uuid.uuid4().hex[:8]}", seeded_world.account_a1.name),
        promise=True,
    )

    stored = (
        await session.execute(
            select(BulkImportJob.promise_open_deals)
            .where(BulkImportJob.id == job.id)
        )
    ).scalar_one()
    assert stored is True


async def test_it_reaches_the_FORECAST_read(session, seeded_world, admin, offering):
    """End to end, through the number the org was actually looking at.

    `cumulative_forecast`'s in-pipeline leg filters `has_promise IS TRUE`, so
    this is the assertion that the checkbox does the thing it claims: the deal
    moves from "present but uncounted" to counted.
    """
    from src.services.target_forecast_service import ForecastService

    name = f"Forecast {uuid.uuid4().hex[:8]}"
    close = "2027-02-28"
    acct = seeded_world.account_a1.name
    csv = (
        "name,account_name,amount,currency,probability,close_date" + NL
        + f"{name},{acct},1000000,USD,50,{close}" + NL
    )

    svc = ForecastService(session, admin)
    before = await svc.cumulative_forecast(fiscal_year=2027)
    await _import(session, admin, csv, promise=True)
    after = await svc.cumulative_forecast(fiscal_year=2027)

    b = _in_pipeline(before)
    a = _in_pipeline(after)
    assert a > b, (b, a)


def _in_pipeline(payload: dict) -> float:
    """The weighted in-pipeline figure from `cumulative_forecast`.

    Read by its EXACT key. The first cut walked the payload looking for
    "in_pipeline" — which is the key the QUARTERLY report uses; this read calls
    it `in_pipeline_weighted`. So the walker found neither, returned 0.0 both
    times, and the assertion compared 0 > 0. A tolerant reader that matches
    nothing is worse than a brittle one: it fails without telling you why, and
    it would have PASSED had the assertion been `>=`.
    """
    return float(payload["in_pipeline_weighted"])
