"""Legacy report endpoints must not disagree with canonical revenue truth.

The canonical read (`cumulative_forecast`) is already fiscal-honest,
FX-converted, level-selected, and firm/provisional-separated. These tests
pin the legacy surfaces to the same laws:

  * leaderboard/dashboard windows use the ORG FISCAL YEAR, not the calendar
    year;
  * win counts/rates are FIRM wins only (H-8 — provisional labeled apart,
    never inside a rate);
  * cross-currency sums CONVERT via FxRateService (never raw-added);
  * BoB-cockpit axis breakdowns LEVEL-SELECT targets (§F.2 — levels
    reconcile, never sum across levels).
"""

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

# With fiscal-year start month = 4 (April) and today in [Apr..Dec], the
# current fiscal year label is the current calendar year; February of the
# SAME calendar year belongs to the PRIOR fiscal year — the discriminator
# that catches calendar-year logic.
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
    in_fy = datetime(now.year, 5, 10, tzinfo=UTC)      # May — current FY
    prior_fy = datetime(now.year, 2, 10, tzinfo=UTC)   # Feb — PRIOR fiscal year

    await _closed_opp(session, actor_for, w, offering_a, tcv="200000",
                      outcome=CloseOutcome.WON, closed_at=in_fy)
    await _closed_opp(session, actor_for, w, offering_a, tcv="50000",
                      outcome=CloseOutcome.WON_PROVISIONAL, closed_at=in_fy)
    await _closed_opp(session, actor_for, w, offering_a, tcv="70000",
                      outcome=CloseOutcome.LOST, closed_at=in_fy)
    # Calendar-year bait: won in Feb of this calendar year = prior FY.
    await _closed_opp(session, actor_for, w, offering_a, tcv="300000",
                      outcome=CloseOutcome.WON, closed_at=prior_fy)

    out = await leaderboard(_exec(w), session)
    row = next(
        r for r in out["leaderboard"] if r["id"] == str(w.user_rep_a1.id)
    )
    # FIRM, in-fiscal-year revenue only — the Feb win belongs to last FY.
    assert Decimal(row["revenue"]) == Decimal("200000")
    # Provisional never inflates the win rate: 1 firm win / (1 won + 1 lost).
    assert row["closed_won_count"] == 1
    assert row["closed_lost_count"] == 1
    assert row["win_rate"] == 50.0
    assert Decimal(row["provisional_revenue"]) == Decimal("50000")


@pytest.mark.asyncio
async def test_leaderboard_accepts_explicit_fiscal_year(
    session, seeded_world, actor_for, offering_a, fiscal_april
):
    """§E — Regional Performance needs to filter the leaderboard by the same
    fiscal year as the BoB cockpit (both feed one FiscalPeriodPicker), so the
    endpoint must accept an explicit `fiscal_year` instead of always using
    "now". Defaults to current FY when omitted (existing behavior, unchanged)."""
    w = seeded_world
    now = datetime.now(UTC)
    in_fy = datetime(now.year, 5, 10, tzinfo=UTC)      # May — current FY
    prior_fy_dt = datetime(now.year, 2, 10, tzinfo=UTC)  # Feb — PRIOR fiscal year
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
    # Only the prior-FY win should count when fiscal_year is explicit.
    assert Decimal(row["revenue"]) == Decimal("300000")


@pytest.mark.asyncio
async def test_dashboard_is_fiscal_firm_and_fx_converted(
    session, seeded_world, actor_for, offering_a, fiscal_april, admin_a
):
    w = seeded_world
    now = datetime.now(UTC)
    in_fy = datetime(now.year, 5, 10, tzinfo=UTC)
    prior_fy = datetime(now.year, 2, 10, tzinfo=UTC)

    # Seed the FX snapshot exactly as the daily beat would (mock in dev —
    # flagged, never silent).
    from src.services.fx_rate_service import FxRateService

    await FxRateService(session, actor_for(admin_a)).refresh()

    # Open pipeline in two currencies: raw addition would understate.
    # Mock table: 1 USD = 0.9259 EUR → 92,590 EUR ≈ 100,000 USD.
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

    # Fiscal window: the Feb win is PRIOR FY — achieved is the May firm win.
    assert Decimal(out["achieved_total"]) == Decimal("200000.00")
    assert Decimal(out["provisional_total"]) == Decimal("50000.00")
    # Firm-only win rate: 1 won / (1 won + 1 lost) — the prior-FY win is
    # still a closed deal, so all-time counts stay; the RATE must not count
    # provisional. (2 firm wins all-time + 1 lost → 66.7)
    assert out["win_rate"] == pytest.approx(66.7, abs=0.1)
    # FX: 100k USD + 92,590 EUR ≈ 200k USD, never a raw 192,590 add.
    assert Decimal("199000") < Decimal(out["pipeline_total"]) < Decimal("201000")
    assert out["is_indicative"] is True  # mock FX rates are never silent


