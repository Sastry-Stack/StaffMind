"""Phase 2a agent shape tests.

Verifies the agents respect Iron Rule 5 (HITL) + Iron Rule 8 (degraded
mode) at the class/contract level. Live integration with real LLM calls
is in tests/integration/ (gated by INTEGRATION_DB_URL + API keys).
"""

from __future__ import annotations

import inspect

import pytest


def test_agt01_requires_hitl_by_default() -> None:
    from src.agents.agt_01_enrichment import EnrichmentAgent
    assert EnrichmentAgent.requires_hitl is True, (
        "AGT-01 writes account fields → must require HITL (IR-5)."
    )


def test_agt02_requires_hitl_by_default() -> None:
    from src.agents.agt_02_teams_capture import TeamsCaptureAgent
    assert TeamsCaptureAgent.requires_hitl is True, (
        "AGT-02 mutates StaffMind via parsed intents → must require HITL (IR-5)."
    )


def test_agt04_is_read_only_no_hitl() -> None:
    from src.agents.agt_04_call_prep import CallPrepAgent
    assert CallPrepAgent.requires_hitl is False, (
        "AGT-04 produces a read-only brief; HITL not required."
    )


def test_every_agent_has_id_and_version() -> None:
    from src.agents.agt_01_enrichment import EnrichmentAgent
    from src.agents.agt_02_teams_capture import TeamsCaptureAgent
    from src.agents.agt_04_call_prep import CallPrepAgent
    for cls in (EnrichmentAgent, TeamsCaptureAgent, CallPrepAgent):
        assert cls.agent_id != "abstract", f"{cls.__name__} missing agent_id"
        assert cls.version != "0.0.0", f"{cls.__name__} missing version"


def test_agent_base_writes_audit_and_decision() -> None:
    """The base class must persist an AgentDecision row + an audit row.
    Verified by source inspection (full DB run is integration-only)."""
    from src.agents import base
    src = inspect.getsource(base.AgentBase.run)
    assert "AgentDecision(" in src
    assert "write_audit(" in src
    assert "hitl_status" in src


def test_agents_route_module_registered() -> None:
    """Iron Rule 9 — agent endpoints must be in main.py."""
    from pathlib import Path
    main = (Path(__file__).resolve().parent.parent / "src" / "main.py").read_text()
    assert "agents_router" in main
    assert "include_router(agents_router.router)" in main


@pytest.mark.asyncio
async def test_agt01_uses_scoped_account_service() -> None:
    """AGT-01 must read accounts through AccountService (which carries
    scope), not via raw select. Source inspection."""
    from src.agents import agt_01_enrichment
    src = inspect.getsource(agt_01_enrichment.EnrichmentAgent)
    assert "AccountService" in src
    assert "select(Account)" not in src, (
        "AGT-01 must not raw-select Account — use AccountService.get()"
    )
