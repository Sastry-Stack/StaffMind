"""EntityKpisService — slim rates/flow insights that complement the funnel
(real Postgres). Proves rates are exact, period-windowed, region-scoped, and
carry no stage-count tiles (those live in the funnel).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from src.models.lead import Lead, LeadStatus
from src.models.opportunity import CloseOutcome
from src.models.service_offering import ServiceOffering
from src.services.base import ActorContext
from src.services.entity_kpis_service import EntityKpisService
from src.services.opportunity_service import OpportunityService

pytestmark = pytest.mark.asyncio


def _exec(w):
    return ActorContext(org_id=w.org_a.id, user_id=w.user_exec_a.id, role="exec",
                        region_id=w.region_a1.id, is_restricted_partner=False)


async def _offering(session, org_id):
    off = ServiceOffering(org_id=org_id, name="E", code=f"E-{uuid.uuid4().hex[:6]}")
    session.add(off)
    await session.flush()
    return off


async def _opp(session, actor_for, w, off, *, outcome=None):
    opp = await OpportunityService(session, actor_for(w.user_rep_a1)).create(
        name=f"O-{uuid.uuid4().hex[:6]}", account_id=w.account_a1.id,
        service_offering_id=off.id, region_id=w.region_a1.id,
        tcv_currency="USD", tcv_amount=Decimal("100000"),
    )
    if outcome is not None:
        opp.close_outcome = outcome
        opp.close_outcome_at = datetime.now(UTC)
        await session.flush()
    return opp


def _lead(w, status: LeadStatus, *, deleted: bool = False) -> Lead:
    return Lead(org_id=w.org_a.id, region_id=w.region_a1.id, owner_user_id=w.user_rep_a1.id,
                subject=f"L-{uuid.uuid4().hex[:6]}", source_channel="web", status=status,
                is_deleted=deleted)


async def test_opportunity_rates(session, seeded_world, actor_for):
    w = seeded_world
    off = await _offering(session, w.org_a.id)
    await _opp(session, actor_for, w, off, outcome=CloseOutcome.WON)
    await _opp(session, actor_for, w, off, outcome=CloseOutcome.LOST)
    out = await EntityKpisService(session, _exec(w)).opportunities(period="quarter")
    t = {x["key"]: x for x in out["tiles"]}
    # Full set (Today shows all; the List `rates` variant drops open_opps).
    assert set(t) == {"open_opps", "won_period", "win_rate", "closing_soon"}
    assert t["won_period"]["value"] == 1
    assert t["won_period"]["delta"]["direction"] == "up"  # +1 vs prior quarter
    assert t["win_rate"]["value"] == 50.0
    for x in out["tiles"]:
        assert isinstance(x["value"], (int, float)) and not isinstance(x["value"], bool)


async def test_lead_rates(session, seeded_world, actor_for):
    w = seeded_world
    # Terminal leads are SOFT-DELETED in reality (convert_lead /
    # close_without_conversion set is_deleted=True) — seed them that way so the
    # strip's terminal-inclusive counting is actually exercised (a prior version
    # filtered is_deleted=False and reported conversion rate as a flat 0%).
    session.add_all([
        _lead(w, LeadStatus.NEW),
        _lead(w, LeadStatus.CONVERTED, deleted=True),
        _lead(w, LeadStatus.DISQUALIFIED, deleted=True),
    ])
    await session.flush()
    out = await EntityKpisService(session, _exec(w)).leads(period="month")
    t = {x["key"]: x for x in out["tiles"]}
    assert set(t) == {"open_leads", "new_period", "qualified_leads", "conversion_rate"}
    assert t["new_period"]["value"] == 3  # all created this month (incl. terminal)
    assert t["open_leads"]["value"] == 1  # NEW only (terminal excluded from "open")
    assert t["conversion_rate"]["value"] == 50.0  # 1 converted of 2 decided (soft-deleted!)


async def test_custom_range_window(session, seeded_world, actor_for):
    """period=custom → [start,end) window; the prior window is the preceding
    equal-length span (drives the delta)."""
    from datetime import date as _date

    w = seeded_world
    off = await _offering(session, w.org_a.id)
    await _opp(session, actor_for, w, off, outcome=CloseOutcome.WON)  # closed now
    today = datetime.now(UTC).date()
    out = await EntityKpisService(session, _exec(w)).opportunities(
        period="custom", start=today - timedelta(days=7), end=today + timedelta(days=1)
    )
    t = {x["key"]: x for x in out["tiles"]}
    assert t["won_period"]["value"] == 1
    assert t["won_period"]["delta"]["direction"] == "up"  # prior 8-day span had 0
    # A range in the far past excludes it.
    out2 = await EntityKpisService(session, _exec(w)).opportunities(
        period="custom", start=_date(2020, 1, 1), end=_date(2020, 2, 1)
    )
    assert {x["key"]: x for x in out2["tiles"]}["won_period"]["value"] == 0


async def test_window_filters_and_region_scope(session, seeded_world, actor_for):
    w = seeded_world
    off = await _offering(session, w.org_a.id)
    await _opp(session, actor_for, w, off, outcome=CloseOutcome.WON)  # now
    old = await _opp(session, actor_for, w, off)
    old.close_outcome = CloseOutcome.WON
    old.close_outcome_at = datetime.now(UTC) - timedelta(days=400)  # last FY
    await session.flush()
    y = await EntityKpisService(session, _exec(w)).opportunities(period="year")
    assert {x["key"]: x for x in y["tiles"]}["won_period"]["value"] == 1  # old excluded

    # A rep in region A2 sees none of region A1's rows.
    r2 = await EntityKpisService(session, actor_for(w.user_pre_sales_a2)).opportunities(period="year")
    assert {x["key"]: x for x in r2["tiles"]}["won_period"]["value"] == 0
