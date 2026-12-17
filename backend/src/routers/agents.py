
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from src.agents.agt_01_enrichment import EnrichmentAgent
from src.agents.agt_02_teams_capture import TeamsCaptureAgent
from src.agents.agt_04_call_prep import CallPrepAgent
from src.core.deps import CurrentActor, DbSession
from src.core.division import research_open
from src.core.exceptions import Conflict
from src.services.agent_budget_service import AgentBudgetService
from src.services.agent_decision_service import AgentDecisionService
from src.services.org_settings_service import OrgSettingsService

router = APIRouter(prefix="/api/v1/agents", tags=["agents"])


@router.get("/budget")
async def budget_status(actor: CurrentActor, session: DbSession) -> dict[str, str]:
    return await AgentBudgetService(session, actor).status()


class DecisionRead(BaseModel):
    id: uuid.UUID
    agent_id: str
    agent_version: str
    triggered_by: str
    output: dict[str, Any]
    confidence: float
    rationale: str | None
    latency_ms: int
    llm_provider: str
    llm_cost_usd: str | None
    hitl_status: str
    linked_entity_type: str | None
    linked_entity_id: uuid.UUID | None
    created_at: datetime
    delegated_approval_request_id: uuid.UUID | None = None


class DecisionList(BaseModel):
    items: list[DecisionRead]
    total: int


class ApprovePayload(BaseModel):
    applied_output: dict[str, Any] | None = None


class RejectPayload(BaseModel):
    reason: str | None = Field(default=None, max_length=2000)


class OverridePayload(BaseModel):
    new_output: dict[str, Any]


def _to_decision_read(
    d: Any, *, delegated_approval_request_id: uuid.UUID | None = None
) -> DecisionRead:
    return DecisionRead(
        delegated_approval_request_id=delegated_approval_request_id,
        id=d.id,
        agent_id=d.agent_id,
        agent_version=d.agent_version,
        triggered_by=d.triggered_by,
        output=d.output if isinstance(d.output, dict) else {"value": d.output},
        confidence=float(d.confidence),
        rationale=d.rationale,
        latency_ms=d.latency_ms,
        llm_provider=d.llm_provider,
        llm_cost_usd=str(d.llm_cost_usd) if d.llm_cost_usd is not None else None,
        hitl_status=d.hitl_status.value,
        linked_entity_type=d.linked_entity_type,
        linked_entity_id=d.linked_entity_id,
        created_at=d.created_at,
    )


async def _delegation_map(
    session: Any, org_id: uuid.UUID, decision_ids: list[uuid.UUID]
) -> dict[uuid.UUID, uuid.UUID]:
    if not decision_ids:
        return {}
    from sqlalchemy import select as _select

    from src.models.action_intent import ActionIntent, IntentStatus

    rows = (
        await session.execute(
            _select(ActionIntent.agent_decision_id, ActionIntent.approval_request_id)
            .where(ActionIntent.org_id == org_id)
            .where(ActionIntent.agent_decision_id.in_(decision_ids))
            .where(
                ActionIntent.status.in_(
                    (IntentStatus.PENDING_APPROVAL, IntentStatus.APPROVED)
                )
            )
        )
    ).all()
    return {d: a for d, a in rows if d is not None and a is not None}


@router.get("/decisions/pending", response_model=DecisionList)
async def list_pending_decisions(
    actor: CurrentActor,
    session: DbSession,
    agent_id: str | None = None,
    entity_type: str | None = None,
) -> DecisionList:
    svc = AgentDecisionService(session, actor)
    items, total = await svc.list_pending(agent_id=agent_id, entity_type=entity_type)
    delegated = await _delegation_map(session, actor.org_id, [d.id for d in items])
    return DecisionList(
        items=[
            _to_decision_read(
                d, delegated_approval_request_id=delegated.get(d.id)
            )
            for d in items
        ],
        total=total,
    )


@router.get("/decisions/latest", response_model=DecisionRead | None)
async def latest_decision_for_entity(
    actor: CurrentActor,
    session: DbSession,
    agent_id: str,
    entity_type: str,
    entity_id: uuid.UUID,
) -> DecisionRead | None:
    svc = AgentDecisionService(session, actor)
    d = await svc.latest_for_entity(
        agent_id=agent_id, entity_type=entity_type, entity_id=entity_id,
    )
    return _to_decision_read(d) if d else None


@router.get("/decisions/history", response_model=list[DecisionRead])
async def decision_history_for_entity(
    actor: CurrentActor,
    session: DbSession,
    agent_id: str,
    entity_type: str,
    entity_id: uuid.UUID,
    limit: int = 10,
) -> list[DecisionRead]:
    svc = AgentDecisionService(session, actor)
    rows = await svc.history_for_entity(
        agent_id=agent_id, entity_type=entity_type, entity_id=entity_id, limit=limit,
    )
    return [_to_decision_read(d) for d in rows]


