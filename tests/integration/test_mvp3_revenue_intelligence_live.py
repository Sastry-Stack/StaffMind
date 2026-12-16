"""MVP-3 — Revenue Intelligence & Forecast Operations, end to end.

The CRO opens StaffMind before the forecast meeting and the platform has
already done the thinking: an evidence-backed executive briefing (summary,
health, top wins/losses, largest risks, forecast intelligence, ranked
recommendations, agenda), what-if scenarios recomputed through the Formula
Library, and revenue memory — all composing the one revenue brain. Reps
are honestly kept out.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from src.core.exceptions import PermissionDenied, Validation
from src.models.service_offering import ServiceOffering
from src.services.opportunity_service import OpportunityService
from src.services.revenue_intelligence_service import RevenueIntelligenceService
from src.services.target_forecast_service import TargetService

pytestmark = pytest.mark.integration

FY = datetime.now(UTC).year


async def _seed_book(session, w, actor_for):
    """A target + one firm win + open pipeline, so the briefing has content."""
    mgr = actor_for(w.user_exec_a)
    off = ServiceOffering(org_id=w.org_a.id, name="RI", code=f"RI-{uuid.uuid4().hex[:6]}")
    session.add(off)
    await session.flush()
    await TargetService(session, mgr).upsert_target(
        fiscal_year=FY, service_offering_id=off.id, salesperson_user_id=None,
        target_amount=Decimal("1000000"), currency="USD",
    )
    osvc = OpportunityService(session, actor_for(w.user_rep_a1))
    win = await osvc.create(
        name=f"Win-{uuid.uuid4().hex[:5]}", account_id=w.account_a1.id,
        service_offering_id=off.id, region_id=w.region_a1.id,
        tcv_currency="USD", tcv_amount=Decimal("400000"),
        expected_close_date=datetime.now(UTC).date(),
    )
    await osvc.close_won(win.id, provisional=True)
    await OpportunityService(session, mgr).close_won(
        win.id, provisional=False, won_exception_reason="customer_paper", evidence_ref="signed PO")
    for i in range(2):
        await osvc.create(
            name=f"Open-{i}-{uuid.uuid4().hex[:4]}", account_id=w.account_a1.id,
            service_offering_id=off.id, region_id=w.region_a1.id,
            tcv_currency="USD", tcv_amount=Decimal("450000"),
            probability_pct=60, has_promise=True,
            expected_close_date=datetime.now(UTC).date(),
        )
    return off


@pytest.mark.asyncio
async def test_executive_briefing_is_composed_and_evidence_backed(
    session, seeded_world, actor_for
):
    w = seeded_world
    await _seed_book(session, w, actor_for)
    ri = RevenueIntelligenceService(session, actor_for(w.user_exec_a))

    b = await ri.briefing(fiscal_year=FY)
    # Every required section present.
    for key in ("executive_summary", "revenue_health", "movement", "top_wins",
                "top_losses", "largest_risks", "largest_opportunities",
                "forecast_intelligence", "recommendations", "leadership_agenda"):
        assert key in b, f"missing briefing section: {key}"
    # Numbers come from the Revenue Domain (consumed, not recomputed): a
    # firm win of 400k against a 1M target.
    assert float(b["revenue_health"]["won_to_date"]) >= 400000
    assert b["revenue_health"]["pace"] in ("behind", "on_track", "ahead")
    # Top win is the 400k deal.
    assert b["top_wins"] and b["top_wins"][0]["tcv"] == "400000.00"
    # Largest opportunities surfaced from open pipeline.
    assert b["largest_opportunities"]
    # Recommendations carry the full contract.
    for r in b["recommendations"]:
        assert "why" in r and "priority" in r and r.get("action")


@pytest.mark.asyncio
async def test_briefing_refresh_recomputes_instead_of_reusing_a_stale_review(
    session, seeded_world, actor_for
):
    """The briefing must be regenerable ON DEMAND.

    Reported live: the panel read "Generated July 27 … data as of July 21" —
    it prefers `latest_review()`, so a six-day-old review's numbers and
    narrative were rendered beside the page's own live KPIs. Nothing in the UI
    could force a recompute. `refresh=True` runs a NEW review, so revenue
    booked after the last one is actually reflected.
    """
    from sqlalchemy import func as sa_func
    from sqlalchemy import select

    from src.models.revenue_review import RevenueReview

    w = seeded_world
    off = await _seed_book(session, w, actor_for)
    ri = RevenueIntelligenceService(session, actor_for(w.user_exec_a))

    async def review_count() -> int:
        return int(
            (
                await session.execute(
                    select(sa_func.count())
                    .select_from(RevenueReview)
                    .where(RevenueReview.org_id == w.org_a.id)
                )
            ).scalar_one()
        )

    first = await ri.briefing(fiscal_year=FY)
    baseline_won = float(first["revenue_health"]["won_to_date"])
    reviews_before = await review_count()

    # Book another firm win AFTER that review was taken.
    osvc = OpportunityService(session, actor_for(w.user_rep_a1))
    extra = await osvc.create(
        name=f"Later-{uuid.uuid4().hex[:5]}", account_id=w.account_a1.id,
        service_offering_id=off.id, region_id=w.region_a1.id,
        tcv_currency="USD", tcv_amount=Decimal("250000"),
        expected_close_date=datetime.now(UTC).date(),
    )
    await osvc.close_won(extra.id, provisional=True)
    await OpportunityService(session, actor_for(w.user_exec_a)).close_won(
        extra.id, provisional=False,
        won_exception_reason="customer_paper", evidence_ref="signed PO 2",
    )

    # Without a refresh the briefing still reuses the earlier review — that is
    # the reported bug, and it is exactly why the button has to exist.
    stale = await ri.briefing(fiscal_year=FY)
    assert float(stale["revenue_health"]["won_to_date"]) == baseline_won
    assert stale["review_as_of"] == first["review_as_of"]
    assert await review_count() == reviews_before, "a plain read must not review"
    assert stale["refreshed"] is False

    # With a refresh the new win IS counted, against a newly persisted review.
    fresh = await ri.briefing(fiscal_year=FY, refresh=True)
    assert float(fresh["revenue_health"]["won_to_date"]) == baseline_won + 250000
    assert await review_count() == reviews_before + 1, "refresh must run a review"
    assert fresh["refreshed"] is True

    # And the response says how fresh it is, so the UI never has to guess.
    # (review_as_of cannot separate the two here: created_at is server_default
    # now(), which in Postgres is the TRANSACTION timestamp, and integration
    # tests share one transaction. In production each request commits its own.)
    assert fresh["review_age_seconds"] is not None
    assert fresh["review_age_seconds"] < 60, "a just-run review must read as new"


@pytest.mark.asyncio
async def test_briefing_reports_the_age_of_the_review_it_used(
    session, seeded_world, actor_for
):
    """review_age_seconds is what lets the UI say "6 days old" honestly rather
    than printing a bare timestamp the reader has to date-subtract themselves.
    """
    from datetime import timedelta

    from src.services.revenue_controller_service import RevenueControllerService

    w = seeded_world
    await _seed_book(session, w, actor_for)
    actor = actor_for(w.user_exec_a)

    review = await RevenueControllerService(session, actor).review(fiscal_year=FY)
    # Backdate it the way the reported screenshot was: six days behind.
    review.created_at = datetime.now(UTC) - timedelta(days=6)
    await session.flush()

    b = await RevenueIntelligenceService(session, actor).briefing(fiscal_year=FY)
    age_days = b["review_age_seconds"] / 86400
    assert 5.9 < age_days < 6.1, f"expected ~6 days, got {age_days}"


@pytest.mark.asyncio
async def test_a_rep_cannot_force_a_briefing_refresh(session, seeded_world, actor_for):
    """Refresh is an LLM-narration call on a leadership surface — the gate must
    hold on the write-ish path too, not only on the read."""
    ri = RevenueIntelligenceService(session, actor_for(seeded_world.user_rep_a1))
    with pytest.raises(PermissionDenied):
        await ri.briefing(fiscal_year=FY, refresh=True)


@pytest.mark.asyncio
async def test_scenarios_recompute_via_formula_library(session, seeded_world, actor_for):
    w = seeded_world
    await _seed_book(session, w, actor_for)
    ri = RevenueIntelligenceService(session, actor_for(w.user_exec_a))

    slip = await ri.scenario(
        scenario={"type": "deal_slips", "deal_weighted": "270000"}, fiscal_year=FY
    )
    assert slip["baseline"]["gap"] == slip["projected"]["gap"]  # slip doesn't change gap
    assert slip["projected"]["coverage"] != slip["baseline"]["coverage"]
    assert "Formula Library" in slip["basis"]

    win = await ri.scenario(
        scenario={"type": "deal_wins", "deal_tcv": "300000", "deal_weighted": "180000"},
        fiscal_year=FY,
    )
    # Winning shrinks the gap.
    assert Decimal(win["projected"]["gap"]) < Decimal(win["baseline"]["gap"])

    # An operational what-if that doesn't map to revenue is refused, not faked.
    with pytest.raises(Validation):
        await ri.scenario(scenario={"type": "approval_speed", "days": 1}, fiscal_year=FY)


@pytest.mark.asyncio
async def test_reps_are_gated_out_of_revenue_intelligence(session, seeded_world, actor_for):
    ri = RevenueIntelligenceService(session, actor_for(seeded_world.user_rep_a1))
    with pytest.raises(PermissionDenied):
        await ri.briefing(fiscal_year=FY)


@pytest.mark.asyncio
async def test_staffmind_revenue_briefing_and_memory_tools(session, seeded_world, actor_for):
    """Ask StaffMind answers from the briefing + revenue memory (leadership),
    and refuses a rep honestly."""
    from src.models.staffmind_session import StaffMindSession
    from src.services.ask_staffmind_service import AskStaffMindService

    w = seeded_world
    await _seed_book(session, w, actor_for)
    # Seed a review so memory has history.
    await RevenueIntelligenceService(session, actor_for(w.user_exec_a)).briefing(fiscal_year=FY)

    exec_staffmind = AskStaffMindService(session, actor_for(w.user_exec_a))
    s = StaffMindSession(org_id=w.org_a.id, user_id=w.user_exec_a.id)
    session.add(s)
    await session.flush()

    brief_rows = await exec_staffmind._run_tool(s, "revenue_briefing", {"fiscal_year": FY})
    assert brief_rows and any("summary" in r["label"].lower() for r in brief_rows)
    assert all(r.get("cite") for r in brief_rows)

    mem_rows = await exec_staffmind._run_tool(s, "revenue_memory", {"fiscal_year": FY})
    assert mem_rows and all(r.get("cite") for r in mem_rows)

    # A rep gets an honest leadership-only row, not data.
    rep_staffmind = AskStaffMindService(session, actor_for(w.user_rep_a1))
    sr = StaffMindSession(org_id=w.org_a.id, user_id=w.user_rep_a1.id)
    session.add(sr)
    await session.flush()
    rep_rows = await rep_staffmind._run_tool(sr, "revenue_briefing", {"fiscal_year": FY})
    assert rep_rows and "leadership" in rep_rows[0]["label"].lower()
