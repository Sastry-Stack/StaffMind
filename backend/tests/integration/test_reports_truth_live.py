
from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from src.models.opportunity import CloseOutcome
from src.models.service_offering import ServiceOffering
from src.models.user import User, UserRole
from src.routers.reports import bob_cockpit, leaderboard, sales_leader_dashboard
from src.services.base import ActorContext
from src.services.opportunity_service import OpportunityService
from src.services.org_settings_service import OrgSettingsService
from src.services.target_forecast_service import TargetService

pytestmark = pytest.mark.integration

START_MONTH = 4


@pytest.fixture
async def admin_a(session, seeded_world):
    u = User(
        org_id=seeded_world.org_a.id,
        email=f"adm-{uuid.uuid4().hex[:6]}@a.test",
        first_name="Adm", last_name="A", role=UserRole.ORG_ADMIN,
        region_id=seeded_world.region_a1.id,
    )
    session.add(u)
    await session.flush()
    return u


@pytest.fixture
async def fiscal_april(session, seeded_world, actor_for, admin_a):
    await OrgSettingsService(session, actor_for(admin_a)).update_settings(
        {"fiscal_year_start_month": START_MONTH}
    )
    return START_MONTH


@pytest.fixture
async def offering_a(session, seeded_world):
    off = ServiceOffering(
        org_id=seeded_world.org_a.id, name="RT", code=f"RT-{uuid.uuid4().hex[:6]}"
    )
    session.add(off)
    await session.flush()
    return off


async def _closed_opp(
    session, actor_for, w, offering, *, tcv, outcome, closed_at, currency="USD"
):
    opp = await OpportunityService(session, actor_for(w.user_rep_a1)).create(
        name=f"RT-{uuid.uuid4().hex[:6]}",
        account_id=w.account_a1.id,
        service_offering_id=offering.id,
        region_id=w.region_a1.id,
        tcv_currency=currency,
        tcv_amount=Decimal(tcv),
    )
    opp.close_outcome = outcome
    opp.close_outcome_at = closed_at
    await session.flush()
    return opp


def _exec(w):
    return ActorContext(
        org_id=w.org_a.id, user_id=w.user_exec_a.id, role="exec",
        region_id=w.user_exec_a.region_id, is_restricted_partner=False,
    )


@pytest.mark.asyncio
async def test_leaderboard_is_fiscal_and_firm_only(
    session, seeded_world, actor_for, offering_a, fiscal_april
):
    w = seeded_world
    now = datetime.now(UTC)
    in_fy = datetime(now.year, 5, 10, tzinfo=UTC)
    prior_fy = datetime(now.year, 2, 10, tzinfo=UTC)

    await _closed_opp(session, actor_for, w, offering_a, tcv="200000",
                      outcome=CloseOutcome.WON, closed_at=in_fy)
    await _closed_opp(session, actor_for, w, offering_a, tcv="50000",
                      outcome=CloseOutcome.WON_PROVISIONAL, closed_at=in_fy)
    await _closed_opp(session, actor_for, w, offering_a, tcv="70000",
                      outcome=CloseOutcome.LOST, closed_at=in_fy)
    await _closed_opp(session, actor_for, w, offering_a, tcv="300000",
                      outcome=CloseOutcome.WON, closed_at=prior_fy)

    out = await leaderboard(_exec(w), session)
    row = next(
        r for r in out["leaderboard"] if r["id"] == str(w.user_rep_a1.id)
    )
    assert Decimal(row["revenue"]) == Decimal("200000")
    assert row["closed_won_count"] == 1
    assert row["closed_lost_count"] == 1
    assert row["win_rate"] == 50.0
    assert Decimal(row["provisional_revenue"]) == Decimal("50000")


