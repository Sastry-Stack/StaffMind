
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from src.models.opportunity import CloseOutcome, Opportunity
from src.models.service_offering import ServiceOffering
from src.models.user import User, UserRole
from src.services.booked_amount import (
    SOURCE_CLM_CONTRACT,
    SOURCE_REP_ENTRY,
    booked_amount,
    booked_amount_sql,
)
from src.services.opportunity_service import OpportunityService
from src.services.target_forecast_service import ForecastService, TargetService

pytestmark = pytest.mark.integration

FY = datetime.now(UTC).year
TODAY = datetime.now(UTC).date()


@pytest.fixture
async def offering(session, seeded_world):
    off = ServiceOffering(
        org_id=seeded_world.org_a.id, name="WA", code=f"WA-{uuid.uuid4().hex[:6]}"
    )
    session.add(off)
    await session.flush()
    return off


@pytest.fixture
async def manager(session, seeded_world):
    mgr = User(
        org_id=seeded_world.org_a.id,
        email=f"mgr-{uuid.uuid4().hex[:6]}@a.test",
        first_name="Mgr", last_name="WA", role=UserRole.SALES_MANAGER,
        region_id=seeded_world.region_a1.id,
    )
    session.add(mgr)
    await session.flush()
    return mgr


async def _mk_opp(session, w, actor_for, off, *, tcv, currency="USD"):
    svc = OpportunityService(session, actor_for(w.user_rep_a1))
    return await svc.create(
        name=f"WA-{uuid.uuid4().hex[:6]}",
        account_id=w.account_a1.id,
        service_offering_id=off.id,
        region_id=w.region_a1.id,
        tcv_currency=currency,
        tcv_amount=Decimal(tcv),
        expected_close_date=TODAY,
    )


@pytest.mark.asyncio
async def test_the_python_and_sql_forms_agree_row_for_row(
    session, seeded_world, actor_for, offering, manager
):
    w = seeded_world
    mgr = actor_for(manager)
    mgr_svc = OpportunityService(session, mgr)

    captured = await _mk_opp(session, w, actor_for, offering, tcv="250000")
    await mgr_svc.close_won(
        captured.id, provisional=False,
        won_exception_reason="customer_paper", evidence_ref="PO-1",
        won_amount=Decimal("220000"),
    )
    fx_captured = await _mk_opp(session, w, actor_for, offering, tcv="100000")
    await mgr_svc.close_won(
        fx_captured.id, provisional=False,
        won_exception_reason="customer_paper", evidence_ref="PO-2",
        won_amount=Decimal("90000"), won_currency="EUR",
    )
    estimate_only = await _mk_opp(session, w, actor_for, offering, tcv="70000")
    await mgr_svc.close_won(
        estimate_only.id, provisional=False,
        won_exception_reason="customer_paper", evidence_ref="PO-3",
    )
    valueless = await _mk_opp(session, w, actor_for, offering, tcv="0")
    valueless.tcv_amount = None
    await session.flush()

    ids = [captured.id, fx_captured.id, estimate_only.id, valueless.id]
    amount_expr, currency_expr = booked_amount_sql()
    sql_rows = {
        row[0]: (row[1], row[2])
        for row in (
            await session.execute(
                select(Opportunity.id, amount_expr, currency_expr).where(
                    Opportunity.id.in_(ids)
                )
            )
        ).all()
    }
    py_rows = {
        o.id: (booked_amount(o).amount, booked_amount(o).currency)
        for o in (
            await session.execute(
                select(Opportunity).where(Opportunity.id.in_(ids))
            )
        ).scalars()
    }

    assert set(sql_rows) == set(py_rows) == set(ids)
    for oid in ids:
        sql_amt, sql_ccy = sql_rows[oid]
        py_amt, py_ccy = py_rows[oid]
        assert (sql_amt is None) == (py_amt is None), oid
        if sql_amt is not None:
            assert Decimal(sql_amt) == Decimal(py_amt), oid
        assert sql_ccy == py_ccy, oid

    assert py_rows[captured.id] == (Decimal("220000.00"), "USD")
    assert py_rows[fx_captured.id] == (Decimal("90000.00"), "EUR")
    assert py_rows[estimate_only.id] == (Decimal("70000.00"), "USD")
    assert py_rows[valueless.id][0] is None


