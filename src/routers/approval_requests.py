"""FR-AP-* — Approval requests HTTP routes."""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Query, status
from pydantic import BaseModel, Field

from src.core.deps import CurrentActor, DbSession
from src.services.approval_request_service import ApprovalRequestService

router = APIRouter(prefix="/api/v1/approval-requests", tags=["approval-requests"])


class ApprovalSubmitRequest(BaseModel):
    request_type: str = Field(..., min_length=1, max_length=50)
    entity_type: str = Field(..., min_length=1, max_length=40)
    entity_id: uuid.UUID | None = None
    payload: dict[str, Any] = Field(default_factory=dict)
    rationale: str = Field(..., min_length=1, max_length=2000)
    approver_role_required: str = Field(default="sales_manager", min_length=1, max_length=40)


class ApprovalDecisionRequest(BaseModel):
    note: str | None = None
    # 005 §6 Approve-with-edit: reviewer-edited human-text fields (e.g. the
    # follow-up email's subject/body). Applied to the wrapped intent BEFORE
    # approval+execution; the engine whitelists which fields are editable and
    # audits the change. Only meaningful for `intent.*` requests.
    edited_payload: dict[str, object] | None = None


class ApprovalRejectionRequest(BaseModel):
    note: str = Field(..., min_length=1, max_length=2000)


class ApprovalResponse(BaseModel):
    id: str
    request_type: str
    entity_type: str
    entity_id: str | None
    payload: dict[str, Any]
    rationale: str
    status: str
    approver_role_required: str
    requested_by_user_id: str
    requested_at: str
    sla_due_at: str
    decided_by_user_id: str | None
    decided_at: str | None
    decision_note: str | None
    executed_at: str | None


def _to_response(r: Any) -> ApprovalResponse:
    return ApprovalResponse(
        id=str(r.id),
        request_type=r.request_type,
        entity_type=r.entity_type,
        entity_id=str(r.entity_id) if r.entity_id else None,
        payload=r.payload or {},
        rationale=r.rationale,
        status=r.status,
        approver_role_required=r.approver_role_required,
        requested_by_user_id=str(r.requested_by_user_id),
        requested_at=r.requested_at.isoformat(),
        sla_due_at=r.sla_due_at.isoformat(),
        decided_by_user_id=str(r.decided_by_user_id) if r.decided_by_user_id else None,
        decided_at=r.decided_at.isoformat() if r.decided_at else None,
        decision_note=r.decision_note,
        executed_at=r.executed_at.isoformat() if r.executed_at else None,
    )


@router.post("", response_model=ApprovalResponse, status_code=status.HTTP_201_CREATED)
async def submit_approval(
    actor: CurrentActor, session: DbSession, body: ApprovalSubmitRequest,
) -> ApprovalResponse:
    svc = ApprovalRequestService(session, actor)
    req = await svc.submit(
        request_type=body.request_type,
        entity_type=body.entity_type,
        entity_id=body.entity_id,
        payload=body.payload,
        rationale=body.rationale,
        approver_role_required=body.approver_role_required,
    )
    return _to_response(req)


@router.get("", response_model=list[ApprovalResponse])
async def list_approvals(
    actor: CurrentActor, session: DbSession,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    request_type: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[ApprovalResponse]:
    svc = ApprovalRequestService(session, actor)
    rows = await svc.list_requests(
        status=status_filter, request_type=request_type, limit=limit,
    )
    return [_to_response(r) for r in rows]


@router.get("/pending-for-me", response_model=dict[str, int])
async def pending_for_me(
    actor: CurrentActor, session: DbSession,
) -> dict[str, int]:
    """Count of pending requests the current actor can approve."""
    svc = ApprovalRequestService(session, actor)
    return {"pending_for_me": await svc.pending_count_for_actor()}


@router.get("/{request_id}", response_model=ApprovalResponse)
async def get_approval(
    actor: CurrentActor, session: DbSession, request_id: uuid.UUID,
) -> ApprovalResponse:
    svc = ApprovalRequestService(session, actor)
    return _to_response(await svc.get(request_id))


@router.post("/{request_id}/approve", response_model=ApprovalResponse)
async def approve(
    actor: CurrentActor, session: DbSession, request_id: uuid.UUID,
    body: ApprovalDecisionRequest,
) -> ApprovalResponse:
    svc = ApprovalRequestService(session, actor)
    # 005 §6 Approve-with-edit: apply the reviewer's text edits to the wrapped
    # intent FIRST (whitelisted fields, authority-checked, audited) — if the
    # amendment is invalid nothing gets approved, and what executes below is
    # exactly what the reviewer saw after their edit.
    if body.edited_payload:
        from src.core.exceptions import Validation

        pre = await svc.get(request_id)
        if not (
            pre.request_type.startswith("intent.") and pre.payload.get("intent_id")
        ):
            raise Validation(
                "edited_payload is only supported for engine-intent approvals."
            )
        from src.services.action_engine import ActionEngine

        await ActionEngine(session, actor).amend_payload(
            uuid.UUID(pre.payload["intent_id"]), changes=dict(body.edited_payload)
        )
    approved = await svc.approve(request_id, note=body.note)
    # MISSION-002 (F-01): approving an engine intent EXECUTES it — the
    # approval spine is a control system now, not a recording system.
    if approved.request_type.startswith("intent.") and approved.payload.get("intent_id"):
        from src.services.action_engine import ActionEngine

        await ActionEngine(session, actor).execute_approved(
            uuid.UUID(approved.payload["intent_id"])
        )
    return _to_response(approved)


@router.post("/{request_id}/reject", response_model=ApprovalResponse)
async def reject(
    actor: CurrentActor, session: DbSession, request_id: uuid.UUID,
    body: ApprovalRejectionRequest,
) -> ApprovalResponse:
    svc = ApprovalRequestService(session, actor)
    rejected = await svc.reject(request_id, note=body.note)
    # Keep the intent ledger consistent: a rejected approval rejects its intent
    # (and resolves the linked AgentDecision) — no zombie pending work.
    if rejected.request_type.startswith("intent.") and rejected.payload.get("intent_id"):
        from src.core.exceptions import Conflict as _Conflict
        from src.services.action_engine import ActionEngine

        try:
            await ActionEngine(session, actor).reject(
                uuid.UUID(rejected.payload["intent_id"]),
                reason=body.note or "approval rejected",
            )
        except _Conflict:
            pass  # intent already resolved — idempotent
    return _to_response(rejected)


@router.post("/{request_id}/cancel", response_model=ApprovalResponse)
async def cancel(
    actor: CurrentActor, session: DbSession, request_id: uuid.UUID,
) -> ApprovalResponse:
    svc = ApprovalRequestService(session, actor)
    return _to_response(await svc.cancel(request_id))