@pytest.mark.asyncio
async def test_leaderboard_accepts_explicit_fiscal_year(
    session, seeded_world, actor_for, offering_a, fiscal_april
):
    w = seeded_world
    now = datetime.now(UTC)
    in_fy = datetime(now.year, 5, 10, tzinfo=UTC)
    prior_fy_dt = datetime(now.year, 2, 10, tzinfo=UTC)
    prior_fy_label = now.year - 1

    await _closed_opp(session, actor_for, w, offering_a, tcv="200000",
                      outcome=CloseOutcome.WON, closed_at=in_fy)
    await _closed_opp(session, actor_for, w, offering_a, tcv="300000",
                      outcome=CloseOutcome.WON, closed_at=prior_fy_dt)

    out = await leaderboard(_exec(w), session, fiscal_year=prior_fy_label)
    assert out["fiscal_year"] == prior_fy_label
    row = next(
        r for r in out["leaderboard"] if r["id"] == str(w.user_rep_a1.id)
    )
    assert Decimal(row["revenue"]) == Decimal("300000")


@pytest.mark.asyncio
async def test_dashboard_is_fiscal_firm_and_fx_converted(
    session, seeded_world, actor_for, offering_a, fiscal_april, admin_a
):
    w = seeded_world
    now = datetime.now(UTC)
    in_fy = datetime(now.year, 5, 10, tzinfo=UTC)
    prior_fy = datetime(now.year, 2, 10, tzinfo=UTC)

    from src.services.fx_rate_service import FxRateService

    await FxRateService(session, actor_for(admin_a)).refresh()

    await OpportunityService(session, actor_for(w.user_rep_a1)).create(
        name=f"USD-{uuid.uuid4().hex[:6]}", account_id=w.account_a1.id,
        service_offering_id=offering_a.id, region_id=w.region_a1.id,
        tcv_currency="USD", tcv_amount=Decimal("100000"), probability_pct=50,
        has_promise=True,
    )
    await OpportunityService(session, actor_for(w.user_rep_a1)).create(
        name=f"EUR-{uuid.uuid4().hex[:6]}", account_id=w.account_a1.id,
        service_offering_id=offering_a.id, region_id=w.region_a1.id,
        tcv_currency="EUR", tcv_amount=Decimal("92590"), probability_pct=50,
        has_promise=True,
    )
    await _closed_opp(session, actor_for, w, offering_a, tcv="200000",
                      outcome=CloseOutcome.WON, closed_at=in_fy)
    await _closed_opp(session, actor_for, w, offering_a, tcv="50000",
                      outcome=CloseOutcome.WON_PROVISIONAL, closed_at=in_fy)
    await _closed_opp(session, actor_for, w, offering_a, tcv="70000",
                      outcome=CloseOutcome.LOST, closed_at=in_fy)
    await _closed_opp(session, actor_for, w, offering_a, tcv="300000",
                      outcome=CloseOutcome.WON, closed_at=prior_fy)

    out = await sales_leader_dashboard(_exec(w), session, fiscal_year=None, quarter=None)

    assert Decimal(out["achieved_total"]) == Decimal("200000.00")
    assert Decimal(out["provisional_total"]) == Decimal("50000.00")
    assert out["win_rate"] == pytest.approx(66.7, abs=0.1)
    assert Decimal("199000") < Decimal(out["pipeline_total"]) < Decimal("201000")
    assert out["is_indicative"] is True


@pytest.mark.asyncio
async def test_bob_cockpit_axes_level_select_and_firm_won(
    session, seeded_world, actor_for, offering_a, fiscal_april, admin_a
):
    w = seeded_world
    now = datetime.now(UTC)
    fy = now.year if now.month >= START_MONTH else now.year - 1
    in_fy = datetime(fy, 5, 10, tzinfo=UTC)

    tsvc = TargetService(session, actor_for(admin_a))
    await tsvc.upsert_target(
        fiscal_year=fy, service_offering_id=offering_a.id,
        salesperson_user_id=None, target_amount=Decimal("1000000"),
        currency="USD",
    )
    await tsvc.upsert_target(
        fiscal_year=fy, service_offering_id=offering_a.id,
        salesperson_user_id=w.user_rep_a1.id, target_amount=Decimal("400000"),
        currency="USD",
    )
    await _closed_opp(session, actor_for, w, offering_a, tcv="200000",
                      outcome=CloseOutcome.WON, closed_at=in_fy)
    await _closed_opp(session, actor_for, w, offering_a, tcv="50000",
                      outcome=CloseOutcome.WON_PROVISIONAL, closed_at=in_fy)

    out = await bob_cockpit(_exec(w), session, fiscal_year=fy)

    row = next(
        r for r in out["by_service_offering"]
        if r["service_offering_id"] == str(offering_a.id)
    )
    assert Decimal(row["target"]) == Decimal("1000000")
    assert Decimal(row["won"]) == Decimal("200000")
    assert Decimal(row["won_provisional"]) == Decimal("50000")


