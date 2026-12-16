"""Live-Postgres integration tests — MISSION-006 Revenue Controller.

Proves the controller CONSUMES the Revenue Domain (metrics come from the
existing formulas), reasons with evidence, keeps the snapshot cadence honest
(no baseline → say so), and that StaffMind + Today consume its reviews rather
than recomputing anything.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from src.services.opportunity_service import OpportunityService
from src.services.revenue_controller_service import RevenueControllerService

pytestmark = pytest.mark.integration


@pytest.fixture
async def offering_a(session, seeded_world):
    from src.models.service_offering import ServiceOffering

    off = ServiceOffering(
        org_id=seeded_world.org_a.id, name="RC", code=f"RC-{uuid.uuid4().hex[:6]}"
    )
    session.add(off)
    await session.flush()
    return off


@pytest.fixture
async def concentrated_book(session, seeded_world, actor_for, offering_a):
    """One dominating open deal → concentration_risk must fire."""
    svc = OpportunityService(session, actor_for(seeded_world.user_rep_a1))
    big = await svc.create(
        name=f"Whale-{uuid.uuid4().hex[:6]}",
        account_id=seeded_world.account_a1.id,
        service_offering_id=offering_a.id,
        region_id=seeded_world.region_a1.id,
        tcv_currency="USD",
        tcv_amount=Decimal("900000"),
        probability_pct=50,
        has_promise=True,
    )
    small = await svc.create(
        name=f"Minnow-{uuid.uuid4().hex[:6]}",
        account_id=seeded_world.account_a1.id,
        service_offering_id=offering_a.id,
        region_id=seeded_world.region_a1.id,
        tcv_currency="USD",
        tcv_amount=Decimal("50000"),
        probability_pct=50,
        has_promise=True,
    )
    return big, small


@pytest.mark.asyncio
async def test_review_consumes_domain_and_cites_evidence(
    session, seeded_world, actor_for, concentrated_book
):
    exec_actor = actor_for(seeded_world.user_exec_a)
    rc = RevenueControllerService(session, exec_actor)
    review = await rc.review(fiscal_year=datetime.now(UTC).year, trigger="on_demand")
    # Metrics were consumed from the domain formulas — declared as evidence.
    assert "formula:cumulative_forecast" in review.evidence_refs
    codes = {i["code"] for i in review.insights}
    assert "concentration_risk" in codes
    conc = next(i for i in review.insights if i["code"] == "concentration_risk")
    assert conc["evidence"] and conc["coaching"]["action"]
    # Mock LLM → deterministic executive read, never empty.
    assert review.narrative and "FY" in review.narrative


@pytest.mark.asyncio
async def test_movement_is_honest_without_baseline_then_diffs(
    session, seeded_world, actor_for, concentrated_book
):
    exec_actor = actor_for(seeded_world.user_exec_a)
    rc = RevenueControllerService(session, exec_actor)
    fy = datetime.now(UTC).year
    first = await rc.movement(fiscal_year=fy)
    assert first["baseline"] is False  # one photo is not history — say so
    await rc.snapshot(fiscal_year=fy)
    await rc.snapshot(fiscal_year=fy)  # second photo (test bypasses cadence age gate)
    mv = await rc.movement(fiscal_year=fy)
    assert mv["baseline"] is True
    assert "won_delta" in mv and "evidence_refs" in mv


@pytest.mark.asyncio
async def test_staffmind_and_today_consume_the_controller(
    session, seeded_world, actor_for, concentrated_book
):
    """One revenue brain, many experiences (mission law)."""
    from src.services.ask_staffmind_service import AskStaffMindService
    from src.services.today_service import TodayService

    exec_actor = actor_for(seeded_world.user_exec_a)
    review = await RevenueControllerService(session, exec_actor).review(
        fiscal_year=datetime.now(UTC).year
    )
    # StaffMind surfaces the review with citations to it.
    staffmind = AskStaffMindService(session, exec_actor)
    s = await staffmind.create_session()
    rows = await staffmind._run_tool(s, "revenue_review", {})
    # The narrative is a SNAPSHOT and must say when it was written: StaffMind
    # relayed a 04:45 read saying no target existed, an hour after the targets
    # were created. The label carries its own date now, and a live-metrics row
    # sits beside it so "where do we stand right now" is answered from now.
    assert rows[0]["label"].startswith("Revenue Controller read, written ")
    assert rows[0]["as_at"], "the narrative row must date itself"
    assert rows[0]["detail"].startswith("[Narrative as at "), (
        "the date must ride on the text the model reads, not only the label"
    )
    assert any(r["label"] == "Current position (read just now)" for r in rows), (
        "no live figures accompanied the stored narrative"
    )
    assert rows[0]["cite"] == f"review:{review.id}"
    # Today surfaces high-severity insights to leadership, citing the review.
    queue = await TodayService(session, exec_actor).queue()
    rev_items = [
        i for i in queue["primary"] + queue["more"] if i["type"] == "revenue_insight"
    ]
    if any(i["severity"] == "high" for i in review.insights):
        assert rev_items, "high insights must reach leadership's Today"
        assert f"review:{review.id}" in rev_items[0]["evidence_refs"]
    # A rep's Today carries no org-level revenue items (leadership concern).
    rep_queue = await TodayService(session, actor_for(seeded_world.user_rep_a1)).queue()
    assert all(
        i["type"] != "revenue_insight"
        for i in rep_queue["primary"] + rep_queue["more"]
    )


@pytest.mark.asyncio
async def test_the_weighted_figure_says_which_population_it_covers(
    session, seeded_world, actor_for, concentrated_book
):
    """Two right numbers that contradict each other is still a wrong answer.

    The Controller's `weighted_pipeline` counts open deals that are PROMISED
    and closing inside the fiscal year; `summarize_records` weights every open
    deal. On one local book that is $842,800 against $3,625,900. Asked "what is
    our weighted pipeline?", StaffMind quoted the narrow figure as "across all 15
    open deals" - false, and contradicting its own answer two questions
    earlier. Neither number was wrong; neither said what it counted.
    """
    from src.services.agent_read_tools import AgentReadTools

    tools = AgentReadTools(session, actor_for(seeded_world.user_exec_a))
    rows = await tools._tool_revenue_review({})
    live = next(
        (r for r in rows if "read just now" in (r.get("label") or "")), None
    )
    assert live is not None, "the live position row must be present"
    detail = live["detail"]
    assert "PROMISED" in detail, (
        "the weighted figure must name the population it covers"
    )
    assert "fiscal year" in detail
    # The bare, ambiguous rendering must be gone.
    assert "weighted pipeline " in detail and "narrower than all open deals" in detail