@router.get("/decisions/{decision_id}", response_model=DecisionRead)
async def get_decision(
    actor: CurrentActor, session: DbSession, decision_id: uuid.UUID
) -> DecisionRead:
    svc = AgentDecisionService(session, actor)
    return _to_decision_read(await svc.get(decision_id))


@router.post("/decisions/{decision_id}/approve", response_model=DecisionRead)
async def approve_decision(
    actor: CurrentActor,
    session: DbSession,
    decision_id: uuid.UUID,
    body: ApprovePayload | None = None,
) -> DecisionRead:
    svc = AgentDecisionService(session, actor)
    d = await svc.approve(
        decision_id,
        applied_output=body.applied_output if body else None,
    )
    return _to_decision_read(d)


@router.post("/decisions/{decision_id}/reject", response_model=DecisionRead)
async def reject_decision(
    actor: CurrentActor,
    session: DbSession,
    decision_id: uuid.UUID,
    body: RejectPayload | None = None,
) -> DecisionRead:
    svc = AgentDecisionService(session, actor)
    d = await svc.reject(
        decision_id,
        reason=body.reason if body else None,
    )
    return _to_decision_read(d)


@router.post("/decisions/{decision_id}/override", response_model=DecisionRead)
async def override_decision(
    actor: CurrentActor,
    session: DbSession,
    decision_id: uuid.UUID,
    body: OverridePayload,
) -> DecisionRead:
    svc = AgentDecisionService(session, actor)
    d = await svc.override(decision_id, new_output=body.new_output)
    return _to_decision_read(d)


class AgentResponse(BaseModel):
    decision_id: uuid.UUID
    output: dict[str, Any]
    confidence: float
    rationale: str | None
    hitl_required: bool


class EnrichRequest(BaseModel):
    account_id: uuid.UUID


@router.post("/enrich", response_model=AgentResponse)
async def enrich(actor: CurrentActor, session: DbSession, body: EnrichRequest) -> AgentResponse:
    settings = await OrgSettingsService(session, actor).get_settings()
    if settings.research_enabled and research_open(actor.access_policy.division):
        raise Conflict("Research runs through the brief now; open the account's Brief.")
    agent = EnrichmentAgent(session, actor)
    result = await agent.run(
        account_id=body.account_id,
        linked_entity_type="accounts",
        linked_entity_id=body.account_id,
    )
    return _to_agent_response(result)


class TeamsCaptureRequest(BaseModel):
    user_text: str = Field(..., min_length=1, max_length=5000)
    teams_user_id: str | None = None
    teams_channel_id: str | None = None


@router.post("/teams-capture", response_model=AgentResponse)
async def teams_capture(
    actor: CurrentActor, session: DbSession, body: TeamsCaptureRequest
) -> AgentResponse:
    agent = TeamsCaptureAgent(session, actor)
    result = await agent.run(**body.model_dump())
    return _to_agent_response(result)


class CallPrepRequest(BaseModel):
    opportunity_id: uuid.UUID


@router.post("/call-prep", response_model=AgentResponse)
async def call_prep(actor: CurrentActor, session: DbSession, body: CallPrepRequest) -> AgentResponse:
    agent = CallPrepAgent(session, actor)
    result = await agent.run(
        opportunity_id=body.opportunity_id,
        linked_entity_type="opportunities",
        linked_entity_id=body.opportunity_id,
    )
    return _to_agent_response(result)


class MudilaAskRequest(BaseModel):
    user_text: str = Field(..., min_length=1, max_length=2000)


@router.post("/ask-mudila", response_model=AgentResponse)
async def ask_mudila(
    actor: CurrentActor, session: DbSession, body: MudilaAskRequest
) -> AgentResponse:
    from src.services.ask_staffmind_service import AskStaffMindService

    svc = AskStaffMindService(session, actor)
    s = await svc.create_session()
    msg = await svc.turn(s.id, user_text=body.user_text)
    return AgentResponse(
        decision_id=msg.id,
        output={
            "reply_to_user": msg.content,
            "citations": list(msg.citations or []),
            "proposed_action": msg.proposed_action,
        },
        confidence=0.0,
        rationale=(msg.tool_trace or {}).get("mode"),
        hitl_required=msg.proposed_action is not None,
    )


_CONFIDENCE_KEYS = ("confidence", "confidence_self_assessment")


def _to_agent_response(result: Any) -> AgentResponse:
    output = result.output if isinstance(result.output, dict) else {"value": result.output}
    output = {k: v for k, v in output.items() if k not in _CONFIDENCE_KEYS}
    return AgentResponse(
        decision_id=result.decision_id,
        output=output,
        confidence=0.0,
        rationale=result.rationale,
        hitl_required=result.hitl_required,
    )


