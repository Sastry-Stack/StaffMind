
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
    assert row.probability_pct == 60


async def test_a_CLOSED_deal_is_never_promised_however_the_box_is_set(
    session, seeded_world, admin, offering,
):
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
    assert rows[0].user_id == admin.user_id
    assert "forecast" in str(rows[0].context)


async def test_the_JOB_records_the_choice(session, seeded_world, admin, offering):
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
    return float(payload["in_pipeline_weighted"])
