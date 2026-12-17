# SCOPE-EXEMPT: region layer is not applied to this table by design


from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select

from src.core.exceptions import Conflict, NotFound, PermissionDenied
from src.models.agent_decision import AgentDecision, HitlStatus
from src.services.base import TenantScopedService

_DECIDER_ROLES = frozenset({
    "sales_rep", "pre_sales", "sales_manager",
    "exec", "org_admin", "super_admin",
})

_OVERRIDE_ROLES = frozenset({
    "sales_manager", "exec", "org_admin", "super_admin",
})


def _as_headcount(v: object) -> int | None:
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v if 1 <= v <= 10_000_000 else None
    if isinstance(v, float):
        return int(v) if 1 <= v <= 10_000_000 else None
    if isinstance(v, str):
        import re
        digits = re.sub(r"[,\s]", "", v)
        m = re.fullmatch(r"(?:about|approx\.?|~|over|under)?(\d+)\+?", digits, re.I)
        if m:
            n = int(m.group(1))
            return n if 1 <= n <= 10_000_000 else None
    return None


def _as_records(v: object, text_key: str) -> list[dict]:
    if v is None:
        return []
    items = v if isinstance(v, list) else [v]
    out: list[dict] = []
    for it in items:
        if isinstance(it, dict):
            clean = {k: val for k, val in it.items() if val not in (None, "")}
            if clean:
                out.append(clean)
        elif isinstance(it, str) and it.strip():
            out.append({text_key: it.strip()})
    return out[:25]


_TEXT_FIELD_LIMIT = 2000


def _as_text(v: object) -> str | None:
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, str):
        t = v.strip()
        return t[:_TEXT_FIELD_LIMIT] or None
    if isinstance(v, (int, float)):
        return str(v)
    if isinstance(v, list):
        for item in v:
            got = _as_text(item)
            if got:
                return got
        return None
    return None


def _as_urls(v: object) -> list[str]:
    if v is None:
        return []
    items = v if isinstance(v, list) else [v]
    seen: dict[str, None] = {}
    for it in items:
        if isinstance(it, str) and it.strip():
            seen.setdefault(it.strip(), None)
    return list(seen)[:50]


RESEARCH_ENTITY = "research_subjects"