class MqlScoreRequest(BaseModel):
    lead_id: uuid.UUID


@router.post("/score-mql", response_model=AgentResponse)
async def score_mql(
    actor: CurrentActor, session: DbSession, body: MqlScoreRequest
) -> AgentResponse:
    from src.agents.agt_03_mql_scoring import MqlScoringAgent
    agent = MqlScoringAgent(session, actor)
    return _to_agent_response(await agent.run(
        lead_id=body.lead_id,
        linked_entity_type="leads", linked_entity_id=body.lead_id,
    ))


class WinLossRequest(BaseModel):
    window_days: int = Field(default=90, ge=1, le=365)


@router.post("/winloss-mining", response_model=AgentResponse)
async def winloss_mining(
    actor: CurrentActor, session: DbSession, body: WinLossRequest
) -> AgentResponse:
    from src.agents.agt_08_winloss_mining import WinLossMiningAgent
    agent = WinLossMiningAgent(session, actor)
    return _to_agent_response(await agent.run(
        window_days=body.window_days,
        linked_entity_type="organizations",
        linked_entity_id=actor.org_id,
    ))


class SentimentRequest(BaseModel):
    opportunity_id: uuid.UUID


@router.post("/sentiment", response_model=AgentResponse)
async def sentiment(
    actor: CurrentActor, session: DbSession, body: SentimentRequest
) -> AgentResponse:
    from src.agents.agt_13_sentiment import SentimentAgent
    agent = SentimentAgent(session, actor)
    return _to_agent_response(await agent.run(
        opportunity_id=body.opportunity_id,
        linked_entity_type="opportunities",
        linked_entity_id=body.opportunity_id,
    ))


class ShortfallRequest(BaseModel):
    fiscal_year: int = Field(..., ge=2020, le=2099)
    quarter: int = Field(..., ge=1, le=4)


@router.post("/shortfall-brief", response_model=AgentResponse)
async def shortfall_brief(
    actor: CurrentActor, session: DbSession, body: ShortfallRequest
) -> AgentResponse:
    from src.agents.agt_14_shortfall import ShortfallBriefAgent
    agent = ShortfallBriefAgent(session, actor)
    return _to_agent_response(await agent.run(
        fiscal_year=body.fiscal_year, quarter=body.quarter,
        linked_entity_type="organizations",
        linked_entity_id=actor.org_id,
    ))