@pytest.mark.asyncio
async def test_bob_cockpit_axes_fx_convert_never_raw_add(
    session, seeded_world, actor_for, offering_a, fiscal_april, admin_a
):
    from src.services.fx_rate_service import FxRateService

    w = seeded_world
    now = datetime.now(UTC)
    fy = now.year if now.month >= START_MONTH else now.year - 1
    in_fy = datetime(fy, 5, 10, tzinfo=UTC)

    await FxRateService(session, actor_for(admin_a)).refresh()

    await _closed_opp(session, actor_for, w, offering_a, tcv="100000",
                      outcome=CloseOutcome.WON, closed_at=in_fy)
    await _closed_opp(session, actor_for, w, offering_a, tcv="92590",
                      outcome=CloseOutcome.WON, closed_at=in_fy, currency="EUR")

    out = await bob_cockpit(_exec(w), session, fiscal_year=fy)

    row = next(
        r for r in out["by_service_offering"]
        if r["service_offering_id"] == str(offering_a.id)
    )
    region_row = next(
        r for r in out["by_region"] if r["region_id"] == str(w.region_a1.id)
    )
    assert Decimal("199000") < Decimal(row["won"]) < Decimal("201000")
    assert Decimal("199000") < Decimal(region_row["won"]) < Decimal("201000")
    assert Decimal(row["won"]) == Decimal(out["won_to_date_total"])
    assert Decimal(region_row["won"]) == Decimal(out["won_to_date_total"])
    assert out["fx_indicative"] is True


@pytest.mark.asyncio
async def test_bob_cockpit_payload_honesty(
    session, seeded_world, actor_for, offering_a, fiscal_april, admin_a
):
    w = seeded_world
    now = datetime.now(UTC)
    fy = now.year if now.month >= START_MONTH else now.year - 1
    in_fy = datetime(fy, 5, 10, tzinfo=UTC)

    tsvc = TargetService(session, actor_for(admin_a))
    await tsvc.upsert_target(
        fiscal_year=fy, service_offering_id=offering_a.id,
        salesperson_user_id=None, target_amount=Decimal("1000000"),
        currency="USD",
    )
    await tsvc.upsert_target(
        fiscal_year=fy, service_offering_id=offering_a.id,
        salesperson_user_id=w.user_rep_a1.id, target_amount=Decimal("100000"),
        currency="USD",
    )
    await _closed_opp(session, actor_for, w, offering_a, tcv="200000",
                      outcome=CloseOutcome.WON, closed_at=in_fy)
    await _closed_opp(session, actor_for, w, offering_a, tcv="50000",
                      outcome=CloseOutcome.WON_PROVISIONAL, closed_at=in_fy)
    await OpportunityService(session, actor_for(w.user_rep_a1)).create(
        name=f"PIPE-{uuid.uuid4().hex[:6]}", account_id=w.account_a1.id,
        service_offering_id=offering_a.id, region_id=w.region_a1.id,
        tcv_currency="USD", tcv_amount=Decimal("100000"), probability_pct=50,
        has_promise=True,
        expected_close_date=datetime(fy, 6, 15, tzinfo=UTC).date(),
    )

    out = await bob_cockpit(_exec(w), session, fiscal_year=fy)

    assert out["attainment_pct"] == pytest.approx(20.0, abs=0.01)
    assert Decimal(out["coverage_x"]) == Decimal("0.06")
    assert Decimal(out["won_provisional_total"]) == Decimal("50000")
    assert out["forecast_basis"] == "rep_weighted_pipeline"
    rep_row = next(
        r for r in out["by_salesperson"]
        if r["salesperson_user_id"] == str(w.user_rep_a1.id)
    )
    assert Decimal(rep_row["gap"]) == Decimal("0")

    out_next = await bob_cockpit(_exec(w), session, fiscal_year=fy + 1)
    assert out_next["attainment_pct"] is None
    assert out_next["coverage_x"] is None