@pytest.mark.asyncio
async def test_every_won_revenue_surface_reports_the_same_captured_amount(
    session, seeded_world, actor_for, offering, manager
):
    w = seeded_world
    mgr = actor_for(manager)
    await TargetService(session, mgr).upsert_target(
        fiscal_year=FY, service_offering_id=offering.id,
        salesperson_user_id=None, target_amount=Decimal("1000000"),
        currency="USD",
    )
    opp = await _mk_opp(session, w, actor_for, offering, tcv="250000")
    await OpportunityService(session, mgr).close_won(
        opp.id, provisional=False,
        won_exception_reason="customer_paper", evidence_ref="PO-agree",
        won_amount=Decimal("220000"),
    )
    BOOKED = Decimal("220000.00")
    ESTIMATE = Decimal("250000.00")

    fsvc = ForecastService(session, mgr)

    cum = await fsvc.cumulative_forecast(FY)
    assert cum["won_to_date"] == BOOKED
    assert cum["won_to_date"] != ESTIMATE
    assert cum["gap"] == Decimal("1000000.00") - BOOKED

    window = await fsvc.bookings_in_window(
        start=TODAY - timedelta(days=1),
        end=TODAY + timedelta(days=1),
        reporting_currency="USD",
    )
    assert window == BOOKED

    runrate = await fsvc.booked_revenue_runrate(FY)
    assert sum(runrate["by_month"].values()) == BOOKED, runrate
    assert sum(runrate["by_quarter"].values()) == BOOKED, runrate

    from src.services.delivery_pmo_handoff_service import DeliveryPmoHandoffService

    bundle = await DeliveryPmoHandoffService(
        session, mgr
    ).build_handoff_bundle(opp.id)
    assert Decimal(bundle["tcv"]["amount"]) == BOOKED
    assert bundle["tcv"]["basis"] == "captured"
    assert Decimal(bundle["tcv"]["estimated_amount"]) == ESTIMATE

    amount_expr, _ = booked_amount_sql()
    db_total = (
        await session.execute(
            select(func.coalesce(func.sum(amount_expr), 0)).where(
                Opportunity.id == opp.id
            )
        )
    ).scalar_one()
    assert Decimal(db_total) == BOOKED


@pytest.mark.asyncio
async def test_the_pursuit_estimate_survives_the_close(
    session, seeded_world, actor_for, offering, manager
):
    w = seeded_world
    opp = await _mk_opp(session, w, actor_for, offering, tcv="250000")
    await OpportunityService(session, actor_for(manager)).close_won(
        opp.id, provisional=False,
        won_exception_reason="customer_paper", evidence_ref="PO-keep",
        won_amount=Decimal("220000"),
    )
    await session.refresh(opp)
    assert opp.tcv_amount == Decimal("250000.00")
    assert opp.won_amount == Decimal("220000.00")


@pytest.mark.asyncio
async def test_a_close_with_no_stated_amount_moves_no_number(
    session, seeded_world, actor_for, offering, manager
):
    w = seeded_world
    mgr = actor_for(manager)
    await TargetService(session, mgr).upsert_target(
        fiscal_year=FY, service_offering_id=offering.id,
        salesperson_user_id=None, target_amount=Decimal("500000"),
        currency="USD",
    )
    opp = await _mk_opp(session, w, actor_for, offering, tcv="180000")
    await OpportunityService(session, mgr).close_won(
        opp.id, provisional=False,
        won_exception_reason="customer_paper", evidence_ref="PO-none",
    )
    await session.refresh(opp)
    assert opp.won_amount is None
    assert opp.won_amount_source is None

    cum = await ForecastService(session, mgr).cumulative_forecast(FY)
    assert cum["won_to_date"] == Decimal("180000.00")


