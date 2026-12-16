"""TodayKpisService — role-driven KPI strip (real Postgres).

Proves: leadership → org scope; rep → own scope (owner-scoped attainment via
the truth brain); target-relative tiles carry a % ONLY for quarter/year;
week/month show booked-in-window flow (no fake %); non-revenue roles get [].
Revenue math is reused from ForecastService — this service owns none.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from src.models.opportunity import CloseOutcome
from src.models.service_offering import ServiceOffering
from src.models.user import User, UserRole
from src.services.opportunity_service import OpportunityService
from src.services.target_forecast_service import TargetService
from src.services.today_kpis_service import TodayKpisService

pytestmark = pytest.mark.asyncio


async def _offering(session, org_id):
    off = ServiceOffering(org_id=org_id, name="K", code=f"K-{uuid.uuid4().hex[:6]}")
    session.add(off)
    await session.flush()
    return off


async def _won(session, actor_for, w, off, *, owner, tcv):
    """A firm-won opp closed now (current FY + quarter)."""
    opp = await OpportunityService(session, actor_for(owner)).create(
        name=f"W-{uuid.uuid4().hex[:6]}", account_id=w.account_a1.id,
        service_offering_id=off.id, region_id=w.region_a1.id,
        tcv_currency="USD", tcv_amount=Decimal(tcv),
    )
    opp.close_outcome = CloseOutcome.WON
    opp.close_outcome_at = datetime.now(UTC)
    await session.flush()
    return opp


async def _open(session, actor_for, w, off, *, owner, tcv, prob):
    opp = await OpportunityService(session, actor_for(owner)).create(
        name=f"O-{uuid.uuid4().hex[:6]}", account_id=w.account_a1.id,
        service_offering_id=off.id, region_id=w.region_a1.id,
        tcv_currency="USD", tcv_amount=Decimal(tcv),
        probability_pct=prob, has_promise=True,
    )
    return opp


def _exec(w):
    from src.services.base import ActorContext
    return ActorContext(org_id=w.org_a.id, user_id=w.user_exec_a.id,
                        role="exec", region_id=w.region_a1.id,
                        is_restricted_partner=False)


async def _seed(session, actor_for, w):
    off = await _offering(session, w.org_a.id)
    fy = datetime.now(UTC).year  # default fiscal start = Jan
    tsvc = TargetService(session, actor_for(w.user_exec_a))
    await tsvc.upsert_target(fiscal_year=fy, service_offering_id=off.id,
                             salesperson_user_id=None, target_amount=Decimal("1000000"),
                             currency="USD")
    await tsvc.upsert_target(fiscal_year=fy, service_offering_id=off.id,
                             salesperson_user_id=w.user_rep_a1.id,
                             target_amount=Decimal("400000"), currency="USD")
    await _won(session, actor_for, w, off, owner=w.user_rep_a1, tcv="250000")
    await _open(session, actor_for, w, off, owner=w.user_rep_a1, tcv="300000", prob=50)
    return off


async def test_leadership_year_has_attainment_gap_coverage(session, seeded_world, actor_for):
    w = seeded_world
    await _seed(session, actor_for, w)
    out = await TodayKpisService(session, _exec(w)).kpis(period="year")
    assert out["scope"] == "org"
    keys = {t["key"] for t in out["tiles"]}
    assert {"attainment", "gap", "weighted_pipeline"} <= keys
    att = next(t for t in out["tiles"] if t["key"] == "attainment")
    # org target 1,000,000 (company level), booked 250,000 → 25%.
    assert att["unit"] == "percent" and abs(att["value"] - 25.0) < 0.01
    assert att["so_what"]  # carries a 'so what'
    # Every tile value must be a JSON number (int/float) — a bare Decimal
    # serializes to a string and breaks the client's .toFixed() (year coverage).
    for t in out["tiles"]:
        assert isinstance(t["value"], (int, float)), (t["key"], type(t["value"]))
        assert not isinstance(t["value"], bool)


async def test_rep_scope_is_own_attainment(session, seeded_world, actor_for):
    w = seeded_world
    await _seed(session, actor_for, w)
    rep = actor_for(w.user_rep_a1)
    out = await TodayKpisService(session, rep).kpis(period="year")
    assert out["scope"] == "self"
    att = next(t for t in out["tiles"] if t["key"] == "attainment")
    # rep target 400,000, own booked 250,000 → 62.5%.
    assert abs(att["value"] - 62.5) < 0.01


async def test_month_is_flow_no_attainment(session, seeded_world, actor_for):
    w = seeded_world
    await _seed(session, actor_for, w)
    out = await TodayKpisService(session, _exec(w)).kpis(period="month")
    keys = {t["key"] for t in out["tiles"]}
    assert "booked" in keys and "weighted_pipeline" in keys
    assert "attainment" not in keys  # no fake % at month grain


async def test_quarter_has_attainment(session, seeded_world, actor_for):
    w = seeded_world
    await _seed(session, actor_for, w)
    out = await TodayKpisService(session, _exec(w)).kpis(period="quarter")
    keys = {t["key"] for t in out["tiles"]}
    assert "attainment" in keys  # quarter target (annual/4 fallback) → % shown


async def test_leadership_has_won_tile(session, seeded_world, actor_for):
    w = seeded_world
    await _seed(session, actor_for, w)
    out = await TodayKpisService(session, _exec(w)).kpis(period="year")
    assert "won" in {t["key"] for t in out["tiles"]}
    assert out.get("drill_to") == "/mission-control"  # drill to deeper analysis


async def test_leadership_year_tiles_carry_day_over_day_deltas(
    session, seeded_world, actor_for
):
    """The vision-doc rule: a KPI carries a 'so what' — a delta vs the last
    snapshot. Two snapshots ⇒ won/gap/pipeline tiles get a signed trend chip."""
    from datetime import timedelta

    from src.models.revenue_review import RevenueSnapshot

    w = seeded_world
    await _seed(session, actor_for, w)
    fy = datetime.now(UTC).year
    now = datetime.now(UTC)
    older = RevenueSnapshot(
        org_id=w.org_a.id, fiscal_year=fy,
        payload={"won_to_date": 100000.0, "weighted_pipeline": 500000.0,
                 "target": 1000000.0, "reporting_currency": "USD", "open_deals": []},
    )
    older.created_at = now - timedelta(days=1)
    newer = RevenueSnapshot(
        org_id=w.org_a.id, fiscal_year=fy,
        payload={"won_to_date": 250000.0, "weighted_pipeline": 450000.0,
                 "target": 1000000.0, "reporting_currency": "USD", "open_deals": []},
    )
    newer.created_at = now
    session.add_all([older, newer])
    await session.flush()

    out = await TodayKpisService(session, _exec(w)).kpis(period="year")
    tiles = {t["key"]: t for t in out["tiles"]}
    # Won rose +150k → up & good.
    assert tiles["won"]["delta"] and tiles["won"]["delta"]["direction"] == "up"
    assert tiles["won"]["delta"]["positive"] is True
    # Pipeline fell -50k → down & bad.
    assert tiles["weighted_pipeline"]["delta"]["direction"] == "down"
    assert tiles["weighted_pipeline"]["delta"]["positive"] is False
    # Gap shrank (won up, target flat) → down but GOOD.
    assert tiles["gap"]["delta"]["direction"] == "down"
    assert tiles["gap"]["delta"]["positive"] is True
    # Attainment always carries a pace delta.
    assert tiles["attainment"]["delta"] is not None


async def test_rep_attainment_has_pace_delta_no_snapshot_delta(
    session, seeded_world, actor_for
):
    """Reps get the pace delta (org snapshots don't apply to a rep) — the
    doc's 'rep uses pace'; no fabricated day-over-day arrow on pipeline."""
    w = seeded_world
    await _seed(session, actor_for, w)
    out = await TodayKpisService(session, actor_for(w.user_rep_a1)).kpis(period="year")
    tiles = {t["key"]: t for t in out["tiles"]}
    assert tiles["attainment"]["delta"] is not None  # pace, no snapshot needed
    assert tiles["weighted_pipeline"].get("delta") is None  # honest absence


async def test_custom_range_is_flow_no_attainment(session, seeded_world, actor_for):
    """period=custom start/end → booked flow in that window (like week/month);
    never a fabricated attainment % (targets are quarter/year only)."""
    from datetime import date, timedelta

    w = seeded_world
    await _seed(session, actor_for, w)
    today = datetime.now(UTC).date()
    out = await TodayKpisService(session, _exec(w)).kpis(
        period="custom", start=today - timedelta(days=30), end=today + timedelta(days=1)
    )
    keys = {t["key"] for t in out["tiles"]}
    assert "booked" in keys and "weighted_pipeline" in keys
    assert "attainment" not in keys
    booked = next(t for t in out["tiles"] if t["key"] == "booked")
    assert booked["value"] == 250000.0  # the won opp closed now → in range

    # `end` is INCLUSIVE: a range ending on today must count today's booking
    # (a prior version used an exclusive bound and silently dropped the end day).
    out_incl = await TodayKpisService(session, _exec(w)).kpis(
        period="custom", start=today - timedelta(days=7), end=today
    )
    booked_incl = next(t for t in out_incl["tiles"] if t["key"] == "booked")
    assert booked_incl["value"] == 250000.0  # today (the end day) is included

    # Invalid ranges fail closed.
    import pytest as _pytest

    from src.core.exceptions import Validation

    with _pytest.raises(Validation):
        await TodayKpisService(session, _exec(w)).kpis(
            period="custom", start=today, end=today
        )
    with _pytest.raises(Validation):
        await TodayKpisService(session, _exec(w)).kpis(period="custom")
    assert date  # silence unused-import lint in minimal envs


async def test_marketing_gets_lead_tiles(session, seeded_world, actor_for):
    w = seeded_world
    mkt = User(org_id=w.org_a.id, email=f"mk-{uuid.uuid4().hex[:6]}@ex.com",
               first_name="M", last_name="L", role=UserRole.MARKETING_LEAD,
               region_id=w.region_a1.id)
    session.add(mkt)
    await session.flush()
    out = await TodayKpisService(session, actor_for(mkt)).kpis(period="month")
    assert out["scope"] == "marketing"
    keys = {t["key"] for t in out["tiles"]}
    assert {"qualified_leads", "new_leads"} <= keys


async def test_delivery_gets_handoff_tile(session, seeded_world, actor_for):
    w = seeded_world
    pmo = User(org_id=w.org_a.id, email=f"pmo-{uuid.uuid4().hex[:6]}@ex.com",
               first_name="P", last_name="M", role=UserRole.DELIVERY_PMO_USER,
               region_id=w.region_a1.id)
    session.add(pmo)
    await session.flush()
    out = await TodayKpisService(session, actor_for(pmo)).kpis(period="quarter")
    assert out["scope"] == "delivery"
    assert "handoffs_pending" in {t["key"] for t in out["tiles"]}