@pytest.mark.asyncio
async def test_quarterly_report_level_selects_and_fx_converts(
    session, seeded_world, actor_for, offering_a, fiscal_april, admin_a
):
    from src.services.fx_rate_service import FxRateService
    from src.services.target_forecast_service import ForecastService

    w = seeded_world
    now = datetime.now(UTC)
    fy = now.year if now.month >= START_MONTH else now.year - 1
    in_q1 = datetime(now.year if now.month >= START_MONTH else now.year - 1, 5, 10, tzinfo=UTC)

    await FxRateService(session, actor_for(admin_a)).refresh()

    tsvc = TargetService(session, actor_for(admin_a))
    await tsvc.upsert_target(
        fiscal_year=fy, service_offering_id=offering_a.id,
        salesperson_user_id=None, target_amount=Decimal("1000000"),
        currency="USD",
    )
    await tsvc.upsert_target(
        fiscal_year=fy, service_offering_id=offering_a.id,
        salesperson_user_id=w.user_rep_a1.id, target_amount=Decimal("400000"),
        currency="USD",
    )
    await _closed_opp(session, actor_for, w, offering_a, tcv="100000",
                      outcome=CloseOutcome.WON, closed_at=in_q1)
    await _closed_opp(session, actor_for, w, offering_a, tcv="92590",
                      outcome=CloseOutcome.WON, closed_at=in_q1, currency="EUR")

    out = await ForecastService(session, _exec(w)).quarterly_report(
        fiscal_year=fy, quarter=1
    )

    assert Decimal(str(out["cumulative"]["target"])) == Decimal("250000")
    won_cum = Decimal(str(out["cumulative"]["won_to_date"]))
    assert Decimal("199000") < won_cum < Decimal("201000")
    assert out["fx_indicative"] is True

@pytest.mark.asyncio
async def test_bob_cockpit_region_axis_buckets_the_region_less(
    session, seeded_world, actor_for, offering_a, fiscal_april, admin_a
):
    w = seeded_world
    now = datetime.now(UTC)
    fy = now.year if now.month >= START_MONTH else now.year - 1
    in_fy = datetime(fy, 5, 10, tzinfo=UTC)

    await _closed_opp(session, actor_for, w, offering_a, tcv="200000",
                      outcome=CloseOutcome.WON, closed_at=in_fy)
    orphan = await _closed_opp(session, actor_for, w, offering_a, tcv="75000",
                               outcome=CloseOutcome.WON, closed_at=in_fy)
    orphan.region_id = None
    await session.flush()

    out = await bob_cockpit(_exec(w), session, fiscal_year=fy)

    unassigned = next(
        r for r in out["by_region"] if r["region_id"] == "unassigned"
    )
    assert unassigned["name"] == "Global (Unassigned)"
    assert Decimal(unassigned["won"]) == Decimal("75000")
    real = next(
        r for r in out["by_region"] if r["region_id"] == str(w.region_a1.id)
    )
    assert Decimal(real["won"]) == Decimal("200000")
    axis_won = sum(Decimal(r["won"]) for r in out["by_region"])
    assert axis_won == Decimal(out["won_to_date_total"])