@pytest.mark.asyncio
async def test_the_captured_amount_and_its_provenance_are_audited(
    session, seeded_world, actor_for, offering, manager
):
    from src.models.audit_log import AuditLog

    w = seeded_world
    opp = await _mk_opp(session, w, actor_for, offering, tcv="250000")
    await OpportunityService(session, actor_for(manager)).close_won(
        opp.id, provisional=False,
        won_exception_reason="customer_paper", evidence_ref="PO-audit",
        won_amount=Decimal("221500.50"),
    )
    row = (
        await session.execute(
            select(AuditLog)
            .where(AuditLog.entity_id == opp.id)
            .where(AuditLog.action == "opportunity.closed_won_hard")
        )
    ).scalars().all()[-1]
    assert Decimal(row.context["won_amount"]) == Decimal("221500.50")
    assert row.context["won_currency"] == "USD"
    assert row.context["won_amount_source"] == SOURCE_REP_ENTRY
    assert row.context["amount_basis"] == "captured"


@pytest.mark.asyncio
async def test_a_close_without_an_amount_says_so_in_the_trail(
    session, seeded_world, actor_for, offering, manager
):
    from src.models.audit_log import AuditLog

    w = seeded_world
    opp = await _mk_opp(session, w, actor_for, offering, tcv="250000")
    await OpportunityService(session, actor_for(manager)).close_won(
        opp.id, provisional=False,
        won_exception_reason="customer_paper", evidence_ref="PO-est",
    )
    row = (
        await session.execute(
            select(AuditLog)
            .where(AuditLog.entity_id == opp.id)
            .where(AuditLog.action == "opportunity.closed_won_hard")
        )
    ).scalars().all()[-1]
    assert row.context["amount_basis"] == "tcv_estimate"
    assert row.context["won_amount"] is None


@pytest.mark.asyncio
async def test_the_database_refuses_an_amount_with_no_currency(
    session, seeded_world, actor_for, offering
):
    from sqlalchemy.exc import IntegrityError

    w = seeded_world
    opp = await _mk_opp(session, w, actor_for, offering, tcv="100000")
    nested = await session.begin_nested()
    opp.won_amount = Decimal("90000")
    opp.won_currency = None
    with pytest.raises(IntegrityError):
        await session.flush()
    await nested.rollback()


@pytest.mark.asyncio
async def test_a_contracted_figure_supersedes_the_reps_typed_one(
    session, seeded_world, actor_for, offering, manager
):
    w = seeded_world
    mgr = actor_for(manager)
    svc = OpportunityService(session, mgr)
    rep_svc = OpportunityService(session, actor_for(w.user_rep_a1))
    opp = await _mk_opp(session, w, actor_for, offering, tcv="250000")

    await rep_svc.close_won(opp.id, provisional=True, won_amount=Decimal("220000"))
    await session.refresh(opp)
    assert opp.won_amount_source == SOURCE_REP_ENTRY
    assert opp.won_amount == Decimal("220000.00")

    opp.contract_value = Decimal("235000")
    opp.contract_currency = "USD"
    await session.flush()
    await svc.close_won(
        opp.id, provisional=False, system_authority="clm_executed",
        won_amount=opp.contract_value, won_currency=opp.contract_currency,
        won_amount_source=SOURCE_CLM_CONTRACT,
    )
    await session.refresh(opp)
    assert opp.close_outcome == CloseOutcome.WON
    assert opp.won_amount == Decimal("235000.00")
    assert opp.won_amount_source == SOURCE_CLM_CONTRACT


@pytest.mark.asyncio
async def test_reverting_a_win_removes_the_captured_amount(
    session, seeded_world, actor_for, offering, manager
):
    from src.models.audit_log import AuditLog

    w = seeded_world
    mgr = actor_for(manager)
    svc = OpportunityService(session, mgr)
    opp = await _mk_opp(session, w, actor_for, offering, tcv="250000")
    await svc.close_won(
        opp.id, provisional=False,
        won_exception_reason="customer_paper", evidence_ref="PO-revert",
        won_amount=Decimal("220000"),
    )
    await svc.revert_won(opp.id, reason="Booked against the wrong account")
    await session.refresh(opp)

    assert opp.close_outcome is None
    assert opp.won_amount is None
    assert opp.won_currency is None
    assert opp.won_amount_source is None
    assert booked_amount(opp).amount == Decimal("250000.00")

    row = (
        await session.execute(
            select(AuditLog)
            .where(AuditLog.entity_id == opp.id)
            .where(AuditLog.action == "opportunity.won_reverted")
        )
    ).scalars().all()[-1]
    assert Decimal(row.context["won_amount_cleared"]) == Decimal("220000.00")
    assert row.context["won_currency_cleared"] == "USD"


