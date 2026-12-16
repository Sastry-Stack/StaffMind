"""Phase 2a follow-ups + Phase 2b shape tests.

These tests prove the **wiring** — that the new classes/routes/handlers
exist with the right contracts. Live execution against Postgres + real
LLM calls is in tests/integration/ (gated by INTEGRATION_DB_URL +
API keys).
"""

from __future__ import annotations

import inspect
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent


# --- P2a-F1 Cost ceiling ----------------------------------------------------

def test_p2a_f1_budget_service_exists_with_check_and_charge() -> None:
    from src.services import agent_budget_service
    src = inspect.getsource(agent_budget_service)
    assert "check_can_spend" in src
    assert "charge" in src
    assert "BudgetExceeded" in src
    assert "with_for_update" in src, (
        "Budget service must use SELECT FOR UPDATE to be concurrency-safe."
    )


def test_p2a_f1_agent_base_wraps_run_with_budget() -> None:
    from src.agents import base
    src = inspect.getsource(base.AgentBase.run)
    assert "AgentBudgetService" in src
    assert "check_can_spend" in src
    assert "charge" in src


def test_p2a_f1_budget_exceeded_is_402() -> None:
    from src.core.exceptions import BudgetExceeded
    assert BudgetExceeded.status_code == 402
    assert BudgetExceeded.code == "BUDGET_EXCEEDED"


# --- P2a-F2 HITL state machine ---------------------------------------------

def test_p2a_f2_decision_service_state_transitions() -> None:
    from src.services import agent_decision_service
    src = inspect.getsource(agent_decision_service.AgentDecisionService)
    assert "approve" in src
    assert "reject" in src
    assert "override" in src
    assert "_OVERRIDE_ROLES" in src, "Override is privileged — must be enforced."


def test_p2a_f2_override_requires_sales_manager_plus() -> None:
    from src.services.agent_decision_service import _DECIDER_ROLES, _OVERRIDE_ROLES
    # Override is a strict subset of decider roles
    assert _OVERRIDE_ROLES <= _DECIDER_ROLES
    # And it does NOT include sales_rep / pre_sales
    assert "sales_rep" not in _OVERRIDE_ROLES
    assert "pre_sales" not in _OVERRIDE_ROLES


# --- P2a-F4 Mudila + F5 stale-stage ---------------------------------------

def test_p2a_f4_pipeline_query_classifies_intent() -> None:
    """P2a-F4 (FR-NLP), post-ADR-009: the pipeline-Q&A capability (the retired
    Mudila brain, now consolidated into Ask StaffMind) still classifies the 3
    intent types, and it is READ-ONLY — a mutation is never executed here;
    real mutations flow through Ask StaffMind's governed engine."""
    from src.services import pipeline_query
    src = inspect.getsource(pipeline_query)
    # Must understand 3 intent types
    for intent in ("query", "mutation", "disambiguation"):
        assert intent in src, f"pipeline_query must handle intent_type={intent!r}"
    # The executor is read-only — no domain mutation from the query layer.
    exec_src = inspect.getsource(pipeline_query.execute_query_plan)
    assert "session.add" not in exec_src and ".commit(" not in exec_src, (
        "pipeline_query.execute_query_plan must be read-only (mutations go "
        "through Ask StaffMind's Action Execution Engine)."
    )


def test_p2a_f5_stale_stage_rationale_agent_is_read_only() -> None:
    from src.agents.agt_07_stale_stage import StaleStageRationaleAgent
    assert StaleStageRationaleAgent.requires_hitl is False, (
        "AGT-07 is a read-only rationale; should not require HITL."
    )
    assert StaleStageRationaleAgent.agent_id == "AGT-07"


# --- P2a-F6 Teams bot + webhook --------------------------------------------

def test_p2a_f6_teams_manifest_exists_and_is_valid_json() -> None:
    import json
    path = REPO / "apps" / "teams-bot" / "manifest.json"
    assert path.exists(), "Teams bot manifest missing"
    data = json.loads(path.read_text())
    assert data["name"]["short"] == "Mudila"
    assert data["manifestVersion"]
    assert isinstance(data["bots"], list) and len(data["bots"]) >= 1


