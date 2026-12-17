
from __future__ import annotations

import hashlib
import json
import re
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from src.core.exceptions import Conflict, NotFound, Validation
from src.core.logging import get_logger
from src.models.action_intent import ActionIntent, IntentStatus
from src.models.activity_transcript import ActionItem, ActionItemStatus, MeetingTranscript
from src.models.agent_decision import (
    AgentDecision,
    HitlStatus,
    NotificationChannel,
)
from src.models.approval_request import ApprovalRequest
from src.models.contact import Contact
from src.models.opportunity import Opportunity
from src.notifications.templates import message, wrap
from src.services.base import TenantScopedService

log = get_logger(__name__)

_MANAGER_PLUS = ("sales_manager", "exec", "org_admin", "super_admin")


class Route(Enum):
    AUTO = "auto"
    APPROVAL = "approval"


class _RecordMeetingSummaryPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    transcript_id: uuid.UUID
    summary: dict[str, Any]


class _CreateTaskPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    entity_type: str = Field(pattern="^(opportunities|leads)$")
    entity_id: uuid.UUID
    title: str = Field(min_length=1, max_length=2000)
    owner_user_id: uuid.UUID | None = None
    due_date: date | None = None
    source_activity_id: uuid.UUID | None = None

    def model_post_init(self, __context: Any) -> None:
        object.__setattr__(self, "title", self.title.strip())
        if not self.title:
            raise ValueError("title must not be blank")


class _ApplyEnrichmentPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    account_id: uuid.UUID
    industry: str | None = Field(default=None, max_length=2000)
    revenue_band: str | None = Field(default=None, max_length=2000)
    employee_count: int | None = Field(default=None, ge=1, le=10_000_000)
    decision_makers: list[dict[str, Any]] = Field(default_factory=list, max_length=25)
    recent_news: list[dict[str, Any]] = Field(default_factory=list, max_length=25)
    sources: list[str] = Field(default_factory=list, max_length=50)
    web_search_used: bool = False

    def model_post_init(self, __context: Any) -> None:
        if not any((
            self.industry, self.revenue_band, self.employee_count,
            self.decision_makers, self.recent_news, self.sources,
        )):
            raise ValueError("apply_enrichment needs at least one field")


class _LinkMeetingToDealPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    transcript_id: uuid.UUID
    opportunity_id: uuid.UUID
    account_id: uuid.UUID | None = None
    contact_ids: list[uuid.UUID] = Field(default_factory=list, max_length=50)
    primary_contact_id: uuid.UUID | None = None

    def model_post_init(self, __context: Any) -> None:
        object.__setattr__(
            self, "contact_ids", sorted(self.contact_ids, key=str)
        )


class _SendProposalPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    quote_id: uuid.UUID
    opportunity_id: uuid.UUID
    to_contact_id: uuid.UUID
    subject: str = Field(min_length=1, max_length=255)
    body_markdown: str = Field(min_length=1, max_length=20_000)
    document_sections: dict[str, str] | None = None
    attach_document: bool = True
    amount: str | None = None
    currency: str | None = None
    to_contact_name: str | None = None
    document_text: str | None = None


class _RequestContractPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    opportunity_id: uuid.UUID
    contract_value: Decimal | None = None
    contract_currency: str | None = Field(default=None, max_length=3)


class _ApplyContractExecutedPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    contract_id: str = Field(min_length=1, max_length=100)
    clm_request_id: str | None = Field(default=None, max_length=100)
    contract_number: str | None = Field(default=None, max_length=100)
    contract_value: Decimal | None = None
    contract_currency: str | None = Field(default=None, max_length=3)
    effective_date: date | None = None
    expiration_date: date | None = None
    renewal_date: date | None = None


class _CreateCsHandoffPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    opportunity_id: uuid.UUID
    account_id: uuid.UUID
    summary: str | None = Field(default=None, max_length=4000)


class _SendFollowUpEmailPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    opportunity_id: uuid.UUID
    to_contact_id: uuid.UUID
    subject: str = Field(min_length=1, max_length=255)
    body_markdown: str = Field(min_length=1, max_length=20_000)
    citations: list[str] = Field(default_factory=list, max_length=50)


class IntentSpec:
    def __init__(
        self,
        *,
        intent_type: str,
        payload_model: type[BaseModel],
        customer_visible: bool,
        auto_for_internal: bool,
        approver_role_required: str,
        undo: str | None,
        approval_sla_business_days: int = 5,
    ) -> None:
        self.intent_type = intent_type
        self.payload_model = payload_model
        self.customer_visible = customer_visible
        self.auto_for_internal = auto_for_internal
        self.approver_role_required = approver_role_required
        self.undo = undo
        self.approval_sla_business_days = approval_sla_business_days


_REVIEWER_EDITABLE: dict[str, frozenset[str]] = {
    "send_follow_up_email": frozenset({"subject", "body_markdown"}),
    "send_proposal": frozenset({"subject", "body_markdown", "document_sections"}),
}


