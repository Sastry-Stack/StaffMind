
from __future__ import annotations

import hmac
import uuid
from datetime import UTC
from typing import Any

from fastapi import APIRouter, Depends, Header, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import select

from src.core.config import get_settings
from src.core.deps import DbSession
from src.core.exceptions import NotFound, Unauthorized
from src.core.logging import get_logger
from src.core.rate_limit import rate_limit
from src.models.organization import Organization
from src.schemas.revenue_actual import PmoActualsFeedBatch
from src.services.base import ActorContext
from src.services.system_actor import system_actor_for_org

log = get_logger(__name__)

router = APIRouter(prefix="/api/v1/webhooks", tags=["webhooks"])


def _verify_shared_secret(
    provided: str | None, expected_name: str
) -> None:
    cfg = get_settings()
    expected = getattr(cfg, expected_name, "")
    if not expected:
        raise Unauthorized(
            f"Webhook {expected_name} is not configured.",
            details={"setting": expected_name},
        )
    if not provided or not hmac.compare_digest(provided, expected):
        raise Unauthorized("Invalid webhook credential.")


async def _verify_tenant_secret(
    session, *, provided: str | None, org_slug: str, kind: str, legacy_setting: str
) -> None:
    from src.models.org_integration_config import OrgWebhookEndpoint
    from src.services.webhook_endpoint_service import resolve_org_from_credential

    org = (await session.execute(
        select(Organization).where(Organization.slug == org_slug)
    )).scalar_one_or_none()
    if org is None:
        raise Unauthorized("Invalid webhook credential.")

    row = (await session.execute(
        select(OrgWebhookEndpoint)
        .where(OrgWebhookEndpoint.org_id == org.id)
        .where(OrgWebhookEndpoint.kind == kind)
        .where(OrgWebhookEndpoint.is_active.is_(True))
    )).scalar_one_or_none()

    if row is not None:
        resolved = await resolve_org_from_credential(
            session, public_token=row.public_token,
            presented_secret=provided or "", kind=kind,
        )
        if resolved is None or resolved.id != org.id:
            log.warning(
                "webhook.tenant_secret_rejected", org_slug=org_slug, kind=kind
            )
            raise Unauthorized("Invalid webhook credential.")
        return

    log.info(
        "webhook.legacy_path_used",
        org_slug=org_slug, kind=kind,
        detail="org has no per-tenant endpoint; fell back to the deployment secret",
    )
    _verify_shared_secret(provided, legacy_setting)


async def _system_actor_for_org_slug(
    session, org_slug: str
) -> tuple[Organization, ActorContext]:
    org = (await session.execute(
        select(Organization).where(Organization.slug == org_slug)
    )).scalar_one_or_none()
    if org is None:
        raise NotFound(f"Unknown org_slug: {org_slug!r}.")

    if not org.admits_users:
        log.info(
            "webhook.refused_org_status",
            org_slug=org_slug,
            status=org.status,
        )
        raise NotFound(f"Unknown org_slug: {org_slug!r}.")

    actor = await system_actor_for_org(session, org.id)
    if actor is None:
        raise NotFound(
            "Org has no admin user; cannot route webhook.",
            details={"org_slug": org_slug},
        )
    return org, actor


class TeamsMessagePayload(BaseModel):
    org_slug: str = Field(..., max_length=100)
    teams_user_id: str = Field(..., max_length=200)
    teams_chat_id: str = Field(..., max_length=200)
    user_principal_name: str | None = Field(default=None, max_length=255)
    user_text: str = Field(..., min_length=1, max_length=5000)
    message_id: str = Field(..., max_length=200)
    command: str | None = None


class TeamsMessageResponse(BaseModel):
    decision_id: uuid.UUID | None = None
    reply_card_text: str
    hitl_required: bool
    confidence: float
    routed_to_agent: str


@router.post(
    "/teams-message",
    response_model=TeamsMessageResponse,
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(rate_limit("wh-teams-message", limit=120))],
)
async def teams_message(
    session: DbSession,
    body: TeamsMessagePayload,
    x_webhook_secret: str | None = Header(default=None, alias="X-Webhook-Secret"),
) -> TeamsMessageResponse:
    await _verify_tenant_secret(
        session, provided=x_webhook_secret, org_slug=body.org_slug,
        kind="teams_message", legacy_setting="GRAPH_TEAMS_BOT_WEBHOOK_SECRET",
    )
    org, actor = await _system_actor_for_org_slug(session, body.org_slug)

    if body.command == "capture":
        from src.agents.agt_02_teams_capture import TeamsCaptureAgent
        agent = TeamsCaptureAgent(session, actor)
        result = await agent.run(
            user_text=body.user_text,
            teams_user_id=body.teams_user_id,
            teams_channel_id=body.teams_chat_id,
        )
        reply = (result.output.get("display_preview")
                 if isinstance(result.output, dict) else None) or "Captured (pending HITL approval)."
        return TeamsMessageResponse(
            decision_id=result.decision_id,
            reply_card_text=reply,
            hitl_required=result.hitl_required,
            confidence=result.confidence,
            routed_to_agent="AGT-02",
        )

    from src.services.pipeline_query import answer_pipeline_question
    answer = await answer_pipeline_question(session, actor, body.user_text)
    return TeamsMessageResponse(
        decision_id=None,
        reply_card_text=str(answer.get("reply_to_user") or "(no reply)"),
        hitl_required=False,
        confidence=float(answer.get("confidence_self_assessment") or 0.0),
        routed_to_agent="ask_staffmind:pipeline_query",
    )