@pytest.mark.asyncio
async def test_a_provisional_win_may_capture_an_amount_and_stays_labelled_apart(
    session, seeded_world, actor_for, offering, manager
):
    w = seeded_world
    mgr = actor_for(manager)
    rep_svc = OpportunityService(session, actor_for(w.user_rep_a1))
    await TargetService(session, mgr).upsert_target(
        fiscal_year=FY, service_offering_id=offering.id,
        salesperson_user_id=None, target_amount=Decimal("500000"),
        currency="USD",
    )
    opp = await _mk_opp(session, w, actor_for, offering, tcv="100000")
    await rep_svc.close_won(opp.id, provisional=True, won_amount=Decimal("95000"))
    await session.refresh(opp)
    assert opp.close_outcome == CloseOutcome.WON_PROVISIONAL
    assert opp.won_amount == Decimal("95000.00")

    cum = await ForecastService(session, mgr).cumulative_forecast(FY)
    assert cum["won_to_date"] == Decimal("0.00")
    assert cum["won_provisional"] == Decimal("95000.00")


@pytest.mark.asyncio
async def test_sorting_by_booked_amount_uses_the_coalesce_not_the_raw_column(
    session, seeded_world, actor_for, offering, manager
):
    w = seeded_world
    mgr = actor_for(manager)
    svc = OpportunityService(session, mgr)

    big_uncaptured = await _mk_opp(session, w, actor_for, offering, tcv="900000")
    await svc.close_won(
        big_uncaptured.id, provisional=False,
        won_exception_reason="customer_paper", evidence_ref="PO-SORT-1",
    )
    small_captured = await _mk_opp(session, w, actor_for, offering, tcv="10000")
    await svc.close_won(
        small_captured.id, provisional=False,
        won_exception_reason="customer_paper", evidence_ref="PO-SORT-2",
        won_amount=Decimal("500000"),
    )
    await session.flush()

    items, _ = await svc.list(
        close_outcome=CloseOutcome.WON, sort="booked", order="desc", limit=50
    )
    ranked = [o.id for o in items]
    assert big_uncaptured.id in ranked and small_captured.id in ranked
    assert ranked.index(big_uncaptured.id) < ranked.index(small_captured.id)

    items_asc, _ = await svc.list(
        close_outcome=CloseOutcome.WON, sort="booked", order="asc", limit=50
    )
    ranked_asc = [o.id for o in items_asc]
    assert ranked_asc.index(small_captured.id) < ranked_asc.index(big_uncaptured.id)


@pytest.mark.asyncio
async def test_an_unknown_sort_key_still_falls_back_instead_of_erroring(
    session, seeded_world, actor_for, offering, manager
):
    svc = OpportunityService(session, actor_for(manager))
    items, _ = await svc.list(sort="'; drop table opportunities; --", limit=5)
    assert isinstance(items, list)


@pytest.mark.asyncio
async def test_the_export_carries_the_closed_amount_and_its_provenance(
    session, seeded_world, actor_for, offering, manager
):
    import csv as _csv
    import io as _io

    from src.routers import exports as exports_router

    w = seeded_world
    mgr = actor_for(manager)
    opp = await _mk_opp(session, w, actor_for, offering, tcv="250000")
    await OpportunityService(session, mgr).close_won(
        opp.id, provisional=False,
        won_exception_reason="customer_paper", evidence_ref="PO-EXP",
        won_amount=Decimal("220000"),
    )
    await session.flush()

    resp = await exports_router.export_opportunities(
        mgr, session, fmt="csv",
        columns="name,won_amount,won_currency,won_amount_source,tcv_amount",
    )
    chunks = []
    async for chunk in resp.body_iterator:
        chunks.append(chunk if isinstance(chunk, bytes) else chunk.encode())
    reader = _csv.DictReader(_io.StringIO(b"".join(chunks).decode("utf-8")))
    rows = list(reader)
    headers = list(reader.fieldnames or [])

    assert "Closed Amount" in headers
    assert "Closed Amount Source" in headers
    mine = [r for r in rows if r["Opportunity"] == opp.name]
    assert len(mine) == 1
    assert Decimal(mine[0]["Closed Amount"]) == Decimal("220000.00")
    assert mine[0]["Closed Amount Source"] == SOURCE_REP_ENTRY
    assert Decimal(mine[0]["TCV"]) == Decimal("250000.00")