@pytest.mark.asyncio
async def test_bob_cockpit_axes_window_to_the_fiscal_year(
    session, seeded_world, actor_for, offering_a, fiscal_april, admin_a
):
    w = seeded_world
    now = datetime.now(UTC)
    fy = now.year if now.month >= START_MONTH else now.year - 1
    in_fy = datetime(fy, 5, 10, tzinfo=UTC)
    prior_fy = datetime(fy, 2, 10, tzinfo=UTC)

    await _closed_opp(session, actor_for, w, offering_a, tcv="200000",
                      outcome=CloseOutcome.WON, closed_at=in_fy)
    await _closed_opp(session, actor_for, w, offering_a, tcv="900000",
                      outcome=CloseOutcome.WON, closed_at=prior_fy)
    await OpportunityService(session, actor_for(w.user_rep_a1)).create(
        name=f"NEXTFY-{uuid.uuid4().hex[:6]}", account_id=w.account_a1.id,
        service_offering_id=offering_a.id, region_id=w.region_a1.id,
        tcv_currency="USD", tcv_amount=Decimal("500000"), probability_pct=50,
        has_promise=True,
        expected_close_date=datetime(fy + 1, 6, 15, tzinfo=UTC).date(),
    )

    out = await bob_cockpit(_exec(w), session, fiscal_year=fy)

    row = next(
        r for r in out["by_service_offering"]
        if r["service_offering_id"] == str(offering_a.id)
    )
    region_row = next(
        r for r in out["by_region"] if r["region_id"] == str(w.region_a1.id)
    )
    assert Decimal(row["won"]) == Decimal("200000")
    assert Decimal(region_row["won"]) == Decimal("200000")
    assert Decimal(out["won_to_date_total"]) == Decimal("200000")
    assert Decimal(row["forecast"]) == Decimal("0")
    assert Decimal(region_row["forecast"]) == Decimal("0")

@pytest.mark.asyncio
async def test_bob_cockpit_region_filter_moves_headline_and_table_together(
    session, seeded_world, actor_for, offering_a, fiscal_april, admin_a
):
    w = seeded_world
    now = datetime.now(UTC)
    fy = now.year if now.month >= START_MONTH else now.year - 1
    in_fy = datetime(fy, 5, 10, tzinfo=UTC)

    await _closed_opp(session, actor_for, w, offering_a, tcv="300000",
                      outcome=CloseOutcome.WON, closed_at=in_fy)
    orphan = await _closed_opp(session, actor_for, w, offering_a, tcv="80000",
                               outcome=CloseOutcome.WON, closed_at=in_fy)
    orphan.region_id = None
    await session.flush()

    everything = await bob_cockpit(_exec(w), session, fiscal_year=fy)
    assert Decimal(everything["won_to_date_total"]) == Decimal("380000")

    only_a1 = await bob_cockpit(
        _exec(w), session, fiscal_year=fy, region_id=str(w.region_a1.id)
    )
    assert Decimal(only_a1["won_to_date_total"]) == Decimal("300000")
    assert [r["region_id"] for r in only_a1["by_region"]] == [str(w.region_a1.id)]
    assert Decimal(only_a1["by_region"][0]["won"]) == Decimal("300000")
    off_row = next(
        r for r in only_a1["by_service_offering"]
        if r["service_offering_id"] == str(offering_a.id)
    )
    assert Decimal(off_row["won"]) == Decimal("300000")

    only_none = await bob_cockpit(
        _exec(w), session, fiscal_year=fy, region_id="unassigned"
    )
    assert Decimal(only_none["won_to_date_total"]) == Decimal("80000")
    assert [r["region_id"] for r in only_none["by_region"]] == ["unassigned"]


@pytest.mark.asyncio
async def test_bob_cockpit_region_filter_never_borrows_a_company_target(
    session, seeded_world, actor_for, offering_a, fiscal_april, admin_a
):
    w = seeded_world
    now = datetime.now(UTC)
    fy = now.year if now.month >= START_MONTH else now.year - 1
    in_fy = datetime(fy, 5, 10, tzinfo=UTC)

    await TargetService(session, actor_for(admin_a)).upsert_target(
        fiscal_year=fy, service_offering_id=offering_a.id,
        salesperson_user_id=None, target_amount=Decimal("1000000"),
        currency="USD",
    )
    await _closed_opp(session, actor_for, w, offering_a, tcv="300000",
                      outcome=CloseOutcome.WON, closed_at=in_fy)

    unfiltered = await bob_cockpit(_exec(w), session, fiscal_year=fy)
    assert Decimal(unfiltered["target_total"]) == Decimal("1000000")
    assert unfiltered["attainment_pct"] == pytest.approx(30.0, abs=0.01)

    filtered = await bob_cockpit(
        _exec(w), session, fiscal_year=fy, region_id=str(w.region_a1.id)
    )
    assert Decimal(filtered["won_to_date_total"]) == Decimal("300000")
    assert Decimal(filtered["target_total"]) == Decimal("0")
    assert filtered["attainment_pct"] is None

