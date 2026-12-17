
from __future__ import annotations

import inspect
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent


def test_registry_is_honest_roster() -> None:
    from src.agents.registry import REGISTRY

    deleted = {"AGT-09", "AGT-12", "AGT-Q06", "AGT-OD04"}
    for aid in deleted:
        assert aid not in REGISTRY, (
            f"{aid} returned to the registry without an implementation — "
            "wire a real surface (route/task/trigger) before re-adding."
        )
    for n in (1, 2, 3, 4, 5, 6, 7, 8, 10, 11, 13, 14, 15, 16):
        aid = f"AGT-{n:02d}"
        assert aid in REGISTRY, f"Registry missing {aid}"


def test_registry_live_agents_have_concrete_files_or_embedded() -> None:
    from src.agents.registry import REGISTRY
    agents_dir = REPO / "src" / "agents"
    concrete_ids: set[str] = set()
    for f in agents_dir.glob("*.py"):
        if f.name in ("__init__.py", "base.py", "registry.py"):
            continue
        import re
        src = f.read_text(encoding="utf-8")
        match = re.search(r"agent_id\s*=\s*['\"]([^'\"]+)['\"]", src)
        if match:
            concrete_ids.add(match.group(1))
    for aid, spec in REGISTRY.items():
        if spec.phase in ("4", "5"):
            continue
        if aid in concrete_ids:
            continue
        assert spec.embedded_in_service is not None, (
            f"Live agent {aid} (phase={spec.phase}) has no concrete file "
            f"and no embedded_in_service= annotation."
        )
        assert (REPO / spec.embedded_in_service).exists(), (
            f"Live agent {aid} embedded_in_service={spec.embedded_in_service!r} "
            f"but that file doesn't exist."
        )


def test_agent_base_checks_enablement_before_budget() -> None:
    from src.agents import base
    src = inspect.getsource(base.AgentBase.run)
    enable_idx = src.find("AgentSettingsService")
    budget_idx = src.find("AgentBudgetService")
    assert enable_idx != -1 and budget_idx != -1
    assert enable_idx < budget_idx, (
        "Enablement must be checked BEFORE the budget pre-flight."
    )
    assert "AgentDisabled" in src


def test_agent_base_forces_hitl_when_gate_state_beta() -> None:
    from src.agents import base
    src = inspect.getsource(base.AgentBase.run)
    assert "AgentGateState.BETA" in src
    assert "requires_hitl = True" in src


def test_agent_settings_service_has_role_gates() -> None:
    from src.services import agent_settings_service
    src = inspect.getsource(agent_settings_service)
    assert "_ENABLE_DISABLE_ROLES" in src
    from src.services.agent_settings_service import _ENABLE_DISABLE_ROLES
    assert "sales_rep" not in _ENABLE_DISABLE_ROLES
    assert "pre_sales" not in _ENABLE_DISABLE_ROLES
    assert "exec" in _ENABLE_DISABLE_ROLES


@pytest.mark.parametrize(
    "module_name,class_name,expected_id,expected_hitl",
    [
        ("src.agents.agt_03_mql_scoring", "MqlScoringAgent", "AGT-03", True),
        ("src.agents.agt_08_winloss_mining", "WinLossMiningAgent", "AGT-08", False),
        ("src.agents.agt_13_sentiment", "SentimentAgent", "AGT-13", True),
        ("src.agents.agt_14_shortfall", "ShortfallBriefAgent", "AGT-14", False),
        ("src.agents.agt_15_closed_lost_brief", "ClosedLostBriefAgent", "AGT-15", False),
    ],
)
def test_agent_registry_and_gates_agent_class_contract(module_name, class_name, expected_id, expected_hitl) -> None:
    import importlib
    mod = importlib.import_module(module_name)
    cls = getattr(mod, class_name)
    assert cls.agent_id == expected_id
    assert cls.requires_hitl is expected_hitl
    from src.agents.base import AgentBase
    assert issubclass(cls, AgentBase)


def test_pipeline_query_planner_has_maturity_shapes() -> None:
    from src.services import pipeline_query
    src = inspect.getsource(pipeline_query.execute_query_plan)
    for shape in (
        "opportunities.count_by_stage",
        "opportunities.by_account_name",
        "opportunities.stale_by_region",
        "opportunities.by_owner",
        "leads.recent",
        "leads.stale_no_first_contact",
        "targets.attainment",
    ):
        assert shape in src, f"Mudila planner missing AGT-10 plan shape: {shape}"


def test_cockpit_router_has_all_endpoints() -> None:
    src = (REPO / "src" / "routers" / "agents.py").read_text(encoding="utf-8")
    for endpoint in (
        "/cockpit/settings",
        "/cockpit/enable",
        "/cockpit/thresholds",
        "/cockpit/gate",
        "/cockpit/telemetry",
    ):
        assert endpoint in src, f"Missing cockpit endpoint: {endpoint}"


def test_telemetry_service_uses_org_filter() -> None:
    from src.services import agent_telemetry_service
    src = inspect.getsource(agent_telemetry_service.AgentTelemetryService)
    assert "self.org_id" in src, "Telemetry must filter by org_id (IR-4)"
    assert "_VIEWER_ROLES" in src, "Telemetry must role-gate"


def test_frontend_registers_agent_routes() -> None:
    app = (REPO.parent / "frontend" / "src" / "App.tsx").read_text(encoding="utf-8")
    assert "/ai-agents" in app
    assert "/agent-ops" in app
    assert "AgentOpsAgents" in app or "agent-ops/agents" in app


def test_RA4_H2_agent_base_reasserts_beta_forces_hitl_after_run() -> None:
    from src.agents import base
    src = inspect.getsource(base.AgentBase.run)
    assert src.count("beta_forces_hitl") >= 2, (
        "BETA-forces-HITL must be checked both before AND after _run "
        "(RA4-H2)."
    )


def test_RA4_H3_org_summary_does_not_silently_swallow() -> None:
    from src.services import agent_telemetry_service
    src = inspect.getsource(
        agent_telemetry_service.AgentTelemetryService.org_summary
    )
    assert "continue" not in src or "log.warning" in src
    assert '"error"' in src, (
        "org_summary should emit an `error` field on per-agent failure."
    )


def test_RA4_M1_telemetry_window_days_bounded() -> None:
    from src.services.agent_telemetry_service import AgentTelemetryService
    assert AgentTelemetryService.MAX_WINDOW_DAYS == 365


def test_RA4_M2_no_raw_select_in_agents() -> None:
    import re
    from pathlib import Path
    agents_dir = Path(__file__).resolve().parent.parent / "src" / "agents"
    forbidden = ("Opportunity", "Lead", "Account", "Contact",
                 "GoalAspiration", "GtmTarget", "ActionItem",
                 "Activity", "MeetingTranscript", "TranscriptTag")
    bad: list[str] = []
    for f in agents_dir.glob("*.py"):
        if f.name in ("__init__.py", "base.py", "registry.py"):
            continue
        src = f.read_text(encoding="utf-8")
        for m in forbidden:
            if re.search(rf"\bselect\(\s*{m}\s*[,\s)]", src):
                bad.append(f"{f.name}: select({m})")
    assert not bad, f"RA4-M2 regression: raw-SELECT in agents/: {bad}"


def test_agent_registry_and_gates_schema_defines_agent_settings() -> None:
    mig = REPO / "alembic" / "versions" / "0001_baseline.py"
    assert mig.exists(), "baseline migration missing"
    body = mig.read_text(encoding="utf-8")
    assert "CREATE TABLE public.agent_settings" in body
    assert "agent_gate_state_enum" in body
