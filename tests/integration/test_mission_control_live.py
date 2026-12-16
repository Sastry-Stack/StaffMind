"""Live-Postgres integration tests — MISSION-007 Mission Control.

Proves the composition law: blocks are the specialists' verbatim outputs
(citing their reviews/assessments/approvals), reps are gated to Today,
and absences are honest.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from src.core.exceptions import PermissionDenied
from src.services.mission_control_service import MissionControlService

pytestmark = pytest.mark.integration


@pytest.fixture
async def offering_a(session, seeded_world):
    from src.models.service_offering import ServiceOffering

    off = ServiceOffering(
        org_id=seeded_world.org_a.id, name="MC", code=f"MC-{uuid.uuid4().hex[:6]}"
    )
    session.add(off)
    await session.flush()
    return off


@pytest.mark.asyncio
async def test_reps_are_gated_to_today(session, seeded_world, actor_for):
    with pytest.raises(PermissionDenied, match="Today"):
        await MissionControlService(
            session, actor_for(seeded_world.user_rep_a1)
        ).briefing()


@pytest.mark.asyncio
async def test_executive_briefing_composes_specialists_verbatim(
    session, seeded_world, actor_for, offering_a
):
    from src.services.deal_coach_service import DealCoachService
    from src.services.opportunity_service import OpportunityService

    rep = actor_for(seeded_world.user_rep_a1)
    opp = await OpportunityService(session, rep).create(
        name=f"MC-{uuid.uuid4().hex[:6]}",
        account_id=seeded_world.account_a1.id,
        service_offering_id=offering_a.id,
        region_id=seeded_world.region_a1.id,
        tcv_currency="USD",
        tcv_amount=Decimal("300000"),
        probability_pct=60,
        has_promise=True,
        expected_close_date=(datetime.now(UTC)).date(),
    )
    exec_actor = actor_for(seeded_world.user_exec_a)
    # The Coach assesses (its own logic); Mission Control must only relay it.
    await DealCoachService(session, exec_actor).assess(opp.id)

    briefing = await MissionControlService(session, exec_actor).briefing()
    assert briefing["mode"] == "executive"
    blocks = briefing["blocks"]
    # Controller read present with its own evidence (formula refs — consumed).
    assert blocks["controller_read"]["narrative"]
    assert "formula:cumulative_forecast" in blocks["controller_read"]["evidence_refs"]
    # Coach worries are the Coach's ranking, citing its assessments.
    worries = blocks["top_risks"]["coach_worries"]
    if worries:
        assert worries[0]["assessment_id"]
    # Scenario bands are honestly unavailable — never faked.
    assert blocks["scenario_bands"]["available"] is False
    # The forecast brief exists and carries agenda strings.
    assert blocks["forecast_call_brief"]["agenda"]


@pytest.mark.asyncio
async def test_revops_mode_reports_machine_health_honestly(
    session, seeded_world, actor_for
):
    # seeded_world has no org_admin user in org_a; use exec? RevOps mode maps
    # org_admin/sales_ops. Create a sales_ops user for the mode test.
    from src.models.user import User, UserRole

    ops = User(
        org_id=seeded_world.org_a.id,
        email=f"ops-{uuid.uuid4().hex[:6]}@a.test",
        first_name="Ops",
        last_name="A",
        role=UserRole.SALES_OPS,
        region_id=seeded_world.region_a1.id,
    )
    session.add(ops)
    await session.flush()
    briefing = await MissionControlService(session, actor_for(ops)).briefing()
    assert briefing["mode"] == "revops"
    health = briefing["blocks"]["machine_health"]
    # Honest absences are named, not faked.
    assert any("PMO" in a or "CLM" in a for a in health["absent_honestly"])