@pytest.mark.asyncio
async def test_bob_cockpit_month_chart_follows_the_region_filter(
    session, seeded_world, actor_for, offering_a, fiscal_april, admin_a
):
    w = seeded_world
    now = datetime.now(UTC)
    fy = now.year if now.month >= START_MONTH else now.year - 1
    in_fy = datetime(fy, 5, 10, tzinfo=UTC)

    await _closed_opp(session, actor_for, w, offering_a, tcv="300000",
                      outcome=CloseOutcome.WON, closed_at=in_fy)
    orphan = await _closed_opp(session, actor_for, w, offering_a, tcv="80000",
                               outcome=CloseOutcome.WON, closed_at=in_fy)
    orphan.region_id = None
    await session.flush()

    def bars(payload):
        return sum(Decimal(p["won"]) for p in payload["monthly_runrate"])

    for region_id, expected in (
        (None, Decimal("380000")),
        (str(w.region_a1.id), Decimal("300000")),
        ("unassigned", Decimal("80000")),
    ):
        out = await bob_cockpit(
            _exec(w), session, fiscal_year=fy, region_id=region_id,
        )
        assert Decimal(out["won_to_date_total"]) == expected, region_id
        assert bars(out) == expected, f"chart disagrees with headline for {region_id}"

@pytest.mark.asyncio
async def test_bob_cockpit_publishes_the_window_it_computed_over(
    session, seeded_world, actor_for, offering_a, fiscal_april, admin_a
):
    from src.services.revenue_guards import fiscal_year_bounds

    w = seeded_world
    now = datetime.now(UTC)
    fy = now.year if now.month >= START_MONTH else now.year - 1
    in_fy = datetime(fy, 5, 10, tzinfo=UTC)

    counted = await OpportunityService(session, actor_for(w.user_rep_a1)).create(
        name=f"PROMISED-{uuid.uuid4().hex[:6]}", account_id=w.account_a1.id,
        service_offering_id=offering_a.id, region_id=w.region_a1.id,
        tcv_currency="USD", tcv_amount=Decimal("400000"), probability_pct=50,
        has_promise=True, expected_close_date=date(fy, 6, 15),
    )
    unpromised = await OpportunityService(session, actor_for(w.user_rep_a1)).create(
        name=f"NOPROMISE-{uuid.uuid4().hex[:6]}", account_id=w.account_a1.id,
        service_offering_id=offering_a.id, region_id=w.region_a1.id,
        tcv_currency="USD", tcv_amount=Decimal("900000"), probability_pct=50,
        has_promise=False, expected_close_date=date(fy, 6, 15),
    )
    next_fy = await OpportunityService(session, actor_for(w.user_rep_a1)).create(
        name=f"NEXTFY-{uuid.uuid4().hex[:6]}", account_id=w.account_a1.id,
        service_offering_id=offering_a.id, region_id=w.region_a1.id,
        tcv_currency="USD", tcv_amount=Decimal("700000"), probability_pct=50,
        has_promise=True, expected_close_date=date(fy + 1, 6, 15),
    )
    await _closed_opp(session, actor_for, w, offering_a, tcv="250000",
                      outcome=CloseOutcome.WON, closed_at=in_fy)

    out = await bob_cockpit(_exec(w), session, fiscal_year=fy)

    fy_start, fy_end = fiscal_year_bounds(fy, START_MONTH)
    assert out["period_start"] == fy_start.isoformat()
    assert out["period_end"] == fy_end.isoformat()
    assert out["period_end"] > out["period_start"]

    svc = OpportunityService(session, actor_for(w.user_rep_a1))
    rows, _total = await svc.list(
        open_only=True, has_promise=True,
        close_from=date.fromisoformat(out["period_start"]),
        close_to=date.fromisoformat(out["period_end"]),
        limit=200,
    )
    ids = {o.id for o in rows}
    assert counted.id in ids
    assert unpromised.id not in ids
    assert next_fy.id not in ids