@pytest.mark.asyncio
async def test_bob_cockpit_axes_level_select_and_firm_won(
    session, seeded_world, actor_for, offering_a, fiscal_april, admin_a
):
    """§F.2 on the cockpit's per-offering axis: a company-level target and a
    rep-level target must never ADD; the firm/provisional split holds on the
    axis won buckets."""
    w = seeded_world
    now = datetime.now(UTC)
    fy = now.year if now.month >= START_MONTH else now.year - 1
    in_fy = datetime(fy, 5, 10, tzinfo=UTC)  # May of the FISCAL year, always inside it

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
    # Levels reconcile, never sum: company level (1,000,000) is selected.
    assert Decimal(row["target"]) == Decimal("1000000")
    # Firm/provisional separation on the axis.
    assert Decimal(row["won"]) == Decimal("200000")
    assert Decimal(row["won_provisional"]) == Decimal("50000")


@pytest.mark.asyncio
async def test_bob_cockpit_axes_fx_convert_never_raw_add(
    session, seeded_world, actor_for, offering_a, fiscal_april, admin_a
):
    """C-2 on the cockpit's OWN tables: the per-offering and per-region axes
    must FX-convert into the page currency, never add EUR onto USD raw —
    and each axis must agree with the (already-converted) headline."""
    from src.services.fx_rate_service import FxRateService

    w = seeded_world
    now = datetime.now(UTC)
    fy = now.year if now.month >= START_MONTH else now.year - 1
    in_fy = datetime(fy, 5, 10, tzinfo=UTC)  # May of the FISCAL year, always inside it

    await FxRateService(session, actor_for(admin_a)).refresh()

    # Mock table: 1 USD = 0.9259 EUR → 92,590 EUR ≈ 100,000 USD.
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
    # Raw addition would show 192,590; converted is ≈ 200,000.
    assert Decimal("199000") < Decimal(row["won"]) < Decimal("201000")
    assert Decimal("199000") < Decimal(region_row["won"]) < Decimal("201000")
    # Axis totals must agree with the FX-converted headline.
    assert Decimal(row["won"]) == Decimal(out["won_to_date_total"])
    assert Decimal(region_row["won"]) == Decimal(out["won_to_date_total"])
    # Mock rates are never silent.
    assert out["fx_indicative"] is True