def test_p2a_f6_webhook_router_verifies_shared_secret() -> None:
    from src.routers import webhooks
    src = inspect.getsource(webhooks)
    assert "_verify_shared_secret" in src
    assert "hmac.compare_digest" in src
    assert "GRAPH_TEAMS_BOT_WEBHOOK_SECRET" in src
    assert "GRAPH_MEETING_WEBHOOK_SECRET" in src


# --- P2b-1/2 Transcript pipeline --------------------------------------------

def test_p2b_transcript_service_has_create_pending_and_process() -> None:
    from src.services import transcript_service
    src = inspect.getsource(transcript_service.TranscriptService)
    assert "create_pending" in src
    assert "process" in src
    assert "_chunk" in inspect.getsource(transcript_service)


def test_p2b_transcript_pipeline_calls_llm_for_summary_actions_tags_embed() -> None:
    # ADR-009: the Scribe pipeline is now an explicit governed workflow — the
    # 3 core LLM calls live in the `_scribe_extract` step, the embed in
    # `_run_scribe_workflow`. The FR (≥3 completes + embed) is unchanged.
    from src.services import transcript_service

    svc = transcript_service.TranscriptService
    extract_src = inspect.getsource(svc._scribe_extract)
    assert extract_src.count("client.complete") >= 3, (
        "Transcript pipeline must call LLM at least 3 times (summary + "
        "action-items + tags)."
    )
    assert "client.embed" in inspect.getsource(svc._run_scribe_workflow), (
        "Transcript chunks must be embedded."
    )


def test_RA3_H1_transcript_pipeline_does_not_persist_action_item_rows() -> None:
    """RA3-H1 source-level guard: the Scribe must NOT instantiate
    ActionItem(...) directly — action items land only via
    TranscriptTagService.approve of a TranscriptTag(ACTION_ITEM).

    Inspects the WHOLE TranscriptService class (not just _run_scribe_workflow):
    the workflow now delegates to helpers (_draft_follow_up, _post_meeting, …),
    so an ActionItem(...) added to any helper must also be caught."""
    from src.services import transcript_service

    src = inspect.getsource(transcript_service.TranscriptService)
    assert "ActionItem(" not in src, (
        "RA3-H1 regression: the Scribe must not create ActionItem "
        "rows directly anywhere in TranscriptService (IR-5 violation)."
    )


def test_RA3_L2_embed_failures_are_audited_not_swallowed() -> None:
    from src.services import transcript_service

    src = inspect.getsource(transcript_service.TranscriptService._run_scribe_workflow)
    assert "embed_failures" in src, (
        "RA3-L2 regression: embed errors must be counted/audited, not "
        "silently swallowed (IR-8)."
    )


def test_RA3_L1_teams_meeting_validation_runs_before_secret_check() -> None:
    """RA3-L1 source-level guard: the Graph validationToken handshake echo
    must run BEFORE the credential check.

    Graph sends NO headers on its subscription-validation request, so a
    secret check placed first would reject the handshake and the subscription
    would never be created — silently, because Graph just stops asking.

    The call being guarded was renamed in Phase 10, from the deployment-wide
    `_verify_shared_secret` to the tenant-bound `_verify_tenant_secret`. BOTH
    names are matched here: the ordering property is what matters, not which
    function currently enforces the credential, and a guard that breaks on a
    rename teaches people to delete guards.
    """
    from src.routers import webhooks
    src = inspect.getsource(webhooks.teams_meeting)
    # CALL forms, not docstring mentions.
    candidates = [
        src.find("_verify_tenant_secret("),
        src.find("_verify_shared_secret(x_webhook_secret"),
    ]
    secret_idx = min((i for i in candidates if i != -1), default=-1)
    token_idx = src.find("if body.validationToken:")
    assert token_idx != -1, "validationToken handshake `if` missing"
    assert secret_idx != -1, "credential-check call missing"
    assert token_idx < secret_idx, (
        "RA3-L1 regression: the validationToken handshake must precede the "
        "credential check, or Graph's header-less validation request is "
        "rejected and the subscription is never created."
    )