class TeamsMeetingPayload(BaseModel):
    org_slug: str
    validationToken: str | None = None  # noqa: N815 — matches Graph payload
    meeting_id: str | None = None
    recording_url: str | None = None
    transcript_url: str | None = None
    provider: str = "teams_native"
    occurred_at: str | None = None
    participants: list[dict[str, Any]] | None = None
    consent_captured: bool | None = None
    consent_evidence_ref: str | None = None


@router.post("/teams-meeting", status_code=status.HTTP_200_OK,
             dependencies=[Depends(rate_limit("wh-teams-meeting", limit=120))])
async def teams_meeting(
    session: DbSession,
    body: TeamsMeetingPayload,
    x_webhook_secret: str | None = Header(default=None, alias="X-Webhook-Secret"),
) -> dict[str, Any]:
    if body.validationToken:
        return {"validationToken": body.validationToken}
    await _verify_tenant_secret(
        session, provided=x_webhook_secret, org_slug=body.org_slug,
        kind="teams_meeting", legacy_setting="GRAPH_MEETING_WEBHOOK_SECRET",
    )

    org, actor = await _system_actor_for_org_slug(session, body.org_slug)

    from src.services.transcript_service import TranscriptService
    svc = TranscriptService(session, actor)
    outcome = await svc.ingest(
        meeting_id=body.meeting_id,
        provider=body.provider,
        recording_url=body.recording_url,
        transcript_url=body.transcript_url,
        occurred_at=body.occurred_at,
        participants=body.participants or [],
        consent_captured=body.consent_captured,
        consent_evidence_ref=body.consent_evidence_ref,
        source_provider=body.provider,
        external_id=body.meeting_id,
    )

    if not outcome["accepted"]:
        return Response(
            status_code=status.HTTP_202_ACCEPTED,
            content=(
                '{"status": "rejected", '
                '"reason": "consent_not_captured"}'
            ),
            media_type="application/json",
        )

    transcript = outcome["transcript"]
    try:
        from src.jobs.tasks import process_transcript
        process_transcript.delay(str(org.id), str(transcript.id))
    except Exception:
        pass

    return {
        "transcript_id": str(transcript.id),
        "status": "pending",
        "provider": body.provider,
    }


class ClmContractExecutedPayload(BaseModel):
    org_slug: str
    event_id: str | None = None
    event_type: str = "contract.executed"
    clm_request_id: str | None = None
    contract_id: str
    contract_number: str | None = None
    contract_value: str | None = None
    contract_currency: str | None = None
    effective_date: str | None = None
    expiration_date: str | None = None
    renewal_date: str | None = None


@router.post("/clm", status_code=status.HTTP_200_OK,
             dependencies=[Depends(rate_limit("wh-clm", limit=120))])
async def clm_webhook(
    session: DbSession,
    body: ClmContractExecutedPayload,
    x_webhook_secret: str | None = Header(default=None, alias="X-Webhook-Secret"),
) -> dict[str, Any]:
    await _verify_tenant_secret(
        session, provided=x_webhook_secret, org_slug=body.org_slug,
        kind="clm", legacy_setting="CLAIM_WEBHOOK_SECRET",
    )
    _org, actor = await _system_actor_for_org_slug(session, body.org_slug)

    if body.event_type != "contract.executed":
        return {"status": "ignored", "event_type": body.event_type}

    from src.services.action_engine import ActionEngine

    intent = await ActionEngine(session, actor).submit(
        intent_type="apply_contract_executed",
        subject_type="opportunities",
        subject_id=None,
        payload={
            "contract_id": body.contract_id,
            "clm_request_id": body.clm_request_id,
            "contract_number": body.contract_number,
            "contract_value": body.contract_value,
            "contract_currency": body.contract_currency,
            "effective_date": body.effective_date,
            "expiration_date": body.expiration_date,
            "renewal_date": body.renewal_date,
        },
        evidence_refs=[f"clm_contract:{body.contract_id}"],
        actor_kind="agent",
        actor_agent_id="platform",
        trigger_ref=f"clm:executed:{body.contract_id}",
        rationale="Claim reported the contract executed (006 §2.2).",
    )
    await session.commit()
    return {
        "status": "processed",
        "intent_id": str(intent.id),
        "result": intent.result,
    }


@router.post("/pmo-actuals",
             dependencies=[Depends(rate_limit("wh-pmo-actuals", limit=120))])