@pytest.mark.asyncio
async def test_an_uncaptured_win_exports_an_empty_closed_amount_not_a_zero(
    session, seeded_world, actor_for, offering, manager
):
    import csv as _csv
    import io as _io

    from src.routers import exports as exports_router

    w = seeded_world
    mgr = actor_for(manager)
    opp = await _mk_opp(session, w, actor_for, offering, tcv="180000")
    await OpportunityService(session, mgr).close_won(
        opp.id, provisional=False,
        won_exception_reason="customer_paper", evidence_ref="PO-EXP-NIL",
    )
    await session.flush()

    resp = await exports_router.export_opportunities(
        mgr, session, fmt="csv", columns="name,won_amount,tcv_amount",
    )
    chunks = []
    async for chunk in resp.body_iterator:
        chunks.append(chunk if isinstance(chunk, bytes) else chunk.encode())
    reader = _csv.DictReader(_io.StringIO(b"".join(chunks).decode("utf-8")))
    mine = [r for r in reader if r["Opportunity"] == opp.name]
    assert len(mine) == 1
    assert mine[0]["Closed Amount"].strip() == ""
    assert Decimal(mine[0]["TCV"]) == Decimal("180000.00")


@pytest.fixture
async def booked_ladder(session, seeded_world, actor_for, offering, manager):
    w = seeded_world
    mgr_svc = OpportunityService(session, actor_for(manager))
    rep_svc = OpportunityService(session, actor_for(w.user_rep_a1))

    captured_low = await _mk_opp(session, w, actor_for, offering, tcv="500000")
    await mgr_svc.close_won(
        captured_low.id, provisional=False,
        won_exception_reason="customer_paper", evidence_ref="PO-F-1",
        won_amount=Decimal("120000"),
    )
    captured_high = await _mk_opp(session, w, actor_for, offering, tcv="50000")
    await mgr_svc.close_won(
        captured_high.id, provisional=False,
        won_exception_reason="customer_paper", evidence_ref="PO-F-2",
        won_amount=Decimal("400000"),
    )
    uncaptured = await _mk_opp(session, w, actor_for, offering, tcv="300000")
    await mgr_svc.close_won(
        uncaptured.id, provisional=False,
        won_exception_reason="customer_paper", evidence_ref="PO-F-3",
    )
    open_big = await _mk_opp(session, w, actor_for, offering, tcv="900000")
    lost_big = await _mk_opp(session, w, actor_for, offering, tcv="800000")
    from src.models.opportunity import ClosedLostReason

    await rep_svc.close_lost(lost_big.id, reason=ClosedLostReason.PRICE)
    await session.flush()

    class L:
        pass

    l = L()
    l.captured_low = captured_low
    l.captured_high = captured_high
    l.uncaptured = uncaptured
    l.open_big = open_big
    l.lost_big = lost_big
    return l


@pytest.mark.asyncio
async def test_the_closed_amount_bound_reads_the_captured_figure_not_the_estimate(
    session, seeded_world, actor_for, manager, booked_ladder
):
    svc = OpportunityService(session, actor_for(manager))
    items, total = await svc.list(booked_min=Decimal("200000"), limit=50)
    ids = {o.id for o in items}

    assert booked_ladder.captured_low.id not in ids
    assert booked_ladder.captured_high.id in ids
    assert total == len(ids)


@pytest.mark.asyncio
async def test_an_uncaptured_win_is_matched_on_the_estimate_the_column_shows(
    session, seeded_world, actor_for, manager, booked_ladder
):
    svc = OpportunityService(session, actor_for(manager))
    items, _ = await svc.list(booked_min=Decimal("200000"), limit=50)
    assert booked_ladder.uncaptured.id in {o.id for o in items}

    items, _ = await svc.list(booked_min=Decimal("350000"), limit=50)
    assert booked_ladder.uncaptured.id not in {o.id for o in items}


@pytest.mark.asyncio
async def test_open_and_lost_deals_never_satisfy_a_closed_amount_bound(
    session, seeded_world, actor_for, manager, booked_ladder
):
    svc = OpportunityService(session, actor_for(manager))
    items, _ = await svc.list(booked_min=Decimal("100000"), limit=50)
    ids = {o.id for o in items}
    assert booked_ladder.open_big.id not in ids
    assert booked_ladder.lost_big.id not in ids


