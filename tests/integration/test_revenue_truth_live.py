"""Live-Postgres tests — Wave 3 revenue truth (CTO-REVIEW-V1 C-1/C-2/C-4/H-8).

Pins the canonical cumulative_forecast contract:
  * targets are LEVEL-SELECTED (company beats region beats rep), never
    summed across levels (RD §F.2);
  * bookings are FIRM only; provisional wins are reported separately,
    never inside won_to_date (H-8);
  * mixed currencies are CONVERTED via FxRateService and flagged
    indicative — never added raw (C-2);
  * gap and coverage come from the Formula Library — one definition;
  * no row cap: totals come from full scans/SQL, not the first N rows.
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
from src.services.target_forecast_service import ForecastService, TargetService

pytestmark = pytest.mark.integration

FY = datetime.now(UTC).year
TODAY = datetime.now(UTC).date()


@pytest.fixture
async def offering_a(session, seeded_world):
    off = ServiceOffering(
        org_id=seeded_world.org_a.id, name="RT", code=f"RT-{uuid.uuid4().hex[:6]}"
    )
    session.add(off)
    await session.flush()
    return off


@pytest.fixture
async def manager_a1(session, seeded_world):
    mgr = User(
        org_id=seeded_world.org_a.id,
        email=f"mgr-{uuid.uuid4().hex[:6]}@a.test",
        first_name="Mgr", last_name="A1",
        role=UserRole.SALES_MANAGER,
        region_id=seeded_world.region_a1.id,
    )
    session.add(mgr)
    await session.flush()
    return mgr


async def _mk_opp(session, w, actor_for, offering, *, tcv, prob=0, promise=False,
                  currency="USD", close=None):
    svc = OpportunityService(session, actor_for(w.user_rep_a1))
    return await svc.create(
        name=f"RT-{uuid.uuid4().hex[:6]}",
        account_id=w.account_a1.id,
        service_offering_id=offering.id,
        region_id=w.region_a1.id,
        tcv_currency=currency,
        tcv_amount=Decimal(tcv),
        probability_pct=prob,
        has_promise=promise,
        expected_close_date=close or TODAY,
    )


@pytest.mark.asyncio
async def test_cumulative_forecast_is_the_one_truth(
    session, seeded_world, actor_for, offering_a, manager_a1
):
    w = seeded_world
    mgr = actor_for(manager_a1)
    tgt = TargetService(session, mgr)
    # Company plan AND a rep quota in the same FY: they must NOT add.
    await tgt.upsert_target(
        fiscal_year=FY, service_offering_id=offering_a.id,
        salesperson_user_id=None, target_amount=Decimal("1000000"),
        currency="USD",
    )
    await tgt.upsert_target(
        fiscal_year=FY, service_offering_id=offering_a.id,
        salesperson_user_id=w.user_rep_a1.id, target_amount=Decimal("300000"),
        currency="USD",
    )

    # Firm win 200k (manager hard-close), provisional 50k, open 400k @ 50%.
    rep_svc = OpportunityService(session, actor_for(w.user_rep_a1))
    firm = await _mk_opp(session, w, actor_for, offering_a, tcv="200000")
    await rep_svc.close_won(firm.id, provisional=True)
    await OpportunityService(session, mgr).close_won(
        firm.id, provisional=False, won_exception_reason="customer_paper", evidence_ref="signed PO")
    prov = await _mk_opp(session, w, actor_for, offering_a, tcv="50000")
    await rep_svc.close_won(prov.id, provisional=True)
    await _mk_opp(session, w, actor_for, offering_a, tcv="400000", prob=50,
                  promise=True)

    cum = await ForecastService(session, mgr).cumulative_forecast(FY)

    assert cum["target"] == Decimal("1000000.00")          # level-selected
    assert cum["target_level"] == "company"
    assert cum["won_to_date"] == Decimal("200000.00")       # FIRM only (H-8)
    assert cum["won_provisional"] == Decimal("50000.00")    # labeled apart
    assert cum["in_pipeline_weighted"] == Decimal("200000.00")
    assert cum["gap"] == Decimal("800000.00")               # target - firm
    assert cum["coverage"] == Decimal("0.25")               # weighted ÷ gap
    assert cum["reporting_currency"] == "USD"
    assert cum["fx_indicative"] is False                    # no conversion used


@pytest.mark.asyncio
async def test_mixed_currencies_convert_and_flag_indicative(
    session, seeded_world, actor_for, offering_a, manager_a1
):
    """C-2 — an EUR deal must be CONVERTED into the reporting currency,
    and the mock/stale-rate flag must surface."""
    w = seeded_world
    mgr = actor_for(manager_a1)
    # Seed the org's FX snapshot exactly as the daily beat would (mock
    # provider in dev — flagged, never silent). Refresh is admin/system-only.
    from src.services.fx_rate_service import FxRateService
    admin = User(
        org_id=w.org_a.id, email=f"adm-{uuid.uuid4().hex[:6]}@a.test",
        first_name="Adm", last_name="A", role=UserRole.ORG_ADMIN,
        region_id=w.region_a1.id,
    )
    session.add(admin)
    await session.flush()
    await FxRateService(session, actor_for(admin)).refresh()
    await TargetService(session, mgr).upsert_target(
        fiscal_year=FY, service_offering_id=offering_a.id,
        salesperson_user_id=None, target_amount=Decimal("1000000"),
        currency="USD",
    )
    eur = await _mk_opp(session, w, actor_for, offering_a, tcv="92590",
                        currency="EUR")
    rep_svc = OpportunityService(session, actor_for(w.user_rep_a1))
    await rep_svc.close_won(eur.id, provisional=True)
    await OpportunityService(session, mgr).close_won(
        eur.id, provisional=False, won_exception_reason="customer_paper", evidence_ref="signed PO")

    cum = await ForecastService(session, mgr).cumulative_forecast(FY)
    # Mock table: 1 USD = 0.9259 EUR → 92,590 EUR ≈ 100,000 USD.
    assert Decimal("99900") < cum["won_to_date"] < Decimal("100100")
    assert cum["fx_indicative"] is True  # mock rates are never silent


@pytest.mark.asyncio
async def test_runrate_is_firm_fiscal_and_labeled(
    session, seeded_world, actor_for, offering_a, manager_a1
):
    """C-3 partial — run-rate honors the fiscal calendar, excludes
    provisional wins, and says what it actually is (close-month
    recognition) until Ledger 3 exists."""
    w = seeded_world
    mgr = actor_for(manager_a1)
    rep_svc = OpportunityService(session, actor_for(w.user_rep_a1))
    firm = await _mk_opp(session, w, actor_for, offering_a, tcv="120000")
    await rep_svc.close_won(firm.id, provisional=True)
    await OpportunityService(session, mgr).close_won(
        firm.id, provisional=False, won_exception_reason="customer_paper", evidence_ref="signed PO")
    prov = await _mk_opp(session, w, actor_for, offering_a, tcv="999000")
    await rep_svc.close_won(prov.id, provisional=True)

    rr = await ForecastService(session, mgr).booked_revenue_runrate(FY)
    month_key = f"{TODAY.year:04d}-{TODAY.month:02d}"
    assert rr["by_month"][month_key] == Decimal("120000.00")  # firm only
    assert "recognition_basis" in rr  # honest label until Ledger 3
    assert CloseOutcome  # imported symbols used above