def test_p2b_chunk_function_handles_empty_and_large_inputs() -> None:
    from src.services.transcript_service import _chunk
    assert _chunk("", max_chars=100) == []
    big = "A" * 5000
    chunks = _chunk(big, max_chars=1000)
    assert all(len(c) <= 1000 for c in chunks)
    assert sum(len(c) for c in chunks) == 5000


# --- P2b-3/4 HITL broadcast + AGT-06/16 ------------------------------------

def test_p2b_transcript_tag_service_has_approve_reject() -> None:
    from src.services import transcript_tag_service
    src = inspect.getsource(transcript_tag_service.TranscriptTagService)
    assert "approve" in src
    assert "reject" in src
    assert "_broadcast" in src, "FR-AN-03 — broadcast on approval missing"


def test_p2b_agt06_creates_action_item_on_tag_approval() -> None:
    """MISSION-002 update: AGT-06 task creation now flows through the Action
    Execution Engine (create_task intent, pre-approved by the human tag
    decision) instead of a direct ActionItem insert. The behavioral proof
    lives in tests/integration/test_action_engine_live.py; this guard pins
    the routing."""
    from src.services import transcript_tag_service
    src = inspect.getsource(transcript_tag_service.TranscriptTagService.approve)
    assert "ActionEngine" in src, (
        "AGT-06 — approving an action_item tag must route through the engine"
    )
    assert 'intent_type="create_task"' in src
    assert "pre_approved_by=self.actor.user_id" in src, (
        "the human tag approval carries the authority (AUTO route)"
    )
    assert "TagType.ACTION_ITEM" in src
    assert "ActionItem(" not in src, (
        "direct domain mutation from the tag service is forbidden (F-01/ADR-003)"
    )


def test_p2b_tag_approve_enforces_iron_rule_4_via_target_service_get() -> None:
    """The approve method must read the target entity through the
    SCOPED service so cross-region targets reject as NotFound."""
    from src.services import transcript_tag_service
    src = inspect.getsource(transcript_tag_service.TranscriptTagService.approve)
    for svc in ("OpportunityService", "AccountService", "ContactService", "LeadService"):
        assert svc in src, f"approve() must verify target via {svc}.get()"


# --- P2b-5 Recording-provider adapters -------------------------------------

def test_p2b_fireflies_adapter_raises_degraded_mode() -> None:
    from src.integrations import fireflies
    src = inspect.getsource(fireflies)
    assert "DegradedMode" in src
    assert "fetch_transcript" in src


def test_p2b_notion_adapter_raises_degraded_mode() -> None:
    from src.integrations import notion
    src = inspect.getsource(notion)
    assert "DegradedMode" in src
    assert "fetch_transcript" in src


def test_p2b_graph_has_fetch_transcript_text() -> None:
    from src.integrations import graph
    src = inspect.getsource(graph)
    assert "fetch_transcript_text" in src


# --- P2-G New mechanical gates ---------------------------------------------

def test_p2g_enforce_guardrails_has_agent_acceptance_check() -> None:
    src = (REPO / "scripts" / "enforce_guardrails.py").read_text(encoding="utf-8")
    assert "check_p2_agent_acceptance_gates" in src


def test_p2g_enforce_guardrails_has_webhook_signing_check() -> None:
    src = (REPO / "scripts" / "enforce_guardrails.py").read_text(encoding="utf-8")
    assert "check_p2_webhook_signature_verification" in src


# --- Routers registered ----------------------------------------------------

def test_main_registers_p2_routers() -> None:
    src = (REPO / "src" / "main.py").read_text(encoding="utf-8")
    for r in ("transcripts_router", "webhooks_router"):
        assert r in src, f"main.py must register {r}"


def test_frontend_registers_ai_pages() -> None:
    app_tsx = (REPO / "frontend" / "src" / "App.tsx").read_text(encoding="utf-8")
    assert "/ai-assistant" in app_tsx
    # /ai-decisions was retired; Approvals is the decisions surface now.
    assert "/approvals" in app_tsx
    assert "AIAssistant" in app_tsx
    assert "Approvals" in app_tsx