@pytest.mark.asyncio
async def test_bob_cockpit_payload_honesty(
    session, seeded_world, actor_for, offering_a, fiscal_april, admin_a
):
    """The cockpit must serve honestly-named numbers (§I):

      * ``attainment_pct`` — bookings ÷ target, NAMED as attainment;
      * ``coverage_x``      — the REAL §I #8 coverage (pipeline ÷ gap),
                              not discarded;
      * ``won_provisional_total`` — the headline never hides the verbal book;
      * ``by_salesperson[].gap`` — Library-floored, same semantics as every
                              other axis (never a negative surprise);
      * ``forecast_basis``  — the weighted pipeline admits it rides the
                              rep-entered probability, not a calibrated model;
      * no target ⇒ ``attainment_pct`` is null, never 0.0.
    """
    w = seeded_world
    now = datetime.now(UTC)
    fy = now.year if now.month >= START_MONTH else now.year - 1
    in_fy = datetime(fy, 5, 10, tzinfo=UTC)  # May of the FISCAL year, always inside it

    tsvc = TargetService(session, actor_for(admin_a))
    await tsvc.upsert_target(
        fiscal_year=fy, service_offering_id=offering_a.id,
        salesperson_user_id=None, target_amount=Decimal("1000000"),
        currency="USD",
    )
    # Rep target BELOW his wins — his axis gap must floor at 0, not go negative.
    await tsvc.upsert_target(
        fiscal_year=fy, service_offering_id=offering_a.id,
        salesperson_user_id=w.user_rep_a1.id, target_amount=Decimal("100000"),
        currency="USD",
    )
    await _closed_opp(session, actor_for, w, offering_a, tcv="200000",
                      outcome=CloseOutcome.WON, closed_at=in_fy)
    await _closed_opp(session, actor_for, w, offering_a, tcv="50000",
                      outcome=CloseOutcome.WON_PROVISIONAL, closed_at=in_fy)
    # Open promised pipeline: 100k @ 50% → weighted 50,000.
    await OpportunityService(session, actor_for(w.user_rep_a1)).create(
        name=f"PIPE-{uuid.uuid4().hex[:6]}", account_id=w.account_a1.id,
        service_offering_id=offering_a.id, region_id=w.region_a1.id,
        tcv_currency="USD", tcv_amount=Decimal("100000"), probability_pct=50,
        has_promise=True,
        expected_close_date=datetime(fy, 6, 15, tzinfo=UTC).date(),
    )

    out = await bob_cockpit(_exec(w), session, fiscal_year=fy)

    # Attainment named as attainment: 200k / 1M = 20%.
    assert out["attainment_pct"] == pytest.approx(20.0, abs=0.01)
    # REAL coverage (§I #8): weighted pipeline ÷ gap = 50,000 / 800,000.
    assert Decimal(out["coverage_x"]) == Decimal("0.06")
    # The verbal book is a headline number, labeled apart.
    assert Decimal(out["won_provisional_total"]) == Decimal("50000")
    # Weighted pipeline admits its basis.
    assert out["forecast_basis"] == "rep_weighted_pipeline"
    # Library-floored per-rep gap: won 200k vs target 100k → 0, never -100k.
    rep_row = next(
        r for r in out["by_salesperson"]
        if r["salesperson_user_id"] == str(w.user_rep_a1.id)
    )
    assert Decimal(rep_row["gap"]) == Decimal("0")

    # No target set in the NEXT fiscal year ⇒ attainment is an honest null.
    out_next = await bob_cockpit(_exec(w), session, fiscal_year=fy + 1)
    assert out_next["attainment_pct"] is None
    assert out_next["coverage_x"] is None


@pytest.mark.asyncio
async def test_quarterly_report_level_selects_and_fx_converts(
    session, seeded_world, actor_for, offering_a, fiscal_april, admin_a
):
    """§F.2 on the quarterly report: a company-level target and a rep-level
    target must never ADD into the cumulative (the company plan is selected);
    cross-currency won amounts CONVERT, never raw-add."""
    from src.services.fx_rate_service import FxRateService
    from src.services.target_forecast_service import ForecastService

    w = seeded_world
    now = datetime.now(UTC)
    fy = now.year if now.month >= START_MONTH else now.year - 1
    # Q1 of an April-start FY = Apr..Jun; May 10 is inside it.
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

    # Company level selected: cumulative Q1 target = 1M/4, NEVER (1M+400k)/4.
    assert Decimal(str(out["cumulative"]["target"])) == Decimal("250000")
    # FX: 100k USD + 92,590 EUR ≈ 200k — raw addition (192,590) forbidden.
    won_cum = Decimal(str(out["cumulative"]["won_to_date"]))
    assert Decimal("199000") < won_cum < Decimal("201000")
    assert out["fx_indicative"] is True

