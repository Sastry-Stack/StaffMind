"""Live-Postgres integration tests — MISSION-004 Deal Coach.

Proves the strategist reasons from REAL rows: evidence-cited risks, honest
narrative fallback under the mock LLM, scope-respecting worry ranking, and
the new-high-risk notification (once, not nagging).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select

from src.models.activity_transcript import Activity, ActivityType
from src.models.agent_decision import Notification
from src.services.deal_coach_service import DealCoachService
from src.services.opportunity_service import OpportunityService

pytestmark = pytest.mark.integration


@pytest.fixture
async def offering_a(session, seeded_world):
    from src.models.service_offering import ServiceOffering

    off = ServiceOffering(
        org_id=seeded_world.org_a.id,
        name="Coach",
        code=f"CCH-{uuid.uuid4().hex[:6]}",
    )
    session.add(off)
    await session.flush()
    return off


async def _risky_opp(session, seeded_world, actor_for, offering):
    """A proposing-stage deal that is single-threaded and gone quiet."""
    svc = OpportunityService(session, actor_for(seeded_world.user_rep_a1))
    opp = await svc.create(
        name=f"Risky-{uuid.uuid4().hex[:6]}",
        account_id=seeded_world.account_a1.id,
        service_offering_id=offering.id,
        region_id=seeded_world.region_a1.id,
        tcv_currency="USD",
        tcv_amount=Decimal("250000"),
        expected_close_date=(datetime.now(UTC) - timedelta(days=5)).date(),
    )
    opp.stage = opp.stage.__class__("proposing")
    session.add(
        Activity(
            org_id=seeded_world.org_a.id,
            activity_type=ActivityType.MEETING,
            opportunity_id=opp.id,
            subject="Old touch",
            occurred_at=datetime.now(UTC) - timedelta(days=25),
        )
    )
    await session.flush()
    return opp


@pytest.mark.asyncio
async def test_assess_derives_evidence_cited_risks(
    session, seeded_world, actor_for, offering_a
):
    opp = await _risky_opp(session, seeded_world, actor_for, offering_a)
    coach = DealCoachService(session, actor_for(seeded_world.user_rep_a1))
    a = await coach.assess(opp.id, trigger="on_demand")
    codes = {r["code"] for r in a.risks}
    assert {"gone_quiet", "close_date_past"} <= codes
    assert a.risk_score >= 6  # two high risks minimum
    assert f"opportunity:{opp.id}" in a.evidence_refs
    # Mock LLM → deterministic fallback narrative, never empty, never invented.
    assert a.narrative and "flags" in a.narrative
    for r in a.risks:
        assert r["evidence"] and r["coaching"]["action"]


@pytest.mark.asyncio
async def test_new_high_risk_notifies_owner_once(
    session, seeded_world, actor_for, offering_a
):
    opp = await _risky_opp(session, seeded_world, actor_for, offering_a)
    coach = DealCoachService(session, actor_for(seeded_world.user_rep_a1))
    await coach.assess(opp.id, trigger="meeting_processed")
    count_after_first = len(
        (
            await session.execute(
                select(Notification).where(
                    Notification.recipient_user_id == seeded_world.user_rep_a1.id,
                    Notification.title.like("Deal Coach%"),
                )
            )
        )
        .scalars()
        .all()
    )
    assert count_after_first >= 1
    # Same risks again → no second nag.
    await coach.assess(opp.id, trigger="on_demand")
    count_after_second = len(
        (
            await session.execute(
                select(Notification).where(
                    Notification.recipient_user_id == seeded_world.user_rep_a1.id,
                    Notification.title.like("Deal Coach%"),
                )
            )
        )
        .scalars()
        .all()
    )
    assert count_after_second == count_after_first


@pytest.mark.asyncio
async def test_worry_ranking_respects_scope(
    session, seeded_world, actor_for, offering_a
):
    opp = await _risky_opp(session, seeded_world, actor_for, offering_a)
    coach_rep1 = DealCoachService(session, actor_for(seeded_world.user_rep_a1))
    await coach_rep1.assess(opp.id)
    worries_rep1 = await coach_rep1.worry_ranking()
    assert any(w["opportunity_id"] == str(opp.id) for w in worries_rep1)
    # A REGION-SCOPED actor in another region sees nothing of this deal.
    # # 2026-08-12: reps became cross-region, so `user_rep_a2` can no longer
    # demonstrate the region layer. `user_pre_sales_a2` (the OTHER region) still carries it.
    coach_scoped = DealCoachService(
        session, actor_for(seeded_world.user_pre_sales_a2))
    worries_scoped = await coach_scoped.worry_ranking()
    assert all(w["opportunity_id"] != str(opp.id) for w in worries_scoped)


@pytest.mark.asyncio
async def test_staffmind_deal_assessment_tool_surfaces_coach(
    session, seeded_world, actor_for, offering_a
):
    """One teammate in front, the strategist behind (mission law)."""
    from src.services.ask_staffmind_service import AskStaffMindService

    opp = await _risky_opp(session, seeded_world, actor_for, offering_a)
    staffmind = AskStaffMindService(session, actor_for(seeded_world.user_rep_a1))
    s = await staffmind.create_session()
    rows = await staffmind._run_tool(s, "deal_assessment", {"opportunity_id": str(opp.id)})
    assert rows[0]["label"] == "Deal Coach read"
    # The LABEL is words, not a code (2026-12-09). `:73` above still pins the
    # raw codes, which is the point of keeping `top_risks` machine-readable:
    # the contract is asserted there, the human sentence here.
    assert any(r["label"].startswith("Risk: No contact in 14+ days") for r in rows)
    risk_rows = [r for r in rows if r["label"].startswith("Risk: ")]
    assert risk_rows, "no risk rows to check"
    for r in risk_rows:
        assert "_" not in r["label"], f"raw code reached the user: {r['label']}"
    # And the portfolio question ("which deal worries you most?") answers too.
    ranked = await staffmind._run_tool(s, "deal_assessment", {})
    assert any(r["opportunity_id"] == str(opp.id) for r in ranked)


@pytest.mark.asyncio
async def test_a_coach_citation_opens_the_deal_not_a_dead_link(
    session, seeded_world, actor_for, offering_a
):
    """A citation's id must identify the record its chip OPENS.

    `assessment:` routes to /deals/<id> in the frontend citation table, but the
    tool emitted the DealAssessment ROW id — so every click on a Deal Coach
    citation landed on "Deal not found". There is no assessment page; the useful
    jump was always the deal, which is the convention `worry:` already follows.

    Asserted against the real opportunity id so the pairing cannot drift again.
    """
    from src.services.ask_staffmind_service import AskStaffMindService

    opp = await _risky_opp(session, seeded_world, actor_for, offering_a)
    staffmind = AskStaffMindService(session, actor_for(seeded_world.user_rep_a1))
    s = await staffmind.create_session()

    rows = await staffmind._run_tool(s, "deal_assessment", {"opportunity_id": str(opp.id)})

    cites = [r["cite"] for r in rows if str(r.get("cite", "")).startswith("assessment:")]
    assert cites, "the coach read should cite itself"
    for cite in cites:
        assert cite == f"assessment:{opp.id}", (
            f"{cite} does not identify the deal it links to — /deals/<that id> is a 404"
        )

    # The portfolio ranking has to obey the same rule.
    ranked = await staffmind._run_tool(s, "deal_assessment", {})
    for r in ranked:
        cite = str(r.get("cite", ""))
        if cite.startswith("assessment:"):
            assert cite.split(":", 1)[1] == r.get("opportunity_id"), (
                "the worry row cites an id that is not the deal it names"
            )