_REGISTRY: dict[str, IntentSpec] = {
    "record_meeting_summary": IntentSpec(
        intent_type="record_meeting_summary",
        payload_model=_RecordMeetingSummaryPayload,
        customer_visible=False,
        auto_for_internal=True,
        approver_role_required="sales_rep",
        undo="supersede",
    ),
    "create_task": IntentSpec(
        intent_type="create_task",
        payload_model=_CreateTaskPayload,
        customer_visible=False,
        auto_for_internal=False,
        approver_role_required="sales_rep",
        undo="delete_task",
    ),
    "send_proposal": IntentSpec(
        intent_type="send_proposal",
        payload_model=_SendProposalPayload,
        customer_visible=True,
        auto_for_internal=False,
        approver_role_required="sales_rep",
        undo=None,
        approval_sla_business_days=1,
    ),
    "request_contract": IntentSpec(
        intent_type="request_contract",
        payload_model=_RequestContractPayload,
        customer_visible=False,
        auto_for_internal=True,
        approver_role_required="sales_rep",
        undo=None,
    ),
    "apply_contract_executed": IntentSpec(
        intent_type="apply_contract_executed",
        payload_model=_ApplyContractExecutedPayload,
        customer_visible=False,
        auto_for_internal=True,
        approver_role_required="sales_rep",
        undo=None,
    ),
    "create_cs_handoff": IntentSpec(
        intent_type="create_cs_handoff",
        payload_model=_CreateCsHandoffPayload,
        customer_visible=False,
        auto_for_internal=True,
        approver_role_required="sales_rep",
        undo="supersede",
    ),
    "link_meeting_to_deal": IntentSpec(
        intent_type="link_meeting_to_deal",
        payload_model=_LinkMeetingToDealPayload,
        customer_visible=False,
        auto_for_internal=True,
        approver_role_required="sales_rep",
        undo="supersede",
    ),
    "apply_enrichment": IntentSpec(
        intent_type="apply_enrichment",
        payload_model=_ApplyEnrichmentPayload,
        customer_visible=False,
        auto_for_internal=False,
        approver_role_required="sales_rep",
        undo=None,
    ),
    "send_follow_up_email": IntentSpec(
        intent_type="send_follow_up_email",
        payload_model=_SendFollowUpEmailPayload,
        customer_visible=True,
        auto_for_internal=False,
        approver_role_required="sales_rep",
        undo=None,
        approval_sla_business_days=1,
    ),
}


def intent_spec(intent_type: str) -> IntentSpec:
    spec = _REGISTRY.get(intent_type)
    if spec is None:
        raise Validation(f"Unknown intent type: {intent_type!r}.")
    return spec


def coerce_revenue_band(raw: object) -> "RevenueBand | None":
    from src.models.account import RevenueBand

    if raw is None or isinstance(raw, bool):
        return None
    text = str(raw).strip()
    if not text:
        return None
    key = text.lower().replace(" ", "_").replace("-", "_")
    while "__" in key:
        key = key.replace("__", "_")
    for member in RevenueBand:
        if key in (member.value.lower(), member.name.lower()):
            return member
    return None


def validate_payload(intent_type: str, payload: dict[str, Any]) -> dict[str, Any]:
    spec = intent_spec(intent_type)
    try:
        model = spec.payload_model.model_validate(payload)
    except (ValidationError, ValueError) as exc:
        raise Validation(f"Invalid payload for {intent_type}: {exc}") from exc
    return json.loads(model.model_dump_json())


def decide_route(
    intent_type: str,
    *,
    actor_kind: str,
    pre_approved_by: uuid.UUID | None = None,
) -> Route:
    spec = intent_spec(intent_type)
    if spec.customer_visible:
        return Route.APPROVAL
    if spec.auto_for_internal:
        return Route.AUTO
    if actor_kind == "human":
        return Route.AUTO
    if pre_approved_by is not None:
        return Route.AUTO
    return Route.APPROVAL


_ENRICHMENT_EXPLANATION_PATTERN = re.compile(
    r"\b(multiple|ambiguous|cannot|can't|unable|without a|disambiguat|no single|not (be )?determin|uncertain|entities)\b",
    re.IGNORECASE,
)


def is_unusable_enrichment_value(v: str | None) -> bool:
    if not v:
        return True
    t = v.strip()
    if not t:
        return True
    if re.match(r"^unknown\b", t, re.IGNORECASE):
        return True
    if t.lower() in {"n/a", "na", "none", "unclear", "not available", "cannot determine"}:
        return True
    if len(t) > 60:
        return True
    if re.search(r"[;:]", t):
        return True
    if re.search(r"\(\d+\)", t):
        return True
    return bool(_ENRICHMENT_EXPLANATION_PATTERN.search(t))


def derive_idempotency_key(
    intent_type: str,
    subject_id: uuid.UUID | None,
    payload: dict[str, Any],
    *,
    trigger_ref: str,
) -> str:
    digest_src = json.dumps(
        {"t": intent_type, "s": str(subject_id), "p": payload, "r": trigger_ref},
        sort_keys=True,
        default=str,
    )
    return hashlib.sha256(digest_src.encode()).hexdigest()


def approver_may_execute(
    intent_type: str,
    *,
    approver_user_id: uuid.UUID,
    approver_role: str,
    subject_owner_user_id: uuid.UUID | None,
    on_behalf_of_user_id: uuid.UUID | None = None,
) -> bool:
    _ = intent_spec(intent_type)
    if approver_role in _MANAGER_PLUS:
        return True
    if subject_owner_user_id is not None and approver_user_id == subject_owner_user_id:
        return True
    return (
        on_behalf_of_user_id is not None
        and approver_user_id == on_behalf_of_user_id
    )


_PARAGRAPH_BREAK = "\n\n"


def _paragraphs(body: str | None) -> list[str]:
    return [p.strip() for p in (body or "").split(_PARAGRAPH_BREAK) if p.strip()]


from src.services.quote_pdf import local_now as _local_now