@pytest.mark.asyncio
async def test_bob_cockpit_region_axis_buckets_the_region_less(
    session, seeded_world, actor_for, offering_a, fiscal_april, admin_a
):
    """A deal with NO region must appear in the region breakdown, not vanish.

    The importer leaves `region_id` NULL deliberately -- a wrong region is
    invisible in a way an empty one is not -- and in production that is the
    normal case, not the edge: 427 of 488 deals. The axis used to `continue`
    past every one of them, so the table showed a tenth of the book with no
    indication, and the rows did not sum to the headline printed above them.
    """
    w = seeded_world
    now = datetime.now(UTC)
    fy = now.year if now.month >= START_MONTH else now.year - 1
    in_fy = datetime(fy, 5, 10, tzinfo=UTC)

    await _closed_opp(session, actor_for, w, offering_a, tcv="200000",
                      outcome=CloseOutcome.WON, closed_at=in_fy)
    # `create` REQUIRES a region, so null the column the way the bulk import
    # does -- this is the shape the rows actually arrive in.
    orphan = await _closed_opp(session, actor_for, w, offering_a, tcv="75000",
                               outcome=CloseOutcome.WON, closed_at=in_fy)
    orphan.region_id = None
    await session.flush()

    out = await bob_cockpit(_exec(w), session, fiscal_year=fy)

    unassigned = next(
        r for r in out["by_region"] if r["region_id"] == "unassigned"
    )
    # Labelled, not blank: "Global" alone reads as a deliberate territory.
    assert unassigned["name"] == "Global (Unassigned)"
    assert Decimal(unassigned["won"]) == Decimal("75000")
    # The real region keeps its own deal -- the bucket absorbs nothing else.
    real = next(
        r for r in out["by_region"] if r["region_id"] == str(w.region_a1.id)
    )
    assert Decimal(real["won"]) == Decimal("200000")
    # The whole point: the axis RECONCILES with the headline above it.
    axis_won = sum(Decimal(r["won"]) for r in out["by_region"])
    assert axis_won == Decimal(out["won_to_date_total"])


@pytest.mark.asyncio
async def test_bob_cockpit_axes_window_to_the_fiscal_year(
    session, seeded_world, actor_for, offering_a, fiscal_april, admin_a
):
    """The axes must honour the fiscal year the headline was computed for.

    `cumulative_forecast` windows on `close_outcome_at`; the two axis
    breakdowns were drained from an UNFILTERED opportunity list, so they
    showed all history while the totals above them showed one year. Switching
    the FY selector moved the headline and left the table exactly where it
    was -- which is how the defect was found.
    """
    w = seeded_world
    now = datetime.now(UTC)
    fy = now.year if now.month >= START_MONTH else now.year - 1
    in_fy = datetime(fy, 5, 10, tzinfo=UTC)     # May -- inside an April FY
    prior_fy = datetime(fy, 2, 10, tzinfo=UTC)  # Feb -- BEFORE April of `fy`

    await _closed_opp(session, actor_for, w, offering_a, tcv="200000",
                      outcome=CloseOutcome.WON, closed_at=in_fy)
    await _closed_opp(session, actor_for, w, offering_a, tcv="900000",
                      outcome=CloseOutcome.WON, closed_at=prior_fy)
    # Open promised deal closing in the NEXT fiscal year -- forecast for a
    # year that is not this one is not this year's forecast.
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
    # The prior-FY win (900k) is OUT of both axes...
    assert Decimal(row["won"]) == Decimal("200000")
    assert Decimal(region_row["won"]) == Decimal("200000")
    # ...and out of the headline too, which is the agreement we wanted.
    assert Decimal(out["won_to_date_total"]) == Decimal("200000")
    # The next-FY open deal contributes nothing to THIS year's forecast.
    assert Decimal(row["forecast"]) == Decimal("0")
    assert Decimal(region_row["forecast"]) == Decimal("0")

@pytest.mark.asyncio
async def test_bob_cockpit_region_filter_moves_headline_and_table_together(
    session, seeded_world, actor_for, offering_a, fiscal_april, admin_a
):
    """Narrowing to a region must narrow the WHOLE page.

    A filter that moved only the tables would leave the headline stating the
    org total above one region's rows -- the same self-contradiction the
    fiscal-year window was fixing, reintroduced by the fix for it.
    """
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

    # Unfiltered: both deals.
    everything = await bob_cockpit(_exec(w), session, fiscal_year=fy)
    assert Decimal(everything["won_to_date_total"]) == Decimal("380000")

    # One real region.
    only_a1 = await bob_cockpit(
        _exec(w), session, fiscal_year=fy, region_id=str(w.region_a1.id)
    )
    assert Decimal(only_a1["won_to_date_total"]) == Decimal("300000")
    assert [r["region_id"] for r in only_a1["by_region"]] == [str(w.region_a1.id)]
    assert Decimal(only_a1["by_region"][0]["won"]) == Decimal("300000")
    # The offering axis is drained from the same filtered population.
    off_row = next(
        r for r in only_a1["by_service_offering"]
        if r["service_offering_id"] == str(offering_a.id)
    )
    assert Decimal(off_row["won"]) == Decimal("300000")

    # The unassigned bucket is SELECTABLE -- it is the majority bucket in prod,
    # and a filter that could not reach it would be a filter that hides $93M.
    only_none = await bob_cockpit(
        _exec(w), session, fiscal_year=fy, region_id="unassigned"
    )
    assert Decimal(only_none["won_to_date_total"]) == Decimal("80000")
    assert [r["region_id"] for r in only_none["by_region"]] == ["unassigned"]