async def pmo_actuals_feed(
    session: DbSession,
    body: PmoActualsFeedBatch,
    x_webhook_secret: str | None = Header(default=None, alias="X-Webhook-Secret"),
) -> dict:
    await _verify_tenant_secret(
        session, provided=x_webhook_secret, org_slug=body.org_slug,
        kind="pmo_actuals", legacy_setting="PMO_ACTUALS_WEBHOOK_SECRET",
    )
    _org, actor = await _system_actor_for_org_slug(session, body.org_slug)
    from src.services.revenue_actuals_service import RevenueActualsService

    svc = RevenueActualsService(session, actor)
    ingested = 0
    skipped = 0
    for item in body.items:
        row = await svc.ingest_feed(
            opportunity_id=item.opportunity_id,
            amount=item.amount,
            currency=item.currency,
            recognized_at=item.recognized_at,
            source_reference=item.source_reference,
        )
        if row is None:
            skipped += 1
        else:
            ingested += 1
    await session.commit()
    return {"status": "processed", "ingested": ingested, "skipped": skipped}


class LeadCapturePayload(BaseModel):

    org_slug: str = Field(..., min_length=1, max_length=100)
    company_name: str | None = Field(default=None, max_length=255)
    contact_first_name: str | None = Field(default=None, max_length=100)
    contact_last_name: str | None = Field(default=None, max_length=100)
    contact_email: str | None = Field(default=None, max_length=255)
    contact_phone: str | None = Field(default=None, max_length=50)
    subject: str | None = Field(default=None, max_length=500)
    message: str | None = Field(default=None, max_length=4000)
    source_channel: str | None = Field(default=None, max_length=40)
    region_code: str | None = Field(default=None, max_length=16)
    estimated_value: float | None = Field(default=None, ge=0)
    currency: str | None = Field(default=None, min_length=3, max_length=3)


@router.post("/lead-capture", status_code=status.HTTP_201_CREATED,
             dependencies=[Depends(rate_limit("wh-lead-capture", limit=120))])
async def lead_capture(
    session: DbSession,
    body: LeadCapturePayload,
    x_webhook_secret: str | None = Header(default=None, alias="X-Webhook-Secret"),
) -> dict[str, Any]:
    await _verify_tenant_secret(
        session, provided=x_webhook_secret, org_slug=body.org_slug,
        kind="lead_capture", legacy_setting="LEAD_CAPTURE_WEBHOOK_SECRET",
    )
    org, actor = await _system_actor_for_org_slug(session, body.org_slug)

    if not (body.company_name or body.contact_email):
        from src.core.exceptions import Validation
        raise Validation(
            "A lead needs at least a company_name or a contact_email.",
        )

    subject = (body.subject or "").strip() or (
        f"Web lead — {body.company_name or body.contact_email}"
    )

    from datetime import datetime, timedelta

    from src.models.lead import Lead

    if body.contact_email:
        recent = (
            await session.execute(
                select(Lead)
                .where(Lead.org_id == org.id)
                .where(Lead.is_deleted.is_(False))
                .where(Lead.contact_email == body.contact_email)
                .where(Lead.subject == subject)
                .where(
                    Lead.created_at
                    >= datetime.now(UTC) - timedelta(hours=24)
                )
                .limit(1)
            )
        ).scalar_one_or_none()
        if recent is not None:
            return {
                "status": "duplicate",
                "lead_id": str(recent.id),
                "duplicate": True,
            }

    from src.models.lead_source import LeadSource

    code = (body.source_channel or "").strip() or "web_capture"
    src = (
        await session.execute(
            select(LeadSource)
            .where(LeadSource.org_id == org.id)
            .where(LeadSource.code == code)
        )
    ).scalar_one_or_none()
    if src is None:
        if code != "web_capture":
            code = "web_capture"
            src = (
                await session.execute(
                    select(LeadSource)
                    .where(LeadSource.org_id == org.id)
                    .where(LeadSource.code == code)
                )
            ).scalar_one_or_none()
        if src is None:
            session.add(LeadSource(org_id=org.id, code=code, label="Web Capture"))
            await session.flush()

    from src.models.region import Region

    region_id = actor.region_id
    if body.region_code:
        region = (
            await session.execute(
                select(Region)
                .where(Region.org_id == org.id)
                .where(Region.code == body.region_code)
            )
        ).scalar_one_or_none()
        if region is not None:
            region_id = region.id

    from decimal import Decimal

    from src.services.lead_service import LeadService

    description = (body.message or "").strip() or None
    if body.source_channel and body.source_channel.strip() != code:
        claimed = f"[source claimed: {body.source_channel.strip()}]"
        description = f"{claimed}\n{description}" if description else claimed

    svc = LeadService(session, actor)
    lead = await svc.create(
        subject=subject,
        source_channel=code,
        region_id=region_id,
        company_name=body.company_name,
        contact_first_name=body.contact_first_name,
        contact_last_name=body.contact_last_name,
        contact_email=body.contact_email,
        contact_phone=body.contact_phone,
        estimated_value=Decimal(str(body.estimated_value))
        if body.estimated_value is not None
        else None,
        currency=body.currency,
        description=description,
    )
    await session.commit()
    return {"status": "created", "lead_id": str(lead.id), "duplicate": False}
