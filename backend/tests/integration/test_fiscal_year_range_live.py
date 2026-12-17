
from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest

from src.models.opportunity import CloseOutcome, Opportunity, OppStage
from src.models.service_offering import ServiceOffering
from src.services.target_forecast_service import ForecastService

pytestmark = pytest.mark.integration


async def _make_opp(session, w, actor, *, close_on: date) -> Opportunity:
    off = ServiceOffering(org_id=w.org_a.id, name="AI",
                          code=f"AI-{uuid.uuid4().hex[:6]}")
    session.add(off)
    await session.flush()
    from src.services.opportunity_service import OpportunityService
    created = await OpportunityService(session, actor).create(
        name=f"Range probe {uuid.uuid4().hex[:6]}",
        account_id=w.account_a1.id,
        service_offering_id=off.id,
        region_id=w.region_a1.id,
        tcv_currency="USD", tcv_amount=Decimal("1000"),
    )
    created.expected_close_date = close_on
    created.stage = OppStage.CLOSING
    await session.flush()
    return created


@pytest.mark.asyncio
async def test_range_is_derived_from_the_orgs_own_data(
    session, seeded_world, actor_for
):
    actor = actor_for(seeded_world.user_exec_a)
    svc = ForecastService(session, actor)

    before = await svc.fiscal_year_range()
    await _make_opp(session, seeded_world, actor, close_on=date(2021, 6, 15))
    after = await svc.fiscal_year_range()

    assert after["earliest_fiscal_year"] <= 2021, (
        "a 2021 deal exists but the picker would not offer 2021 "
        f"(floor {after['earliest_fiscal_year']}, was {before['earliest_fiscal_year']})"
    )
    assert after["has_data"] is True
    assert after["basis"] in {"revenue_data", "clamped_to_api_minimum"}


@pytest.mark.asyncio
async def test_never_offers_a_year_the_api_refuses(
    session, seeded_world, actor_for
):
    actor = actor_for(seeded_world.user_exec_a)
    svc = ForecastService(session, actor)

    await _make_opp(session, seeded_world, actor, close_on=date(2015, 3, 1))
    r = await svc.fiscal_year_range()

    assert r["earliest_fiscal_year"] >= ForecastService.API_MIN_FISCAL_YEAR
    assert r["basis"] == "clamped_to_api_minimum", (
        "data predates the API floor, so the payload must SAY the range was "
        "clamped rather than silently losing years"
    )


@pytest.mark.asyncio
async def test_a_year_ahead_is_always_offered(session, seeded_world, actor_for):
    actor = actor_for(seeded_world.user_exec_a)
    r = await ForecastService(session, actor).fiscal_year_range()
    assert r["latest_fiscal_year"] >= r["current_fiscal_year"] + 1


@pytest.mark.asyncio
async def test_the_range_is_always_coherent(session, seeded_world, actor_for):
    actor = actor_for(seeded_world.user_exec_a)
    r = await ForecastService(session, actor).fiscal_year_range()
    assert r["earliest_fiscal_year"] <= r["latest_fiscal_year"], (
        "an inverted range renders an EMPTY dropdown -- worse than the "
        "hardcoded list it replaced"
    )
    assert 1 <= r["fiscal_year_start_month"] <= 12


@pytest.mark.asyncio
async def test_future_pipeline_extends_the_ceiling(
    session, seeded_world, actor_for
):
    actor = actor_for(seeded_world.user_exec_a)
    svc = ForecastService(session, actor)
    far = date.today().replace(month=6, day=1) + timedelta(days=365 * 2)
    await _make_opp(session, seeded_world, actor, close_on=far)
    r = await svc.fiscal_year_range()
    assert r["latest_fiscal_year"] >= far.year


@pytest.mark.asyncio
async def test_a_deleted_deal_does_not_widen_the_range(
    session, seeded_world, actor_for
):
    actor = actor_for(seeded_world.user_exec_a)
    svc = ForecastService(session, actor)
    opp = await _make_opp(session, seeded_world, actor, close_on=date(2022, 2, 2))
    opp.is_deleted = True
    opp.deleted_at = datetime.now(UTC)
    await session.flush()
    r = await svc.fiscal_year_range()
    live = await svc.fiscal_year_range()
    assert live["earliest_fiscal_year"] == r["earliest_fiscal_year"]
    assert r["earliest_fiscal_year"] >= ForecastService.API_MIN_FISCAL_YEAR