@pytest.mark.asyncio
async def test_bob_cockpit_region_filter_never_borrows_a_company_target(
    session, seeded_world, actor_for, offering_a, fiscal_april, admin_a
):
    """§F.2 one level down: a company plan is not divisible by region.

    Printing the org's whole-year target beside one region's bookings would
    invent an attainment number nobody planned -- the levels-never-sum rule
    failing in the other direction. No region plan means the target is ABSENT
    (attainment null), not zero.
    """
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
    # Bookings are real and still shown; the PLAN is not borrowed.
    assert Decimal(filtered["won_to_date_total"]) == Decimal("300000")
    assert Decimal(filtered["target_total"]) == Decimal("0")
    assert filtered["attainment_pct"] is None  # absent, never 0.0

@pytest.mark.asyncio
async def test_bob_cockpit_month_chart_follows_the_region_filter(
    session, seeded_world, actor_for, offering_a, fiscal_april, admin_a
):
    """The month chart must plot the SAME population the headline counts.

    `booked_revenue_runrate` took only a fiscal year, so a region-filtered page
    drew every bar in the org beneath a headline showing one region -- $1.6M
    stated above $7.5M of bars. One invariant kills the whole class: the bars
    sum to the Won card, under every filter the page offers.
    """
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
    """The cockpit returns the fiscal window its figures were built from.

    Without it the browser would have to re-derive the fiscal year to build a
    drill-through link — exactly the client-side period math rule 5 forbids,
    and it would silently be wrong for every org that does not start in
    January. The window travels WITH the number instead.

    The real contract is the last assertion: feeding the published window back
    into a list query reproduces the very population the headline weighted. If
    that ever stops holding, the card and the list it opens describe different
    sets of deals.
    """
    from src.services.revenue_guards import fiscal_year_bounds

    w = seeded_world
    now = datetime.now(UTC)
    fy = now.year if now.month >= START_MONTH else now.year - 1
    in_fy = datetime(fy, 5, 10, tzinfo=UTC)

    # Promised, open, closing inside the FY -- the forecast population.
    counted = await OpportunityService(session, actor_for(w.user_rep_a1)).create(
        name=f"PROMISED-{uuid.uuid4().hex[:6]}", account_id=w.account_a1.id,
        service_offering_id=offering_a.id, region_id=w.region_a1.id,
        tcv_currency="USD", tcv_amount=Decimal("400000"), probability_pct=50,
        has_promise=True, expected_close_date=date(fy, 6, 15),
    )
    # Open but NOT promised -- must not be in the forecast, so the drill-through
    # must exclude it too, or the list is wider than the number.
    unpromised = await OpportunityService(session, actor_for(w.user_rep_a1)).create(
        name=f"NOPROMISE-{uuid.uuid4().hex[:6]}", account_id=w.account_a1.id,
        service_offering_id=offering_a.id, region_id=w.region_a1.id,
        tcv_currency="USD", tcv_amount=Decimal("900000"), probability_pct=50,
        has_promise=False, expected_close_date=date(fy, 6, 15),
    )
    # Promised but closing in the NEXT fiscal year.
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
    # EXCLUSIVE upper bound -- April-start FY2026 ends at 2027-04-01, not 03-31.
    assert out["period_end"] == fy_end.isoformat()
    assert out["period_end"] > out["period_start"]

    # THE contract: the published window, fed back, is the forecast population.
    svc = OpportunityService(session, actor_for(w.user_rep_a1))
    rows, _total = await svc.list(
        open_only=True, has_promise=True,
        close_from=date.fromisoformat(out["period_start"]),
        close_to=date.fromisoformat(out["period_end"]),
        limit=200,
    )
    ids = {o.id for o in rows}
    assert counted.id in ids
    assert unpromised.id not in ids   # no promise, not in the weighted figure
    assert next_fy.id not in ids      # outside the published window
