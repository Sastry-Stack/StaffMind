"""MVP-2 — the Opportunity Workspace composed on real Postgres.

One read returns timeline + health + readiness + buying committee +
relationship intelligence + recommendations + memory, composed from the
existing AI organization (no re-derivation, no parallel store).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from src.models.activity_transcript import Activity, ActivityType
from src.models.contact import Contact
from src.models.quote import Quote, QuoteStatus
from src.models.service_offering import ServiceOffering
from src.services.opportunity_service import OpportunityService
from src.services.opportunity_workspace_service import OpportunityWorkspaceService

pytestmark = pytest.mark.integration


@pytest.mark.asyncio
async def test_workspace_composes_all_sections(session, seeded_world, actor_for):
    w = seeded_world
    rep = actor_for(w.user_rep_a1)
    off = ServiceOffering(org_id=w.org_a.id, name="WS", code=f"WS-{uuid.uuid4().hex[:6]}")
    session.add(off)
    await session.flush()

    opp = await OpportunityService(session, rep).create(
        name=f"WS-{uuid.uuid4().hex[:6]}", account_id=w.account_a1.id,
        service_offering_id=off.id, region_id=w.region_a1.id,
        tcv_currency="USD", tcv_amount=Decimal("300000"),
        probability_pct=50, has_promise=True,
    )
    # Two committee members (one decision maker), and a silent one.
    dm = Contact(org_id=w.org_a.id, account_id=w.account_a1.id, first_name="Deb",
                 last_name="Maker", email=f"deb-{uuid.uuid4().hex[:5]}@c.test",
                 is_decision_maker=True)
    inf = Contact(org_id=w.org_a.id, account_id=w.account_a1.id, first_name="Ivy",
                  last_name="Influence", email=f"ivy-{uuid.uuid4().hex[:5]}@c.test",
                  is_influencer=True)
    session.add_all([dm, inf])
    await session.flush()

    now = datetime.now(UTC)
    session.add_all([
        Activity(org_id=w.org_a.id, activity_type=ActivityType.MEETING,
                 subject="Discovery call", occurred_at=now - timedelta(days=2),
                 opportunity_id=opp.id, contact_id=dm.id),
        Activity(org_id=w.org_a.id, activity_type=ActivityType.EMAIL,
                 subject="Old touch", occurred_at=now - timedelta(days=50),
                 opportunity_id=opp.id, contact_id=inf.id),
    ])
    quote = Quote(org_id=w.org_a.id, opportunity_id=opp.id, version=1,
                  status=QuoteStatus.SENT, currency="USD", amount=Decimal("300000"))
    session.add(quote)
    await session.flush()

    ws = await OpportunityWorkspaceService(session, rep).workspace(opp.id)

    # Health: explained, sum of factors == score.
    assert 0 <= ws["health"]["score"] <= 100
    assert ws["health"]["score"] == sum(f["points"] for f in ws["health"]["factors"])
    assert ws["health"]["band"] in ("healthy", "watch", "at_risk")

    # Readiness rungs all present; negotiation ready (a proposal was SENT).
    for rung in ("proposal", "negotiation", "contract_request", "closed_won"):
        assert rung in ws["readiness"]
    assert ws["readiness"]["negotiation"]["ready"] is True
    assert ws["readiness"]["closed_won"]["ready"] is False

    # Buying committee: 2 members; influencer present; honest about personas.
    assert len(ws["buying_committee"]["members"]) == 2
    assert ws["buying_committee"]["personas_present"]["decision_maker"] is True
    assert "champion" in ws["buying_committee"]["not_tracked"]
    # Ivy is silent (50 days).
    assert any(s["name"].startswith("Ivy") for s in ws["buying_committee"]["silent_stakeholders"])

    # Recommendations: a next best action with a source.
    assert ws["recommendations"]["next_best_action"]["action"]
    assert ws["recommendations"]["next_best_action"]["source"] in (
        "deal_coach", "readiness", "cadence"
    )

    # Timeline: merged + chronological (desc), clickable refs.
    tl = ws["timeline"]
    assert len(tl) >= 3  # 2 activities + quote (+ risk assessment)
    ts_list = [e["ts"] for e in tl]
    assert ts_list == sorted(ts_list, reverse=True)
    kinds = {e["kind"] for e in tl}
    assert "proposal" in kinds and "meeting" in kinds
    assert all(e["ref"].get("id") for e in tl)  # every event clickable

    # Memory consolidated.
    assert "meetings" in ws["memory"] and "knowledge_tags" in ws["memory"]


@pytest.mark.asyncio
async def test_workspace_404_for_cross_region_actor(session, seeded_world, actor_for):
    """The workspace inherits Iron-Rule-4 scoping via OpportunityService.get."""
    from src.core.exceptions import NotFound

    w = seeded_world
    off = ServiceOffering(org_id=w.org_a.id, name="WS2", code=f"WS2-{uuid.uuid4().hex[:6]}")
    session.add(off)
    await session.flush()
    opp = await OpportunityService(session, actor_for(w.user_rep_a2)).create(
        name="Region A2 deal", account_id=w.account_a2.id,
        service_offering_id=off.id, region_id=w.region_a2.id, tcv_currency="USD",
    )
    # A REGION-SCOPED actor (pre_sales, A1) cannot see an A2 deal → 404, not a
    # leak. Reps stopped being region-scoped on 2026-08-12, so this now uses the
    # role that still carries the layer.
    with pytest.raises(NotFound):
        await OpportunityWorkspaceService(
            session, actor_for(w.user_pre_sales_a1)).workspace(opp.id)


@pytest.mark.asyncio
async def test_no_timeline_title_leaks_an_internal_code(
    session, seeded_world, actor_for
):
    """The deal History card rendered `send_proposal (executed)` — an engine
    dispatch key and a status enum, printed verbatim (found 2026-08-30).

    Asserted across the WHOLE timeline rather than the intent rows alone,
    because that is what found the second leak: the Deal Coach rows were
    printing their raw trigger (`workspace_open`) in the same card, and a test
    scoped to the reported row would have shipped that one.

    Mirrors `test_no_rendered_value_contains_snake_case` in the audit suite —
    the guard that already works for this exact problem elsewhere.
    """
    from src.models.action_intent import ActionIntent, IntentStatus

    w = seeded_world
    rep = actor_for(w.user_rep_a1)
    off = ServiceOffering(
        org_id=w.org_a.id, name="TL", code=f"TL-{uuid.uuid4().hex[:6]}"
    )
    session.add(off)
    await session.flush()

    opp = await OpportunityService(session, rep).create(
        name=f"TL-{uuid.uuid4().hex[:6]}", account_id=w.account_a1.id,
        service_offering_id=off.id, region_id=w.region_a1.id,
        tcv_currency="USD", tcv_amount=Decimal("120000"),
        probability_pct=40, expected_close_date=(datetime.now(UTC).date()),
    )

    # One intent per registered type, in a NON-terminal and a terminal state —
    # so the status suffix is exercised too, and every label in the map is
    # actually rendered rather than merely present.
    from src.services.action_engine import _REGISTRY

    for i, intent_type in enumerate(sorted(_REGISTRY)):
        session.add(
            ActionIntent(
                org_id=w.org_a.id,
                intent_type=intent_type,
                subject_type="opportunities",
                subject_id=opp.id,
                payload={},
                status=IntentStatus.EXECUTED if i % 2 else IntentStatus.PENDING_APPROVAL,
                actor_kind="agent",
                actor_agent_id="platform",
                on_behalf_of_user_id=w.user_rep_a1.id,
                correlation_id=uuid.uuid4(),
                idempotency_key=f"tl-{intent_type}-{uuid.uuid4().hex}",
            )
        )
    await session.flush()

    ws = await OpportunityWorkspaceService(session, rep).workspace(opp.id)
    offenders = [
        e["title"] for e in ws["timeline"] if "_" in (e.get("title") or "")
    ]
    assert offenders == [], (
        f"timeline titles carrying an internal code: {offenders}"
    )

    titles = " | ".join(e.get("title") or "" for e in ws["timeline"])
    assert "Proposal sent" in titles
    assert "send_proposal" not in titles

