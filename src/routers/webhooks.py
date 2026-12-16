"""Webhook surfaces — Phase 2a/2b.

Every webhook here:
  1. Uses a shared-secret header (HMAC-equal comparison) — auth boundary,
     not JWT.
  2. Resolves the org through an explicit identifier in the payload
     (org slug or tenant id), NOT via JWT — these calls come from
     external systems.
  3. Constructs a *system* ActorContext (delivery_pmo_system role) so
     reads/writes inside the handler still inherit the tenant scope
     plumbing.
  4. Logs every inbound payload to audit_logs before any business action.

Endpoints:
  POST /api/v1/webhooks/teams-message     — Mudila + AGT-02 inbound
  POST /api/v1/webhooks/teams-meeting     — meeting recording lifecycle
                                            (Graph change-notification +
                                            transcript-ready callback)
"""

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
    """LEGACY: compare against the deployment-wide secret.

    Kept for the migration window only. On its own this is finding C-1 — the
    secret proves "you are an integration", never "you are THIS tenant's
    integration", while the org comes from the request BODY. Callers now go
    through `_verify_tenant_secret` below, which binds the two.
    """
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
    """Authenticate a caller AGAINST THE ORG IT NAMED.

    This is the W2 step of the webhook rollout, and it lands BEFORE any caller
    is migrated to a new URL — deliberately, because it is the half that closes
    the hole. After this, the first tenant's CLM secret can no longer write into
    the second tenant even on the old endpoint.

    Order:
      1. If that org has an endpoint row, the secret must match ITS secret.
         A match against some other tenant's secret is now impossible.
      2. Only if the org has no row at all do we fall back to the deployment
         secret — which is how an org provisioned before this work keeps
         running — and that fallback is logged on every use so "who is still on
         the shared credential" is a query rather than a memory.

    The refusal is identical in both cases: a caller must not be able to tell
    "wrong secret" from "no such tenant" (IAM-14).
    """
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
    """Resolve org + build a system actor. Used by every webhook that
    accepts an org_slug in the payload (the alternative — a JWT — isn't
    available to external callers)."""
    org = (await session.execute(
        select(Organization).where(Organization.slug == org_slug)
    )).scalar_one_or_none()
    if org is None:
        raise NotFound(f"Unknown org_slug: {org_slug!r}.")

    # A suspended or archived tenant does not accept inbound writes either
    # (LIF-05). Enforcing status only on the login screen would leave the
    # widest door open: these routes are unauthenticated, run under a system
    # actor with leadership scope, and create leads, record revenue actuals
    # and close deals. The refusal is a 404 shaped exactly like an unknown
    # slug, so a caller cannot probe which tenants exist and in what state.
    if not org.admits_users:
        log.info(
            "webhook.refused_org_status",
            org_slug=org_slug,
            status=org.status,
        )
        raise NotFound(f"Unknown org_slug: {org_slug!r}.")

    # Resolution lives in services/system_actor.py — this was a second copy of
    # the resolver in tasks.py, and the two had already drifted (this one
    # ordered by created_at, that one did not; neither preferred the dedicated
    # system principal). One capability, one implementation (rule 12).
    actor = await system_actor_for_org(session, org.id)
    if actor is None:
        raise NotFound(
            "Org has no admin user; cannot route webhook.",
            details={"org_slug": org_slug},
        )
    return org, actor


# ---------------------------------------------------------------- Teams chat

class TeamsMessagePayload(BaseModel):
    """Schema for the bot's inbound message webhook (P2a-F6)."""
    org_slug: str = Field(..., max_length=100)
    teams_user_id: str = Field(..., max_length=200)
    teams_chat_id: str = Field(..., max_length=200)
    user_principal_name: str | None = Field(default=None, max_length=255)
    user_text: str = Field(..., min_length=1, max_length=5000)
    message_id: str = Field(..., max_length=200)
    # Optional: "capture" routes to AGT-02 (meeting/commitment capture). If
    # absent, the handler answers via the shared read-only pipeline_query
    # capability (ADR-009).
    command: str | None = None