class ActionEngine(TenantScopedService):

    async def submit(
        self,
        *,
        intent_type: str,
        subject_type: str,
        subject_id: uuid.UUID | None,
        payload: dict[str, Any],
        evidence_refs: list[str] | None = None,
        actor_kind: str = "agent",
        actor_agent_id: str | None = None,
        trigger_ref: str,
        rationale: str,
        agent_decision_id: uuid.UUID | None = None,
        pre_approved_by: uuid.UUID | None = None,
        correlation_id: uuid.UUID | None = None,
        on_behalf_of_user_id: uuid.UUID | None = None,
    ) -> ActionIntent:
        if actor_kind not in ("agent", "human"):
            raise Validation("actor_kind must be 'agent' or 'human'.")
        clean_payload = validate_payload(intent_type, payload)
        idem_key = derive_idempotency_key(
            intent_type, subject_id, clean_payload, trigger_ref=trigger_ref
        )

        existing = (
            await self.session.execute(
                select(ActionIntent).where(
                    ActionIntent.org_id == self.org_id,
                    ActionIntent.idempotency_key == idem_key,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            return existing

        intent = ActionIntent(
            org_id=self.org_id,
            intent_type=intent_type,
            actor_kind=actor_kind,
            actor_agent_id=actor_agent_id,
            on_behalf_of_user_id=on_behalf_of_user_id or self.actor.user_id,
            subject_type=subject_type,
            subject_id=subject_id,
            payload=clean_payload,
            evidence_refs=evidence_refs or [],
            status=IntentStatus.PENDING_APPROVAL,
            idempotency_key=idem_key,
            correlation_id=correlation_id or uuid.uuid4(),
            agent_decision_id=agent_decision_id,
        )
        try:
            async with self.session.begin_nested():
                self.session.add(intent)
                await self.session.flush()
        except IntegrityError:
            return (
                await self.session.execute(
                    select(ActionIntent).where(
                        ActionIntent.org_id == self.org_id,
                        ActionIntent.idempotency_key == idem_key,
                    )
                )
            ).scalar_one()
        await self.write_audit(
            action="action_intent.submitted",
            entity_type="action_intents",
            entity_id=intent.id,
            context={
                "intent_type": intent_type,
                "actor_kind": actor_kind,
                "agent": actor_agent_id,
                "subject": f"{subject_type}:{subject_id}",
                "correlation_id": str(intent.correlation_id),
            },
        )

        route = decide_route(
            intent_type, actor_kind=actor_kind, pre_approved_by=pre_approved_by
        )
        if route is Route.AUTO:
            if pre_approved_by is not None:
                intent.status = IntentStatus.APPROVED
            await self._execute(intent, executed_by=pre_approved_by or self.actor.user_id)
            return intent

        from src.services.approval_request_service import ApprovalRequestService

        approval = await ApprovalRequestService(self.session, self.actor).submit(
            request_type=f"intent.{intent_type}",
            entity_type=subject_type,
            entity_id=subject_id,
            payload={"intent_id": str(intent.id), **clean_payload},
            rationale=rationale,
            approver_role_required=intent_spec(intent_type).approver_role_required,
            sla_business_days=intent_spec(intent_type).approval_sla_business_days,
        )
        intent.approval_request_id = approval.id
        await self.session.flush()
        return intent

    async def execute_approved(self, intent_id: uuid.UUID) -> ActionIntent:
        peek = (
            await self.session.execute(
                select(
                    ActionIntent.approval_request_id
                ).where(
                    ActionIntent.id == intent_id,
                    ActionIntent.org_id == self.org_id,
                )
            )
        ).scalar_one_or_none()

        wrapper = None
        if peek is not None:
            from src.services.approval_request_service import ApprovalRequestService

            ap_svc = ApprovalRequestService(self.session, self.actor)
            try:
                wrapper = await ap_svc.get(peek, for_update=True)
            except NotFound:
                wrapper = None

        intent = (
            await self.session.execute(
                select(ActionIntent)
                .where(
                    ActionIntent.id == intent_id,
                    ActionIntent.org_id == self.org_id,
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        if intent is None:
            raise NotFound("Action intent not found.")
        if intent.status == IntentStatus.EXECUTED:
            return intent
        if intent.status not in (IntentStatus.PENDING_APPROVAL, IntentStatus.APPROVED):
            raise Conflict(f"Intent is in terminal state {intent.status.value!r}.")

        subject_owner = await self._subject_owner(intent)
        if not approver_may_execute(
            intent.intent_type,
            approver_user_id=self.actor.user_id,
            approver_role=self.actor.role,
            subject_owner_user_id=subject_owner,
            on_behalf_of_user_id=intent.on_behalf_of_user_id,
        ):
            raise Conflict(
                "Actions may be executed only by the record owner, the human "
                "the agent acted for, or a sales manager.",
            )
        if wrapper is not None and wrapper.status == "pending":
            from src.services.approval_request_service import ApprovalRequestService

            await ApprovalRequestService(self.session, self.actor).approve(
                wrapper.id, note="confirmed in-surface"
            )

        intent.status = IntentStatus.APPROVED
        await self._execute(intent, executed_by=self.actor.user_id)

        if intent.approval_request_id is not None:
            from src.services.approval_request_service import ApprovalRequestService

            try:
                await ApprovalRequestService(self.session, self.actor).mark_executed(
                    intent.approval_request_id
                )
            except Conflict:
                pass
        return intent

    async def reject(self, intent_id: uuid.UUID, *, reason: str) -> ActionIntent:
        intent = (
            await self.session.execute(
                select(ActionIntent)
                .where(
                    ActionIntent.id == intent_id, ActionIntent.org_id == self.org_id
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        if intent is None:
            raise NotFound("Action intent not found.")
        if intent.status != IntentStatus.PENDING_APPROVAL:
            raise Conflict(f"Intent is in state {intent.status.value!r}; cannot reject.")
        intent.status = IntentStatus.REJECTED
        intent.error = f"rejected: {reason.strip()}" if reason.strip() else "rejected"
        if intent.agent_decision_id is not None:
            await self._resolve_decision(intent, HitlStatus.REJECTED)
        await self.write_audit(
            action="action_intent.rejected",
            entity_type="action_intents",
            entity_id=intent.id,
            context={"reason": reason[:500], "correlation_id": str(intent.correlation_id)},
        )
        return intent

    async def amend_payload(
        self, intent_id: uuid.UUID, *, changes: dict[str, Any]
    ) -> ActionIntent:
        intent = (
            await self.session.execute(
                select(ActionIntent)
                .where(
                    ActionIntent.id == intent_id, ActionIntent.org_id == self.org_id
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        if intent is None:
            raise NotFound("Action intent not found.")
        if intent.status != IntentStatus.PENDING_APPROVAL:
            raise Conflict(
                f"Intent is in state {intent.status.value!r}; only a pending "
                "draft can be edited."
            )
        editable = _REVIEWER_EDITABLE.get(intent.intent_type)
        if not editable:
            raise Validation(
                f"{intent.intent_type!r} content is not reviewer-editable."
            )
        unknown = set(changes) - set(editable)
        if unknown:
            raise Validation(
                "Only the draft text may be edited — not: "
                + ", ".join(sorted(unknown))
            )
        def _is_real_edit(key: str, value: Any) -> bool:
            current = intent.payload.get(key)
            if isinstance(value, str):
                return bool(value.strip()) and value != current
            if isinstance(value, dict):
                cleaned = {
                    k: v for k, v in value.items()
                    if isinstance(v, str) and v.strip()
                }
                return bool(cleaned) and cleaned != (current or {})
            return False

        effective = {
            k: (
                {sk: sv for sk, sv in v.items() if isinstance(sv, str) and sv.strip()}
                if isinstance(v, dict) else v
            )
            for k, v in changes.items()
            if _is_real_edit(k, v)
        }
        if not effective:
            return intent

        subject_owner = await self._subject_owner(intent)
        if not approver_may_execute(
            intent.intent_type,
            approver_user_id=self.actor.user_id,
            approver_role=self.actor.role,
            subject_owner_user_id=subject_owner,
            on_behalf_of_user_id=intent.on_behalf_of_user_id,
        ):
            raise Conflict(
                "Drafts may be edited only by the record owner, the human "
                "the agent acted for, or a sales manager."
            )

        previous = {k: intent.payload.get(k) for k in effective}
        merged = validate_payload(
            intent.intent_type, {**intent.payload, **effective}
        )
        intent.payload = merged
        if intent.approval_request_id is not None:
            wrapper = (
                await self.session.execute(
                    select(ApprovalRequest).where(
                        ApprovalRequest.id == intent.approval_request_id,
                        ApprovalRequest.org_id == self.org_id,
                    )
                )
            ).scalar_one_or_none()
            if wrapper is not None:
                wrapper.payload = {"intent_id": str(intent.id), **merged}
        await self.write_audit(
            action="action_intent.amended",
            entity_type="action_intents",
            entity_id=intent.id,
            context={
                "fields": sorted(effective),
                "previous": {
                    k: (v[:4000] if isinstance(v, str) else v)
                    for k, v in previous.items()
                },
                "correlation_id": str(intent.correlation_id),
            },
        )
        await self.session.flush()
        return intent

    async def supersede_pending_sends(
        self, *, intent_type: str, opportunity_id: uuid.UUID, reason: str
    ) -> int:
        stale = (
            (
                await self.session.execute(
                    select(ActionIntent)
                    .where(
                        ActionIntent.org_id == self.org_id,
                        ActionIntent.intent_type == intent_type,
                        ActionIntent.subject_id == opportunity_id,
                        ActionIntent.status == IntentStatus.PENDING_APPROVAL,
                    )
                    .with_for_update()
                )
            )
            .scalars()
            .all()
        )
        for it in stale:
            await self.reject(it.id, reason=reason)
            if it.approval_request_id is not None:
                wrapper = (
                    await self.session.execute(
                        select(ApprovalRequest).where(
                            ApprovalRequest.id == it.approval_request_id,
                            ApprovalRequest.org_id == self.org_id,
                        )
                    )
                ).scalar_one_or_none()
                if wrapper is not None and wrapper.status == "pending":
                    wrapper.status = "superseded"
                    wrapper.decided_at = datetime.now(UTC)
                    await self.write_audit(
                        action="approval.superseded",
                        entity_type="approval_requests",
                        entity_id=wrapper.id,
                        context={"reason": reason[:500]},
                    )
        return len(stale)


    async def _execute(self, intent: ActionIntent, *, executed_by: uuid.UUID) -> None:
        handler = {
            "record_meeting_summary": self._handle_record_meeting_summary,
            "create_task": self._handle_create_task,
            "apply_enrichment": self._handle_apply_enrichment,
            "link_meeting_to_deal": self._handle_link_meeting_to_deal,
            "create_cs_handoff": self._handle_create_cs_handoff,
            "request_contract": self._handle_request_contract,
            "apply_contract_executed": self._handle_apply_contract_executed,
            "send_proposal": self._handle_send_proposal,
            "send_follow_up_email": self._handle_send_follow_up_email,
        }[intent.intent_type]
        try:
            async with self.session.begin_nested():
                result = await handler(intent)
        except Exception as exc:
            intent.status = IntentStatus.FAILED
            intent.error = str(exc)[:1000]
            await self.write_audit(
                action="action_intent.failed",
                entity_type="action_intents",
                entity_id=intent.id,
                context={
                    "intent_type": intent.intent_type,
                    "error": str(exc)[:500],
                    "correlation_id": str(intent.correlation_id),
                },
            )
            await self.session.commit()
            raise
        intent.status = IntentStatus.EXECUTED
        intent.result = result
        intent.executed_at = datetime.now(UTC)
        await self.session.flush()
        if intent.agent_decision_id is not None:
            await self._resolve_decision(intent, HitlStatus.APPROVED)
        await self.write_audit(
            action="action_intent.executed",
            entity_type="action_intents",
            entity_id=intent.id,
            context={
                "intent_type": intent.intent_type,
                "executed_by": str(executed_by),
                "result": {k: str(v)[:200] for k, v in (result or {}).items()},
                "undo": intent_spec(intent.intent_type).undo,
                "correlation_id": str(intent.correlation_id),
            },
        )
        await self._notify_requester(intent)

    async def _handle_record_meeting_summary(self, intent: ActionIntent) -> dict[str, Any]:
        p = intent.payload
        transcript = (
            await self.session.execute(
                select(MeetingTranscript).where(
                    MeetingTranscript.id == uuid.UUID(p["transcript_id"]),
                    MeetingTranscript.org_id == self.org_id,
                )
            )
        ).scalar_one_or_none()
        if transcript is None:
            raise NotFound("Transcript not found in this tenant.")
        transcript.summary_json = p["summary"]
        await self.session.flush()
        return {"transcript_id": p["transcript_id"], "summary_persisted": True}

    async def _handle_link_meeting_to_deal(self, intent: ActionIntent) -> dict[str, Any]:
        from src.models.activity_transcript import Activity, ActivityType

        p = intent.payload
        transcript_id = uuid.UUID(p["transcript_id"])
        opp_id = uuid.UUID(p["opportunity_id"])
        from src.services.opportunity_service import OpportunityService

        opp = await OpportunityService(self.session, self.actor).get(opp_id)
        account_id = uuid.UUID(p["account_id"]) if p.get("account_id") else None
        if account_id is not None:
            await self.assert_account_visible(account_id)
            if account_id != opp.account_id:
                raise Validation(
                    "account_id does not belong to this opportunity.",
                    details={"opportunity_id": str(opp_id), "account_id": str(account_id)},
                )
        contact_ids = [uuid.UUID(c) for c in (p.get("contact_ids") or [])]
        for cid in contact_ids:
            await self.assert_contact_on_account(cid, opp.account_id, label="Meeting contact")
        primary_contact_id = (
            uuid.UUID(p["primary_contact_id"]) if p.get("primary_contact_id") else None
        )
        if primary_contact_id is not None:
            await self.assert_contact_on_account(
                primary_contact_id, opp.account_id, label="Primary contact"
            )

        transcript = (
            await self.session.execute(
                select(MeetingTranscript).where(
                    MeetingTranscript.id == transcript_id,
                    MeetingTranscript.org_id == self.org_id,
                )
            )
        ).scalar_one_or_none()
        if transcript is None:
            raise NotFound("Transcript not found in this tenant.")

        existing = (
            await self.session.execute(
                select(Activity).where(
                    Activity.transcript_id == transcript_id,
                    Activity.org_id == self.org_id,
                )
            )
        ).scalars().first()
        contact_for_row = primary_contact_id or (contact_ids[0] if contact_ids else None)
        if existing is not None:
            existing.opportunity_id = opp_id
            existing.account_id = account_id
            existing.contact_id = contact_for_row
            activity = existing
        else:
            activity = Activity(
                org_id=self.org_id,
                activity_type=ActivityType.MEETING,
                subject="Meeting (auto-anchored by the Scribe)",
                occurred_at=transcript.recorded_at,
                account_id=account_id,
                contact_id=contact_for_row,
                opportunity_id=opp_id,
                participants=transcript.participants,
                transcript_id=transcript_id,
                owner_user_id=self.actor.user_id,
                owner_role=self.actor.role,
                extracted_by_agent=True,
            )
            self.session.add(activity)
        await self.session.flush()
        return {
            "activity_id": str(activity.id),
            "opportunity_id": str(opp_id),
            "superseded": existing is not None,
        }

    async def _handle_request_contract(self, intent: ActionIntent) -> dict[str, Any]:
        from src.integrations import clm_outbound
        from src.models.account import Account
        from src.services.opportunity_service import OpportunityService

        p = intent.payload
        opp_id = uuid.UUID(p["opportunity_id"])
        opp = await OpportunityService(self.session, self.actor).get(opp_id)
        account = (
            await self.session.execute(
                select(Account).where(
                    Account.id == opp.account_id, Account.org_id == self.org_id
                )
            )
        ).scalar_one_or_none()
        value = Decimal(str(p["contract_value"])) if p.get("contract_value") else opp.tcv_amount
        currency = p.get("contract_currency") or opp.tcv_currency
        result = await clm_outbound.request_contract(
            opportunity_short_id=opp.short_id,
            account_name=account.name if account else "",
            value=value,
            currency=currency,
        )
        opp.clm_request_id = result.clm_request_id
        opp.contract_status = "requested"
        opp.contract_value = value
        opp.contract_currency = currency
        opp.contract_last_sync_ts = datetime.now(UTC)
        await self.session.flush()
        return {"clm_request_id": result.clm_request_id, "opportunity_id": str(opp_id)}

    async def _handle_apply_contract_executed(
        self, intent: ActionIntent
    ) -> dict[str, Any]:
        from src.models.opportunity import CloseOutcome, Opportunity

        p = intent.payload
        contract_id = p["contract_id"]
        clm_request_id = p.get("clm_request_id")

        opp = None
        if clm_request_id:
            opp = (
                await self.session.execute(
                    select(Opportunity).where(
                        Opportunity.org_id == self.org_id,
                        Opportunity.clm_request_id == clm_request_id,
                        Opportunity.is_deleted.is_(False),
                    )
                )
            ).scalars().first()
        if opp is None:
            opp = (
                await self.session.execute(
                    select(Opportunity).where(
                        Opportunity.org_id == self.org_id,
                        Opportunity.contract_id == contract_id,
                        Opportunity.is_deleted.is_(False),
                    )
                )
            ).scalars().first()
        if opp is None:
            await self.write_audit(
                action="clm.executed_unmatched",
                entity_type="opportunities",
                entity_id=None,
                context={
                    "contract_id": contract_id,
                    "clm_request_id": clm_request_id,
                    "reason": "no_opportunity_matched",
                },
            )
            return {"matched": False, "contract_id": contract_id}

        if opp.contract_id == contract_id and opp.close_outcome == CloseOutcome.WON:
            return {
                "matched": True,
                "already_applied": True,
                "opportunity_id": str(opp.id),
            }

        opp.contract_id = contract_id
        if p.get("contract_number"):
            opp.contract_number = p["contract_number"]
        if p.get("contract_value"):
            opp.contract_value = Decimal(str(p["contract_value"]))
        if p.get("contract_currency"):
            opp.contract_currency = p["contract_currency"]
        if p.get("effective_date"):
            opp.contract_effective_date = date.fromisoformat(str(p["effective_date"]))
        if p.get("expiration_date"):
            opp.contract_expiration_date = date.fromisoformat(str(p["expiration_date"]))
        if p.get("renewal_date"):
            opp.contract_renewal_date = date.fromisoformat(str(p["renewal_date"]))
        opp.contract_status = "executed"
        opp.contract_last_sync_ts = datetime.now(UTC)
        await self.session.flush()

        from src.services.booked_amount import SOURCE_CLM_CONTRACT
        from src.services.opportunity_service import OpportunityService

        await OpportunityService(self.session, self.actor).close_won(
            opp.id,
            provisional=False,
            reasons=["Contract executed in CLM"],
            system_authority="clm_executed",
            won_amount=opp.contract_value,
            won_currency=opp.contract_currency,
            won_amount_source=SOURCE_CLM_CONTRACT,
        )
        return {
            "matched": True,
            "opportunity_id": str(opp.id),
            "contract_id": contract_id,
        }

    async def _handle_create_cs_handoff(self, intent: ActionIntent) -> dict[str, Any]:
        from src.models.customer_success_handoff import CustomerSuccessHandoff
        from src.services.opportunity_service import OpportunityService

        p = intent.payload
        opp_id = uuid.UUID(p["opportunity_id"])
        account_id = uuid.UUID(p["account_id"])
        opp = await OpportunityService(self.session, self.actor).get(opp_id)
        await self.assert_account_visible(account_id)
        if account_id != opp.account_id:
            raise Validation(
                "account_id does not belong to this opportunity.",
                details={"opportunity_id": str(opp_id), "account_id": str(account_id)},
            )

        existing = (
            await self.session.execute(
                select(CustomerSuccessHandoff).where(
                    CustomerSuccessHandoff.opportunity_id == opp_id,
                    CustomerSuccessHandoff.org_id == self.org_id,
                )
            )
        ).scalars().first()
        if existing is not None:
            existing.summary = p.get("summary")
            existing.evidence_refs = list(intent.evidence_refs or [])
            existing.source_intent_id = intent.id
            handoff = existing
        else:
            handoff = CustomerSuccessHandoff(
                org_id=self.org_id,
                opportunity_id=opp_id,
                account_id=account_id,
                from_owner_user_id=opp.owner_user_id,
                summary=p.get("summary"),
                evidence_refs=list(intent.evidence_refs or []),
                source_intent_id=intent.id,
            )
            self.session.add(handoff)
        await self.session.flush()
        return {
            "cs_handoff_id": str(handoff.id),
            "opportunity_id": str(opp_id),
            "superseded": existing is not None,
        }

    async def _handle_apply_enrichment(self, intent: ActionIntent) -> dict[str, Any]:
        from src.models.account import RevenueBand
        from src.services.account_service import AccountService
        from src.services.industry_type_resolver import (
            industry_name,
            resolve_industry_type_id,
        )

        p = intent.payload
        account = await AccountService(self.session, self.actor).get(
            uuid.UUID(str(p["account_id"]))
        )
        ignored: dict[str, Any] = {}
        prior_industry = await industry_name(self.session, account.industry_type_id)
        prior = {"industry": prior_industry,
                 "revenue_band": account.revenue_band.value if account.revenue_band else None}
        applied: dict[str, Any] = {}
        if p.get("industry") and not is_unusable_enrichment_value(str(p["industry"])):
            resolved_id = await resolve_industry_type_id(self.session, str(p["industry"]))
            if resolved_id is not None:
                account.industry_type_id = resolved_id
                applied["industry"] = await industry_name(self.session, resolved_id)
        if p.get("revenue_band") and not is_unusable_enrichment_value(str(p["revenue_band"])):
            band = coerce_revenue_band(p["revenue_band"])
            if band is not None:
                account.revenue_band = band
                applied["revenue_band"] = band.value
            else:
                ignored["revenue_band"] = str(p["revenue_band"])[:120]
        if p.get("employee_count") is not None:
            prior["employee_count"] = account.employee_count
            account.employee_count = int(p["employee_count"])
            applied["employee_count"] = account.employee_count

        applied_intel = await self._store_account_intelligence(intent, account, p)
        if applied_intel:
            applied["intelligence"] = applied_intel

        await self.session.flush()
        result: dict[str, Any] = {
            "account_id": str(account.id), "applied": applied, "prior": prior,
        }
        if ignored:
            result["ignored"] = ignored
        return result

    async def _store_account_intelligence(
        self, intent: ActionIntent, account: Any, p: dict[str, Any],
    ) -> dict[str, Any]:
        from datetime import UTC, datetime

        from sqlalchemy import select as _select

        from src.models.account_intelligence import AccountIntelligence

        makers = [m for m in (p.get("decision_makers") or []) if isinstance(m, dict)]
        news = [n for n in (p.get("recent_news") or []) if isinstance(n, dict)]
        sources = [str(u) for u in (p.get("sources") or []) if str(u).strip()]
        if not (makers or news or sources):
            return {}

        row = (
            await self.session.execute(
                _select(AccountIntelligence)
                .where(AccountIntelligence.org_id == self.org_id)
                .where(AccountIntelligence.account_id == account.id)
            )
        ).scalar_one_or_none()
        if row is None:
            row = AccountIntelligence(org_id=self.org_id, account_id=account.id)
            self.session.add(row)
        row.decision_makers = makers
        row.recent_news = news
        row.sources = sources
        row.web_search_used = bool(p.get("web_search_used"))
        row.captured_at = datetime.now(UTC)
        row.source_agent = intent.actor_agent_id
        row.agent_decision_id = intent.agent_decision_id
        await self.session.flush()
        return {
            "decision_makers": len(makers),
            "recent_news": len(news),
            "sources": len(sources),
            "web_search_used": row.web_search_used,
        }

    async def _handle_create_task(self, intent: ActionIntent) -> dict[str, Any]:
        p = intent.payload
        if p["entity_type"] == "opportunities":
            from src.services.opportunity_service import OpportunityService

            await OpportunityService(self.session, self.actor).get(
                uuid.UUID(p["entity_id"])
            )
        elif p["entity_type"] == "leads":
            from src.services.lead_service import LeadService

            await LeadService(self.session, self.actor).get(
                uuid.UUID(p["entity_id"])
            )
        if p.get("owner_user_id"):
            from src.models.user import User

            await self.assert_in_org(
                User, uuid.UUID(p["owner_user_id"]), label="Task owner"
            )
        ai = ActionItem(
            org_id=self.org_id,
            description=p["title"],
            owner_user_id=uuid.UUID(p["owner_user_id"]) if p.get("owner_user_id") else None,
            due_date=date.fromisoformat(p["due_date"]) if p.get("due_date") else None,
            opportunity_id=uuid.UUID(p["entity_id"])
            if p["entity_type"] == "opportunities"
            else None,
            lead_id=uuid.UUID(p["entity_id"]) if p["entity_type"] == "leads" else None,
            source_activity_id=uuid.UUID(p["source_activity_id"])
            if p.get("source_activity_id")
            else None,
            status=ActionItemStatus.OPEN,
        )
        self.session.add(ai)
        await self.session.flush()
        return {"action_item_id": str(ai.id)}

    async def _handle_send_proposal(self, intent: ActionIntent) -> dict[str, Any]:
        from src.models.quote import Quote, QuoteStatus
        from src.services.opportunity_service import OpportunityService

        p = intent.payload
        quote = (
            await self.session.execute(
                select(Quote).where(
                    Quote.id == uuid.UUID(p["quote_id"]),
                    Quote.org_id == self.org_id,
                )
            )
        ).scalar_one_or_none()
        if quote is None:
            raise NotFound("Quote not found in this tenant.")
        opp_id = uuid.UUID(p["opportunity_id"])
        if quote.opportunity_id != opp_id or (
            intent.subject_id is not None and intent.subject_id != opp_id
        ):
            raise Validation(
                "Quote does not belong to this intent's deal — a proposal is "
                "only sent for its own opportunity.",
                details={
                    "quote_id": str(quote.id),
                    "quote_opportunity_id": str(quote.opportunity_id),
                    "intent_opportunity_id": str(opp_id),
                },
            )
        opp = await OpportunityService(self.session, self.actor).get(opp_id)
        contact = (
            await self.session.execute(
                select(Contact).where(
                    Contact.id == uuid.UUID(p["to_contact_id"]),
                    Contact.org_id == self.org_id,
                )
            )
        ).scalar_one_or_none()
        if contact is None:
            raise NotFound("Recipient contact not found in this tenant.")
        await self.assert_recipient_connected(contact, opp)

        from src.models.account import Account
        from src.models.organization import Organization
        from src.models.user import User
        from src.services.email_rules import Attachment, proposal_bodies
        from src.services.email_service import EmailService
        from src.services.quote_pdf import quote_pdf_filename, render_quote_pdf
        from src.services.quote_service import QuoteService

        account = (
            await self.session.execute(
                select(Account).where(Account.id == opp.account_id)
            )
        ).scalar_one_or_none()
        org = (
            await self.session.execute(
                select(Organization).where(Organization.id == self.org_id)
            )
        ).scalar_one_or_none()
        owner = (
            await self.session.execute(
                select(User).where(User.id == opp.owner_user_id)
            )
        ).scalar_one_or_none() if opp.owner_user_id else None
        owner_name = (
            f"{owner.first_name} {owner.last_name}".strip() if owner else None
        )
        account_name = account.name if account else "your organisation"
        org_name = org.name if org else "Pinacca"
        quote_ref = opp.short_id

        attach = bool(p.get("attach_document", True))
        pdf_name = quote_pdf_filename(quote_ref, quote.version) if attach else None
        pdf_bytes = None
        if attach:
            try:
                ctx = await QuoteService(
                    self.session, self.actor
                ).document_render_context(
                    quote, sections=p.get("document_sections") or None
                )
                pdf_bytes = render_quote_pdf(**ctx)
            except Exception as exc:
                raise Conflict(
                    f"Could not render the proposal PDF — nothing was sent. ({str(exc)[:200]})",
                ) from exc

        bodies = proposal_bodies(
            body_markdown=p["body_markdown"],
            account_name=account_name,
            quote_number=quote_ref,
            quote_version=quote.version,
            amount=quote.amount,
            currency=quote.currency,
            validity_until=quote.validity_until,
            sender_name=owner_name,
            attachment_name=pdf_name,
            attachment_bytes=len(pdf_bytes) if pdf_bytes else None,
        )

        try:
            outcome = await EmailService(self.session, self.actor).send(
                to_address=contact.email,
                subject=p["subject"],
                text_body=bodies.text,
                html_body=wrap(title=p["subject"], body_html=bodies.html),
                purpose="send_proposal",
                reply_to=owner.email if owner else None,
                reply_to_name=owner_name,
                from_name=owner_name or org_name,
                attachments=(
                    [Attachment(filename=pdf_name, content=pdf_bytes)]
                    if pdf_bytes and pdf_name
                    else []
                ),
                send_as=owner.email if owner else None,
                entity_type="quotes",
                entity_id=quote.id,
                context={"opportunity_id": str(opp.id), "quote_version": quote.version},
            )
        except Exception as exc:
            raise Conflict(
                "Org email is not connected or the send failed — the approved "
                f"proposal was NOT sent. ({str(exc)[:200]})",
            ) from exc

        quote.status = QuoteStatus.SENT
        quote.sent_at = datetime.now(UTC)
        await self.session.flush()
        return {
            "sent_to": contact.email,
            "message_id": outcome.message_id,
            "quote_id": str(quote.id),
            "attachment": pdf_name,
            "delivered": outcome.delivered,
            "channel": outcome.channel_source,
            **({"delivery_note": outcome.note} if outcome.note else {}),
        }

    async def _handle_send_follow_up_email(self, intent: ActionIntent) -> dict[str, Any]:
        from src.services.opportunity_service import OpportunityService

        p = intent.payload
        contact = (
            await self.session.execute(
                select(Contact).where(
                    Contact.id == uuid.UUID(p["to_contact_id"]),
                    Contact.org_id == self.org_id,
                )
            )
        ).scalar_one_or_none()
        if contact is None:
            raise NotFound("Recipient contact not found in this tenant.")
        opp_ref = p.get("opportunity_id") or intent.subject_id
        if opp_ref is not None:
            opp = await OpportunityService(self.session, self.actor).get(
                uuid.UUID(str(opp_ref))
            )
            await self.assert_recipient_connected(contact, opp)

        import re as _re

        body = p["body_markdown"]
        if _re.search(r"\[\s*your\s+name\s*\]", body, flags=_re.IGNORECASE):
            from src.models.user import User

            sender = (
                await self.session.get(User, intent.on_behalf_of_user_id)
                if intent.on_behalf_of_user_id
                else None
            )
            sender_name = (
                f"{sender.first_name} {sender.last_name}".strip()
                if sender is not None
                else ""
            ) or "The Pinacca team"
            body = _re.sub(
                r"\[\s*your\s+name\s*\]", sender_name, body, flags=_re.IGNORECASE
            )

        from src.models.user import User as _User
        from src.services.email_service import EmailService

        sender_user = (
            await self.session.execute(
                select(_User).where(_User.id == (intent.on_behalf_of_user_id
                                                 or self.actor.user_id))
            )
        ).scalar_one_or_none()
        sender_display = (
            f"{sender_user.first_name} {sender_user.last_name}".strip()
            if sender_user else None
        )

        html_body, _ = message(
            title=p["subject"],
            heading=p["subject"],
            paragraphs=_paragraphs(body),
        )
        try:
            outcome = await EmailService(self.session, self.actor).send(
                to_address=contact.email,
                subject=p["subject"],
                text_body=body,
                html_body=html_body,
                purpose="send_follow_up_email",
                reply_to=sender_user.email if sender_user else None,
                reply_to_name=sender_display,
                from_name=sender_display,
                send_as=sender_user.email if sender_user else None,
                entity_type="action_intents",
                entity_id=intent.id,
                context={"opportunity_id": str(opp_ref) if opp_ref else None},
            )
        except Exception as exc:
            raise Conflict(
                "Org email is not connected or the send failed — the approved "
                "draft was NOT sent. Connect email in Settings or copy the "
                f"draft manually. ({str(exc)[:200]})",
            ) from exc
        return {
            "sent_to": contact.email,
            "message_id": outcome.message_id,
            "citations": p.get("citations", []),
            "delivered": outcome.delivered,
            "channel": outcome.channel_source,
            **({"delivery_note": outcome.note} if outcome.note else {}),
        }


    async def _subject_owner(self, intent: ActionIntent) -> uuid.UUID | None:
        if intent.subject_type == "opportunities" and intent.subject_id is not None:
            opp = (
                await self.session.execute(
                    select(Opportunity.owner_user_id).where(
                        Opportunity.id == intent.subject_id,
                        Opportunity.org_id == self.org_id,
                    )
                )
            ).scalar_one_or_none()
            return opp
        return intent.on_behalf_of_user_id

    async def _resolve_decision(self, intent: ActionIntent, status: HitlStatus) -> None:
        decision = (
            await self.session.execute(
                select(AgentDecision).where(
                    AgentDecision.id == intent.agent_decision_id,
                    AgentDecision.org_id == self.org_id,
                )
            )
        ).scalar_one_or_none()
        if decision is not None and decision.hitl_status == HitlStatus.PENDING:
            decision.hitl_status = status
            decision.hitl_decided_by_user_id = self.actor.user_id
            decision.hitl_decided_at = datetime.now(UTC)
            await self.session.flush()

    async def _notify_requester(self, intent: ActionIntent) -> None:
        from src.services.notification_service import NotificationService

        from src.services.audit_rules import intent_label

        title = intent_label(intent.intent_type)
        try:
            await NotificationService(self.session, self.actor).enqueue(
                recipient_user_id=intent.on_behalf_of_user_id,
                channel=NotificationChannel.IN_APP,
                title=title,
                body=(
                    f"{title}"
                    f"{' by ' + intent.actor_agent_id if intent.actor_agent_id else ''}. "
                    f"Evidence and audit are linked (correlation "
                    f"{str(intent.correlation_id)[:8]}…)."
                ),
                linked_entity_type=intent.subject_type,
                linked_entity_id=intent.subject_id,
            )
        except Exception as exc:
            log.warning("action_engine.notify_failed", error=str(exc))