@router.get("/shortfall-brief/pdf")
async def shortfall_brief_pdf(
    actor: CurrentActor,
    session: DbSession,
    fiscal_year: int = Query(..., ge=2020, le=2099),
    quarter: int = Query(..., ge=1, le=4),
) -> StreamingResponse:
    import io

    from sqlalchemy import select

    from src.core.exceptions import NotFound
    from src.models.organization import Organization
    from src.services.shortfall_brief_pdf import (
        render_shortfall_brief_pdf,
        shortfall_brief_pdf_filename,
    )

    dec = await AgentDecisionService(session, actor).latest_for_entity(
        agent_id="AGT-14", entity_type="organizations", entity_id=actor.org_id,
    )
    brief_markdown = dec.output.get("brief_markdown") if dec else None
    if not brief_markdown:
        raise NotFound("No shortfall brief has been generated yet.")

    org = (
        await session.execute(
            select(Organization).where(Organization.id == actor.org_id)
        )
    ).scalar_one_or_none()
    org_name = org.name if org else "Pinacca"

    pdf_bytes = render_shortfall_brief_pdf(
        brief_markdown, fiscal_year=fiscal_year, quarter=quarter, org_name=org_name,
    )
    filename = shortfall_brief_pdf_filename(fiscal_year, quarter, dec.created_at)
    return StreamingResponse(
        io.BytesIO(pdf_bytes),
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


class ClosedLostBriefRequest(BaseModel):
    window_days: int = Field(default=90, ge=1, le=365)


@router.post("/closed-lost-brief", response_model=AgentResponse)
async def closed_lost_brief(
    actor: CurrentActor, session: DbSession, body: ClosedLostBriefRequest
) -> AgentResponse:
    from src.agents.agt_15_closed_lost_brief import ClosedLostBriefAgent
    agent = ClosedLostBriefAgent(session, actor)
    return _to_agent_response(await agent.run(
        window_days=body.window_days,
        linked_entity_type="organizations",
        linked_entity_id=actor.org_id,
    ))


class ContractStatusRequest(BaseModel):
    opportunity_id: uuid.UUID


@router.post("/contract-status", response_model=AgentResponse)
async def contract_status(
    actor: CurrentActor, session: DbSession, body: ContractStatusRequest
) -> AgentResponse:
    from src.agents.agt_11_contract_status import ContractStatusAgent
    agent = ContractStatusAgent(session, actor)
    return _to_agent_response(await agent.run(
        opportunity_id=body.opportunity_id,
        linked_entity_type="opportunities",
        linked_entity_id=body.opportunity_id,
    ))


@router.get("/cockpit/settings")
async def cockpit_settings(actor: CurrentActor, session: DbSession) -> list[dict[str, Any]]:
    from src.services.agent_settings_service import AgentSettingsService
    svc = AgentSettingsService(session, actor)
    return [s.to_dict() for s in await svc.list_all()]


class CockpitEnableRequest(BaseModel):
    agent_id: str
    enabled: bool


@router.post("/cockpit/enable")
async def cockpit_enable(
    actor: CurrentActor, session: DbSession, body: CockpitEnableRequest
) -> dict[str, Any]:
    from src.services.agent_settings_service import AgentSettingsService
    svc = AgentSettingsService(session, actor)
    eff = await svc.set_enabled(body.agent_id, enabled=body.enabled)
    return eff.to_dict()


class CockpitThresholdRequest(BaseModel):
    agent_id: str
    confidence_threshold: float | None = Field(default=None, ge=0.0, le=1.0)
    acceptance_rate_threshold: float | None = Field(default=None, ge=0.0, le=1.0)
    override_rate_ceiling: float | None = Field(default=None, ge=0.0, le=1.0)
    cost_ceiling_per_call_usd: float | None = Field(default=None, ge=0.0)


@router.post("/cockpit/thresholds")
async def cockpit_thresholds(
    actor: CurrentActor, session: DbSession, body: CockpitThresholdRequest
) -> dict[str, Any]:
    from decimal import Decimal as _D

    from src.services.agent_settings_service import AgentSettingsService
    svc = AgentSettingsService(session, actor)
    eff = await svc.set_thresholds(
        body.agent_id,
        confidence_threshold=body.confidence_threshold,
        acceptance_rate_threshold=body.acceptance_rate_threshold,
        override_rate_ceiling=body.override_rate_ceiling,
        cost_ceiling_per_call_usd=_D(str(body.cost_ceiling_per_call_usd)) if body.cost_ceiling_per_call_usd is not None else None,
    )
    return eff.to_dict()


class CockpitGateRequest(BaseModel):
    agent_id: str
    new_state: str = Field(..., pattern="^(beta|ga)$")


@router.post("/cockpit/gate")
async def cockpit_gate(
    actor: CurrentActor, session: DbSession, body: CockpitGateRequest
) -> dict[str, Any]:
    from src.models.agent_setting import AgentGateState
    from src.services.agent_settings_service import AgentSettingsService
    svc = AgentSettingsService(session, actor)
    eff = await svc.transition_gate(
        body.agent_id, new_state=AgentGateState(body.new_state),
    )
    return eff.to_dict()


@router.get("/cockpit/telemetry")
async def cockpit_telemetry(
    actor: CurrentActor, session: DbSession,
    window_days: int = 30,
) -> list[dict[str, Any]]:
    from src.services.agent_telemetry_service import AgentTelemetryService
    svc = AgentTelemetryService(session, actor)
    return await svc.org_summary(window_days=window_days)


@router.get("/cockpit/usage-series")
async def cockpit_usage_series(
    actor: CurrentActor, session: DbSession,
    window_days: int = 30,
) -> dict[str, Any]:
    from src.services.agent_telemetry_service import AgentTelemetryService
    svc = AgentTelemetryService(session, actor)
    return await svc.usage_series(window_days=window_days)


@router.get("/cockpit/telemetry/{agent_id}")
async def cockpit_telemetry_one(
    actor: CurrentActor, session: DbSession, agent_id: str,
    window_days: int = 30,
) -> dict[str, Any]:
    from src.services.agent_telemetry_service import AgentTelemetryService
    svc = AgentTelemetryService(session, actor)
    return await svc.summary_for_agent(agent_id, window_days=window_days)


@router.get("/activity")
async def agent_activity(
    actor: CurrentActor, session: DbSession,
    window_days: int = 30,
    date_from: date | None = None,
    date_to: date | None = None,
    agent_id: str | None = None,
    status: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    from src.routers._filters import parse_csv_str
    from src.services.agent_telemetry_service import AgentTelemetryService
    svc = AgentTelemetryService(session, actor)
    return await svc.list_activity(
        window_days=window_days,
        date_from=date_from,
        date_to=date_to,
        agent_id=parse_csv_str(agent_id),
        status=parse_csv_str(status),
        limit=limit,
        offset=offset,
    )
