"""Live-Postgres: the strangler. The old "Enrich with AI" flow is refused while
the org's research switch is on, and keeps working unchanged while it is off."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from src.core.exceptions import Conflict
from src.models.agent_decision import AgentDecision
from src.routers.agents import EnrichRequest, enrich
from src.services.org_settings_service import OrgSettingsService

# The research ENGINE, driven by Services actors; see the fixture for why.
pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("research_open_to_services")]


async def _switch(session, actor, on: bool) -> None:
    await OrgSettingsService(session, actor).update_settings({"research_enabled": on})


async def test_enrich_is_refused_when_research_is_on(session, seeded_world, actor_for):
    w = seeded_world
    actor = actor_for(w.user_exec_a)
    await _switch(session, actor, True)

    with pytest.raises(Conflict) as excinfo:
        await enrich(actor, session, EnrichRequest(account_id=w.account_a1.id))

    assert excinfo.value.message == "Research runs through the brief now; open the account's Brief."
    decisions = (
        await session.execute(
            select(AgentDecision).where(AgentDecision.linked_entity_id == w.account_a1.id)
        )
    ).scalars().all()
    assert decisions == []


async def test_enrich_still_runs_when_research_is_off(
    session, seeded_world, actor_for, monkeypatch
):
    from src.agents.agt_01_enrichment import EnrichmentAgent
    from src.agents.base import AgentResult

    w = seeded_world
    actor = actor_for(w.user_exec_a)
    await _switch(session, actor, False)

    calls: list[dict] = []
    decision_id = uuid.uuid4()

    async def _fake_run(self, **kwargs):
        calls.append(kwargs)
        return AgentResult(
            output={"industry": "Logistics"},
            decision_id=decision_id,
            hitl_required=True,
            confidence=0.0,
            rationale="stub",
        )

    monkeypatch.setattr(EnrichmentAgent, "run", _fake_run)

    response = await enrich(actor, session, EnrichRequest(account_id=w.account_a1.id))

    assert calls == [
        {
            "account_id": w.account_a1.id,
            "linked_entity_type": "accounts",
            "linked_entity_id": w.account_a1.id,
        }
    ]
    assert response.decision_id == decision_id
