
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import and_, not_, or_, select

from src.core.exceptions import Conflict, NotFound, PermissionDenied, Validation
from src.models.approval_request import REQUEST_STATUSES, ApprovalRequest
from src.services.base import TenantScopedService, humanize_role

_ROLE_RANK = {
    "sales_rep": 0, "pre_sales": 0, "marketing_lead": 0, "sales_ops": 0,
    "delivery_pmo_user": 0, "restricted_partner": 0,
    "sales_manager": 1,
    "exec": 2, "org_admin": 2,
    "super_admin": 3,
}


def _can_approve(actor_role: str, required_role: str) -> bool:
    return _ROLE_RANK.get(actor_role, 0) >= _ROLE_RANK.get(required_role, 0)


class ApprovalRequestService(TenantScopedService):


    async def submit(
        self,
        *,
        request_type: str,
        entity_type: str,
        entity_id: uuid.UUID | None,
        payload: dict[str, Any],
        rationale: str,
        approver_role_required: str = "sales_manager",
        sla_business_days: int = 5,
    ) -> ApprovalRequest:
        if not rationale or not rationale.strip():
            raise Validation("Rationale is required.")
        if approver_role_required not in _ROLE_RANK:
            raise Validation(f"Unknown approver_role_required: {approver_role_required!r}.")
        now = datetime.now(UTC)
        sla_due_at = now + timedelta(days=int(sla_business_days * 1.4))
        req = ApprovalRequest(
            org_id=self.org_id,
            request_type=request_type,
            entity_type=entity_type,
            entity_id=entity_id,
            payload=payload or {},
            rationale=rationale.strip(),
            status="pending",
            approver_role_required=approver_role_required,
            requested_by_user_id=self.actor.user_id,
            requested_at=now,
            sla_due_at=sla_due_at,
        )
        self.session.add(req)
        await self.session.flush()
        await self.write_audit(
            action="approval.submitted",
            entity_type="approval_requests",
            entity_id=req.id,
            context={
                "request_type": request_type,
                "target_entity_type": entity_type,
                "target_entity_id": str(entity_id) if entity_id else None,
            },
        )
        return req

    async def _is_agent_proposed_intent(self, req: ApprovalRequest) -> bool:
        if not req.request_type.startswith("intent."):
            return False
        intent_id = (req.payload or {}).get("intent_id")
        if not intent_id:
            return False
        from src.models.action_intent import ActionIntent

        intent = (
            await self.session.execute(
                select(ActionIntent)
                .where(ActionIntent.org_id == self.org_id)
                .where(ActionIntent.id == uuid.UUID(str(intent_id)))
            )
        ).scalar_one_or_none()
        return intent is not None and intent.actor_kind == "agent"


    def _visibility_predicate(self):
        from sqlalchemy import exists

        from src.models.action_intent import ActionIntent

        mine = ApprovalRequest.requested_by_user_id == self.actor.user_id
        if self.actor.is_restricted_partner:
            return mine
        on_my_behalf = exists(
            select(ActionIntent.id)
            .where(ActionIntent.approval_request_id == ApprovalRequest.id)
            .where(ActionIntent.on_behalf_of_user_id == self.actor.user_id)
        )
        rank = _ROLE_RANK.get(self.actor.role, 0)
        eligible_roles = [r for r, rk in _ROLE_RANK.items() if rk <= rank]
        approver_branch = ApprovalRequest.approver_role_required.in_(eligible_roles)
        if rank < 1:
            approver_branch = and_(
                approver_branch,
                not_(ApprovalRequest.request_type.like("intent.%")),
            )
        return or_(mine, on_my_behalf, approver_branch)

    async def list_requests(
        self,
        *,
        status: str | None = None,
        request_type: str | None = None,
        limit: int = 100,
    ) -> list[ApprovalRequest]:
        stmt = (
            select(ApprovalRequest)
            .where(ApprovalRequest.org_id == self.org_id)
            .where(self._visibility_predicate())
            .order_by(ApprovalRequest.requested_at.desc())
            .limit(limit)
        )
        if status:
            if status not in REQUEST_STATUSES:
                raise Validation(f"Unknown status {status!r}.")
            stmt = stmt.where(ApprovalRequest.status == status)
        if request_type:
            stmt = stmt.where(ApprovalRequest.request_type == request_type)
        return list((await self.session.execute(stmt)).scalars().all())

    async def get(
        self, request_id: uuid.UUID, *, for_update: bool = False
    ) -> ApprovalRequest:
        stmt = (
            select(ApprovalRequest)
            .where(ApprovalRequest.org_id == self.org_id)
            .where(ApprovalRequest.id == request_id)
        )
        if for_update:
            stmt = stmt.with_for_update()
        req = (await self.session.execute(stmt)).scalar_one_or_none()
        if req is None:
            raise NotFound("Approval request not found.")
        return req

    async def pending_count_for_actor(self) -> int:
        stmt = (
            select(ApprovalRequest)
            .where(ApprovalRequest.org_id == self.org_id)
            .where(ApprovalRequest.status == "pending")
            .where(self._visibility_predicate())
        )
        rows = list((await self.session.execute(stmt)).scalars().all())
        return sum(1 for r in rows if _can_approve(self.actor.role, r.approver_role_required))


    async def _assert_decide_authority(self, req: ApprovalRequest) -> None:
        if self.actor.is_restricted_partner:
            raise PermissionDenied("Restricted partners cannot decide approvals.")
        if req.request_type.startswith("intent."):
            intent_id = (req.payload or {}).get("intent_id")
            if not intent_id:
                raise PermissionDenied("Malformed intent approval wrapper.")
            from src.models.action_intent import ActionIntent

            intent = (
                await self.session.execute(
                    select(ActionIntent)
                    .where(ActionIntent.org_id == self.org_id)
                    .where(ActionIntent.id == uuid.UUID(str(intent_id)))
                )
            ).scalar_one_or_none()
            if intent is None or intent.approval_request_id != req.id:
                raise PermissionDenied(
                    "This request is not the intent's own approval wrapper.",
                )
            is_manager_plus = _ROLE_RANK.get(self.actor.role, 0) >= 1
            served_human = (
                self.actor.user_id == req.requested_by_user_id
                or self.actor.user_id == intent.on_behalf_of_user_id
            )
            if not is_manager_plus and not served_human:
                raise PermissionDenied(
                    "Agent-proposed work is decided by the human it serves "
                    "or a manager — not by peers.",
                )
            return
        if not _can_approve(self.actor.role, req.approver_role_required):
            raise PermissionDenied(
                f"The {humanize_role(self.actor.role)} role cannot decide this "
                f"request; requires {humanize_role(req.approver_role_required)} or higher.",
            )

    async def approve(
        self, request_id: uuid.UUID, *, note: str | None = None,
    ) -> ApprovalRequest:
        req = await self.get(request_id, for_update=True)
        if req.status != "pending":
            raise Conflict(f"Cannot approve a request in status {req.status!r}.")
        await self._assert_decide_authority(req)
        if req.requested_by_user_id == self.actor.user_id:
            if not await self._is_agent_proposed_intent(req):
                raise PermissionDenied("You cannot approve your own request.")
        req.status = "approved"
        req.decided_by_user_id = self.actor.user_id
        req.decided_at = datetime.now(UTC)
        req.decision_note = (note or "").strip() or None
        await self.write_audit(
            action="approval.approved",
            entity_type="approval_requests",
            entity_id=req.id,
            context={"request_type": req.request_type, "note": req.decision_note},
        )
        return req

    async def reject(
        self, request_id: uuid.UUID, *, note: str,
    ) -> ApprovalRequest:
        req = await self.get(request_id, for_update=True)
        if req.status != "pending":
            raise Conflict(f"Cannot reject a request in status {req.status!r}.")
        await self._assert_decide_authority(req)
        if not note or not note.strip():
            raise Validation("Rejection note is required.")
        req.status = "rejected"
        req.decided_by_user_id = self.actor.user_id
        req.decided_at = datetime.now(UTC)
        req.decision_note = note.strip()
        await self.write_audit(
            action="approval.rejected",
            entity_type="approval_requests",
            entity_id=req.id,
            context={"request_type": req.request_type, "note": req.decision_note},
        )
        return req

    async def cancel(self, request_id: uuid.UUID) -> ApprovalRequest:
        req = await self.get(request_id, for_update=True)
        if req.status != "pending":
            raise Conflict(f"Cannot cancel a request in status {req.status!r}.")
        if req.requested_by_user_id != self.actor.user_id and self.actor.role not in (
            "org_admin", "super_admin",
        ):
            raise PermissionDenied("Only the requester or an admin may cancel.")
        req.status = "cancelled"
        req.decided_by_user_id = self.actor.user_id
        req.decided_at = datetime.now(UTC)
        await self.write_audit(
            action="approval.cancelled",
            entity_type="approval_requests",
            entity_id=req.id,
            context={"request_type": req.request_type},
        )
        return req

    async def mark_executed(self, request_id: uuid.UUID) -> ApprovalRequest:
        req = await self.get(request_id, for_update=True)
        if req.status not in ("approved", "executed"):
            raise Conflict(
                f"Only approved requests can be executed; status is {req.status!r}.",
            )
        if req.status == "approved":
            req.status = "executed"
            req.executed_at = datetime.now(UTC)
            await self.write_audit(
                action="approval.executed",
                entity_type="approval_requests",
                entity_id=req.id,
                context={"request_type": req.request_type},
            )
        return req