class AgentDecisionService(TenantScopedService):

    async def _gate_research(self, entity_type: str | None, entity_id: uuid.UUID | None) -> None:
        if entity_type != RESEARCH_ENTITY:
            return
        from src.services.research_service import ResearchService

        await ResearchService(self.session, self.actor).gate_decision(entity_id)

    async def latest_for_entity(
        self,
        *,
        agent_id: str,
        entity_type: str,
        entity_id: uuid.UUID,
    ) -> AgentDecision | None:
        await self._gate_research(entity_type, entity_id)
        stmt = (
            select(AgentDecision)
            .where(AgentDecision.org_id == self.org_id)
            .where(AgentDecision.agent_id == agent_id)
            .where(AgentDecision.linked_entity_type == entity_type)
            .where(AgentDecision.linked_entity_id == entity_id)
            .order_by(AgentDecision.created_at.desc(), AgentDecision.id.desc())
            .limit(1)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def history_for_entity(
        self,
        *,
        agent_id: str,
        entity_type: str,
        entity_id: uuid.UUID,
        limit: int = 10,
    ) -> list[AgentDecision]:
        await self._gate_research(entity_type, entity_id)
        stmt = (
            select(AgentDecision)
            .where(AgentDecision.org_id == self.org_id)
            .where(AgentDecision.agent_id == agent_id)
            .where(AgentDecision.linked_entity_type == entity_type)
            .where(AgentDecision.linked_entity_id == entity_id)
            .order_by(AgentDecision.created_at.desc(), AgentDecision.id.desc())
            .limit(max(1, min(limit, 50)))
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def list_pending(
        self,
        *,
        agent_id: str | None = None,
        entity_type: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[list[AgentDecision], int]:
        stmt = (
            select(AgentDecision)
            .where(AgentDecision.org_id == self.org_id)
            .where(AgentDecision.hitl_status == HitlStatus.PENDING)
        )
        cnt = (
            select(func.count(AgentDecision.id))
            .where(AgentDecision.org_id == self.org_id)
            .where(AgentDecision.hitl_status == HitlStatus.PENDING)
        )
        actor_role = self.actor.role
        if actor_role == "restricted_partner":
            stmt = stmt.where(False)  # type: ignore[arg-type]
            cnt = cnt.where(False)  # type: ignore[arg-type]
        elif actor_role in {"sales_rep", "pre_sales"}:
            owner_token = f"user:{self.actor.user_id}"
            stmt = stmt.where(AgentDecision.triggered_by == owner_token)
            cnt = cnt.where(AgentDecision.triggered_by == owner_token)
        stmt = stmt.where(
            AgentDecision.linked_entity_type.is_distinct_from(RESEARCH_ENTITY)
        )
        cnt = cnt.where(AgentDecision.linked_entity_type.is_distinct_from(RESEARCH_ENTITY))
        if agent_id is not None:
            stmt = stmt.where(AgentDecision.agent_id == agent_id)
            cnt = cnt.where(AgentDecision.agent_id == agent_id)
        if entity_type is not None:
            stmt = stmt.where(AgentDecision.linked_entity_type == entity_type)
            cnt = cnt.where(AgentDecision.linked_entity_type == entity_type)
        stmt = stmt.order_by(AgentDecision.created_at.desc()).limit(limit).offset(offset)
        items = (await self.session.execute(stmt)).scalars().all()
        total = int((await self.session.execute(cnt)).scalar_one() or 0)
        return list(items), total

    async def get(self, decision_id: uuid.UUID) -> AgentDecision:
        d = (await self.session.execute(
            select(AgentDecision)
            .where(AgentDecision.org_id == self.org_id)
            .where(AgentDecision.id == decision_id)
        )).scalar_one_or_none()
        if d is None:
            raise NotFound("Agent decision not found.")
        try:
            await self._gate_research(d.linked_entity_type, d.linked_entity_id)
        except NotFound as exc:
            raise NotFound("Agent decision not found.") from exc
        return d

    async def _assert_not_engine_delegated(self, decision_id: uuid.UUID) -> None:
        from src.models.action_intent import ActionIntent, IntentStatus

        pending = (
            await self.session.execute(
                select(ActionIntent).where(
                    ActionIntent.org_id == self.org_id,
                    ActionIntent.agent_decision_id == decision_id,
                    ActionIntent.status.in_(
                        (IntentStatus.PENDING_APPROVAL, IntentStatus.APPROVED)
                    ),
                )
            )
        ).scalars().first()
        if pending is not None:
            raise Conflict(
                "This agent work executes through its approval request — "
                "decide it under Business Approvals, where approving actually "
                "runs (and lets you edit the draft first).",
                details={"approval_request_id": str(pending.approval_request_id)},
            )

    async def approve(
        self,
        decision_id: uuid.UUID,
        *,
        applied_output: dict[str, Any] | None = None,
    ) -> AgentDecision:
        await self._assert_not_engine_delegated(decision_id)
        decision = await self._transition(
            decision_id,
            new=HitlStatus.APPROVED,
            applied_output=applied_output,
            audit_action="agent.decision_approved",
        )
        if decision.agent_id == "AGT-01":
            await self._execute_enrichment(decision)
        return decision

    async def _execute_enrichment(self, decision: AgentDecision) -> None:
        from src.services.action_engine import ActionEngine

        out = decision.output if isinstance(decision.output, dict) else {}
        account_id = (out.get("_meta") or {}).get("account_id") or (
            str(decision.linked_entity_id) if decision.linked_entity_id else None
        )
        payload = {
            "account_id": account_id,
            "industry": _as_text(out.get("industry")),
            "revenue_band": _as_text(out.get("revenue_band")),
            "employee_count": _as_headcount(out.get("employee_count")),
            "decision_makers": _as_records(out.get("decision_makers"), "name"),
            "recent_news": _as_records(out.get("recent_news"), "headline"),
            "sources": _as_urls(out.get("sources")),
            "web_search_used": bool((out.get("_meta") or {}).get("web_search_used")),
        }
        if account_id is None or not any(
            payload[k] for k in (
                "industry", "revenue_band", "employee_count",
                "decision_makers", "recent_news", "sources",
            )
        ):
            await self.write_audit(
                action="agent.decision_approved_nothing_to_apply",
                entity_type="agent_decisions",
                entity_id=decision.id,
                context={"agent_id": decision.agent_id},
            )
            return
        await ActionEngine(self.session, self.actor).submit(
            intent_type="apply_enrichment",
            actor_kind="agent",
            actor_agent_id=decision.agent_id,
            on_behalf_of_user_id=self.actor.user_id,
            subject_type="accounts",
            subject_id=uuid.UUID(str(account_id)),
            payload=payload,
            evidence_refs=[f"agent_decision:{decision.id}"],
            trigger_ref=f"agent_decision:{decision.id}",
            rationale=decision.rationale or "approved enrichment",
            agent_decision_id=decision.id,
            pre_approved_by=self.actor.user_id,
        )

    async def reject(
        self,
        decision_id: uuid.UUID,
        *,
        reason: str | None = None,
    ) -> AgentDecision:
        return await self._transition(
            decision_id,
            new=HitlStatus.REJECTED,
            applied_output={"reason": reason} if reason else None,
            audit_action="agent.decision_rejected",
        )

    async def override(
        self,
        decision_id: uuid.UUID,
        *,
        new_output: dict[str, Any],
    ) -> AgentDecision:
        if self.actor.role not in _OVERRIDE_ROLES:
            raise PermissionDenied(
                "Override requires sales_manager or above.",
                details={"actor_role": self.actor.role,
                         "required": sorted(_OVERRIDE_ROLES)},
            )
        return await self._transition(
            decision_id,
            new=HitlStatus.OVERRIDDEN,
            applied_output=new_output,
            audit_action="agent.decision_overridden",
        )

    async def _transition(
        self,
        decision_id: uuid.UUID,
        *,
        new: HitlStatus,
        applied_output: dict[str, Any] | None,
        audit_action: str,
    ) -> AgentDecision:
        if self.actor.role not in _DECIDER_ROLES:
            raise PermissionDenied(
                "Your role cannot decide on agent output.",
                details={"actor_role": self.actor.role},
            )
        d = await self.get(decision_id)
        if d.hitl_status != HitlStatus.PENDING:
            raise Conflict(
                f"Decision is in terminal state {d.hitl_status.value!r}; "
                f"cannot transition.",
                details={"current": d.hitl_status.value, "requested": new.value},
            )
        prior = d.hitl_status
        d.hitl_status = new
        d.hitl_decided_by_user_id = self.actor.user_id
        d.hitl_decided_at = datetime.now(UTC)
        if applied_output is not None:
            merged = dict(d.output) if isinstance(d.output, dict) else {}
            merged["_hitl_applied"] = applied_output
            d.output = merged
            from sqlalchemy.orm.attributes import flag_modified
            flag_modified(d, "output")
        await self.session.flush()
        await self.write_audit(
            action=audit_action,
            entity_type="agent_decisions",
            entity_id=d.id,
            context={
                "agent_id": d.agent_id,
                "from": prior.value,
                "to": new.value,
                "decided_by": str(self.actor.user_id),
            },
        )
        return d