class TeamsMessageResponse(BaseModel):
    # None for the pipeline-Q&A path (a read produces no governed decision);
    # a real id for the capture path (AGT-02 writes an AgentDecision).
    decision_id: uuid.UUID | None = None
    reply_card_text: str
    hitl_required: bool
    confidence: float
    routed_to_agent: str


@router.post(
    "/teams-message",
    response_model=TeamsMessageResponse,
    status_code=status.HTTP_200_OK,
    # IP-keyed, deliberately, while every other authenticated surface moved to
    # `rate_limit_per_actor` in Phase 12. These routes are UNAUTHENTICATED at the
    # point the dependency runs: the tenant is only known after
    # `_verify_tenant_secret` has checked the credential, which happens inside the
    # handler. The only tenant signal available to a dependency is `org_slug` in
    # the request BODY — unverified — and keying a limit on unverified input means
    # a caller evades it by changing one string.
    #
    # So they share one bucket behind the ingress, which is a known and accepted
    # cost for now: the limit is 120/min, these callers are machines, and the fix
    # is to key on the per-tenant `public_token` once the legacy body-slug path is
    # retired (Phase 10 step 4).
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

    # Route to the right handler. If `command=capture` is provided, go
    # straight to AGT-02 (meeting/commitment capture). Otherwise the default
    # is pipeline Q&A.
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

    # Default — pipeline Q&A via the shared capability (the retired Mudila
    # brain, ADR-009). Deliberately NOT a full StaffMind turn: the Teams system
    # actor is leadership-scoped, so a full turn would expose leadership-gated
    # tools (revenue/customer briefings) to an unauthenticated Teams caller.
    # This capability is READ-ONLY — mutations are not offered on this surface.
    from src.services.pipeline_query import answer_pipeline_question
    answer = await answer_pipeline_question(session, actor, body.user_text)
    return TeamsMessageResponse(
        decision_id=None,
        reply_card_text=str(answer.get("reply_to_user") or "(no reply)"),
        hitl_required=False,
        confidence=float(answer.get("confidence_self_assessment") or 0.0),
        routed_to_agent="ask_staffmind:pipeline_query",
    )


# ----------------------------------------------------------- Teams meeting

class TeamsMeetingPayload(BaseModel):
    """Lightweight meeting-notification schema (P2b-1).

    Graph sends a `subscription validation` request first (validationToken)
    then a stream of `change-notification` events. This endpoint handles
    both: if `validationToken` is set, echo it back per Graph spec.

    V&R § 12.2 — `consent_captured` defaults to `None`, NOT to `False`,
    so that the ingest service can distinguish "field omitted entirely"
    from "field explicitly false". Both are rejected (fail-closed), but
    keeping them distinct gives audit_log a faithful record of what the
    provider sent.
    """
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
    """P2b-1 — meeting recording webhook.

    Graph subscription-validation echo + transcript-ready callback.
    Persists a MeetingTranscript row in PENDING + queues the processing
    Celery task (P2b-2).

    RA3-L1 closure: Graph's INITIAL subscription validation handshake
    sends ONLY a `validationToken` query string with no app-set
    headers. We must echo it BEFORE we run the shared-secret check,
    otherwise Graph subscription creation will permanently 401 in prod.
    Once the subscription is established, every subsequent change-
    notification arrives with our `X-Webhook-Secret` header set; that
    path goes through `_verify_shared_secret` as normal.
    """
    if body.validationToken:
        # Subscription handshake — echo back the token, no DB writes,
        # no secret expected (Graph spec).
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

    # V&R § 12.2 — fail-closed rejection. Provider isn't at fault, so
    # respond with 202 Accepted + structured rejection body. Audit row
    # was already written by `ingest()`.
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
    # Queue async processing (chunk + embed + summarise + tag).
    try:
        from src.jobs.tasks import process_transcript
        process_transcript.delay(str(org.id), str(transcript.id))
    except Exception:  # — Celery not connected in dev
        # Best-effort enqueue. The 15-minute `sweep_pending_transcripts`
        # beat re-enqueues stale PENDING rows, so a dropped hand-off is
        # delayed, never lost (H-11).
        pass

    return {
        "transcript_id": str(transcript.id),
        "status": "pending",
        "provider": body.provider,
    }


# ---------------------------------------------------------------- CLM (Claim)
class ClmContractExecutedPayload(BaseModel):
    """Claim → StaffMind 'contract executed' event (MVP-1 / 006 §2.2).

    Shared-secret authed (CLAIM_WEBHOOK_SECRET). Only `contract.executed`
    drives the auto-Won chain; other event types are acknowledged and
    ignored for now. `contract_id` is the idempotency anchor.
    """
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
    """The constitution's inbound seam: Claim reports a contract executed,
    StaffMind auto-closes the opportunity Won (and activates the account, updates
    BoB/forecast, hands off to Delivery + CS) — all through the Action
    Execution Engine. Reuses the shared-secret + system-actor plumbing. The
    engine's idempotency key (trigger_ref = clm:executed:<contract_id>) makes
    webhook re-delivery safe; the handler is idempotent on contract_id too.
    """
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


# ---------------------------------------------------------- PMO actuals (Ledger 4)
@router.post("/pmo-actuals",
             dependencies=[Depends(rate_limit("wh-pmo-actuals", limit=120))])
async def pmo_actuals_feed(
    session: DbSession,
    body: PmoActualsFeedBatch,
    x_webhook_secret: str | None = Header(default=None, alias="X-Webhook-Secret"),
) -> dict:
    """Delivery/PMO → StaffMind realized-revenue feed (RD §H Ledger 4).

    Shared-secret authed. Each item is matched to a won opportunity and
    ingested idempotently on `source_reference`; a no-match / not-won item is
    audited and skipped (never guessed). This is the autonomous path; the
    human path is POST /api/v1/revenue-actuals.
    """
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


# ---------------------------------------------------------------- Lead capture

class LeadCapturePayload(BaseModel):
    """Public lead capture — website forms / marketing automation.

    The integrating property (site form handler, campaign tool) posts here
    with the org's shared secret. The lead lands as a REAL Lead in status
    `new` — the Leads triage deck IS the review queue (same as D365/SFDC
    web-to-lead). Nothing here creates accounts or opportunities; that stays
    with the human qualify → convert motion.
    """

    org_slug: str = Field(..., min_length=1, max_length=100)
    # At least one of company / contact email must be present (validated in
    # the handler) — a lead that names neither is untriageable noise.
    company_name: str | None = Field(default=None, max_length=255)
    contact_first_name: str | None = Field(default=None, max_length=100)
    contact_last_name: str | None = Field(default=None, max_length=100)
    contact_email: str | None = Field(default=None, max_length=255)
    contact_phone: str | None = Field(default=None, max_length=50)
    subject: str | None = Field(default=None, max_length=500)
    message: str | None = Field(default=None, max_length=4000)
    # Source taxonomy code (Settings → Lead Sources). Unknown/absent codes
    # find-or-create "web_capture" — dead-easy integration, no config dance.
    source_channel: str | None = Field(default=None, max_length=40)
    # Optional routing hints.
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
    """External Data door → Lead (the three-door model, door #1).

    Shared-secret gated; org via slug; system actor (owner = the org's first
    admin until triage/reassign). Double-submit guard: an identical lead
    (same email + subject) created in the last 24h is returned instead of
    duplicated — website forms double-post constantly.
    """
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

    # Double-submit guard (24h, same org + email + subject).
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

    # Source taxonomy: use the given code if it exists, else find-or-create
    # the "web_capture" source (the Dynamics-importer fallback pattern).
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
            # Unknown custom code → fall back, keep the claimed code in the
            # description so nothing is silently lost.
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

    # Region: explicit code → that region WITHIN THIS ORG; else the admin
    # actor's own region (triage reassigns as needed).
    #
    # Finding C-10. `region_code` arrives in the body of an unauthenticated
    # route, and resolving it with no org predicate meant a caller could file
    # a lead under another tenant's territory by naming its code. Since region
    # is an access-control dimension, that also decides who can see the lead.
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