@pytest.mark.asyncio
async def test_a_provisional_win_is_included_because_the_column_shows_it(
    session, seeded_world, actor_for, offering, manager
):
    w = seeded_world
    opp = await _mk_opp(session, w, actor_for, offering, tcv="100000")
    await OpportunityService(session, actor_for(w.user_rep_a1)).close_won(
        opp.id, provisional=True, won_amount=Decimal("95000")
    )
    await session.flush()

    items, _ = await OpportunityService(session, actor_for(manager)).list(
        booked_min=Decimal("50000"), limit=50
    )
    assert opp.id in {o.id for o in items}


@pytest.mark.asyncio
async def test_pairing_it_with_a_lost_outcome_returns_nothing_rather_than_lying(
    session, seeded_world, actor_for, manager, booked_ladder
):
    svc = OpportunityService(session, actor_for(manager))
    items, total = await svc.list(
        close_outcome=CloseOutcome.LOST, booked_min=Decimal("1"), limit=50
    )
    assert items == []
    assert total == 0


@pytest.mark.asyncio
async def test_the_bound_is_inclusive_at_both_edges(
    session, seeded_world, actor_for, manager, booked_ladder
):
    svc = OpportunityService(session, actor_for(manager))
    at_min, _ = await svc.list(booked_min=Decimal("400000"), limit=50)
    assert booked_ladder.captured_high.id in {o.id for o in at_min}
    at_max, _ = await svc.list(booked_max=Decimal("120000"), limit=50)
    assert booked_ladder.captured_low.id in {o.id for o in at_max}


@pytest.mark.asyncio
async def test_the_filtered_count_matches_the_filtered_page(
    session, seeded_world, actor_for, manager, booked_ladder
):
    svc = OpportunityService(session, actor_for(manager))
    _, total = await svc.list(
        booked_min=Decimal("200000"), booked_max=Decimal("450000"), limit=50
    )
    items, _ = await svc.list(
        booked_min=Decimal("200000"), booked_max=Decimal("450000"), limit=50
    )
    assert total == len(items)
    ids = {o.id for o in items}
    assert booked_ladder.captured_high.id in ids
    assert booked_ladder.uncaptured.id in ids
    assert booked_ladder.captured_low.id not in ids


@pytest.mark.asyncio
async def test_the_export_applies_the_same_closed_amount_bound(
    session, seeded_world, actor_for, manager, booked_ladder
):
    import csv as _csv
    import io as _io

    from src.routers import exports as exports_router
    from src.routers.opportunities import list_opportunities

    mgr = actor_for(manager)
    listed = await list_opportunities(
        mgr, session, page=1, page_size=200, booked_min=Decimal("200000")
    )
    resp = await exports_router.export_opportunities(
        mgr, session, fmt="csv", booked_min=Decimal("200000")
    )
    chunks = []
    async for chunk in resp.body_iterator:
        chunks.append(chunk if isinstance(chunk, bytes) else chunk.encode())
    rows = list(_csv.DictReader(_io.StringIO(b"".join(chunks).decode("utf-8"))))

    assert len(rows) == listed.total
    names = {r["Opportunity"] for r in rows}
    assert booked_ladder.captured_high.name in names
    assert booked_ladder.captured_low.name not in names
    assert booked_ladder.open_big.name not in names


@pytest.mark.asyncio
async def test_the_audit_row_records_the_closed_amount_bounds(
    session, seeded_world, actor_for, manager, booked_ladder
):
    from src.models.audit_log import AuditLog
    from src.routers import exports as exports_router

    mgr = actor_for(manager)
    await exports_router.export_opportunities(
        mgr, session, fmt="csv",
        booked_min=Decimal("150000"), booked_max=Decimal("450000"),
    )
    row = (
        await session.execute(
            select(AuditLog)
            .where(AuditLog.org_id == seeded_world.org_a.id)
            .where(AuditLog.action == "export.generated")
        )
    ).scalars().all()[-1]
    assert row.context["filters"]["booked_min"] == "150000"
    assert row.context["filters"]["booked_max"] == "450000"
