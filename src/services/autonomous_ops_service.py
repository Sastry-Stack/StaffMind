"""Autonomous Revenue Operations — the orchestration composer (MVP-5).

The AI organization that runs the business continuously. This service does NOT
reason on its own: every cycle it CONSUMES the specialists already built —
the Revenue Controller's review + movement, the Customer Workspace portfolio,
the Deal Coach's worry ranking, and the approval store — applies the pure
`autonomous_ops_rules` to decide what escalates (only when impact exceeds
policy), persists ONE operational-cycle memory row (OperationsReview), routes
each escalation to the right people as governed notifications, and audits
everything. Leadership reads the prepared briefing; Ask StaffMind answers from
the memory; Mission Control renders the block.

Composition only (mirrors Mission Control / Today): no new store beyond the
cycle memory, no revenue re-derivation, no risk re-derivation, no bypass of
governance (escalations notify + record; they never mutate business state).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select

from src.core.exceptions import PermissionDenied
from src.models.operations_review import OperationsReview
from src.services import autonomous_ops_rules as rules
from src.services.base import LEADERSHIP_ROLES, TenantScopedService

# persona → the concrete roles that receive its escalations (honest gap:
# customer_success has no backing role yet — those escalations route to the
# subject's owner + CRO instead, handled below).
_PERSONA_ROLES: dict[str, list[str]] = {
    "ceo": ["exec", "super_admin"],
    "cro": ["exec"],
    "vp_sales": ["sales_manager"],
    "sales_manager": ["sales_manager"],
    "customer_success": [],
    "revops": ["org_admin", "sales_ops"],
}
_MAX_NOTIFICATIONS = 40


class AutonomousOpsService(TenantScopedService):
    # ── the continuous operating cycle (run nightly by Celery; on-demand too) ─
    async def run_cycle(
        self, *, trigger: str = "nightly_cadence", fiscal_year: int | None = None
    ) -> OperationsReview:
        """One autonomous operating cycle for this org. Composes the
        specialists, decides escalations, persists memory, routes notifications,
        audits. Returns the persisted OperationsReview."""
        self._gate()
        now = datetime.now(UTC)

        revenue, rev_refs = await self._revenue()
        movement = await self._movement(fiscal_year)
        portfolio = await self._portfolio()
        worries = await self._worries()
        approvals = await self._approvals(now)

        escalations = rules.derive_escalations(
            revenue_metrics=revenue,
            revenue_movement=movement,
            customer_attention=portfolio.get("customers_needing_attention", []),
            renewals=portfolio.get("renewals_in_window", []),
            worries=worries,
            approvals=approvals,
        )
        summary = rules.summarize_operations(
            revenue_metrics=revenue,
            revenue_movement=movement,
            customer_portfolio=portfolio,
            worries=worries,
            approvals=approvals,
            escalations=escalations,
        )
        prev = await self._previous_summary()
        diff = rules.diff_operations(prev, summary)
        narrative = rules.build_narrative(summary, escalations, diff)

        evidence_refs = list(rev_refs)
        evidence_refs += list(movement.get("evidence_refs") or [])
        for e in escalations:
            evidence_refs += list(e.get("evidence") or [])

        review = OperationsReview(
            org_id=self.org_id,
            trigger=trigger,
            fiscal_year=revenue.get("fiscal_year"),
            summary=summary,
            escalations=escalations,
            changed_since_prev=diff,
            narrative=narrative,
            evidence_refs=evidence_refs[:50],
        )
        self.session.add(review)
        await self.session.flush()

        routed = await self._route_escalations(review)

        await self.write_audit(
            action="autonomous_ops.cycle_completed",
            entity_type="operations_reviews",
            entity_id=review.id,
            context={
                "trigger": trigger,
                "escalations": len(escalations),
                "notifications": routed,
                "escalation_codes": summary["escalation_codes"],
            },
        )
        return review

    # ── reads (business memory + prepared briefs) ─────────────────────────
    async def latest(self) -> OperationsReview | None:
        self._gate()
        return (
            await self.session.execute(
                select(OperationsReview)
                .where(OperationsReview.org_id == self.org_id)
                .order_by(OperationsReview.created_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()

    async def history(self, *, limit: int = 30) -> list[OperationsReview]:
        self._gate()
        return list(
            (
                await self.session.execute(
                    select(OperationsReview)
                    .where(OperationsReview.org_id == self.org_id)
                    .order_by(OperationsReview.created_at.desc())
                    .limit(max(1, min(limit, 90)))
                )
            ).scalars().all()
        )

    async def persona_brief(self, persona: str) -> dict[str, Any]:
        """The prepared morning brief for a persona — the latest cycle sliced
        to what that persona should see. Nothing recomputed."""
        self._gate()
        latest = await self.latest()
        if latest is None:
            return {"persona": persona, "prepared": False,
                    "note": "No operational cycle has run yet."}
        view = rules.persona_view(persona, self._as_dict(latest))
        view["prepared"] = True
        view["as_of"] = latest.created_at.isoformat() if latest.created_at else None
        return view

    # ── gate ──────────────────────────────────────────────────────────────
    def _gate(self) -> None:
        if self.actor.role not in (LEADERSHIP_ROLES | {"sales_manager"}):
            raise PermissionDenied(
                "Autonomous Revenue Operations is a leadership surface.",
                details={"role": self.actor.role},
            )

    # ── source consumption (verbatim; never recomputed) ───────────────────
    async def _revenue(self) -> tuple[dict[str, Any], list[str]]:
        from src.services.revenue_controller_service import RevenueControllerService

        rc = RevenueControllerService(self.session, self.actor)
        review = await rc.latest_review() or await rc.review(trigger="autonomous_ops")
        return dict(review.metrics or {}), list(review.evidence_refs or [])

    async def _movement(self, fiscal_year: int | None) -> dict[str, Any]:
        from src.services.revenue_controller_service import RevenueControllerService

        return await RevenueControllerService(self.session, self.actor).movement(
            fiscal_year=fiscal_year
        )

    async def _portfolio(self) -> dict[str, Any]:
        from src.services.customer_workspace_service import CustomerWorkspaceService

        return await CustomerWorkspaceService(self.session, self.actor).portfolio()

    async def _worries(self) -> list[dict[str, Any]]:
        from src.services.deal_coach_service import DealCoachService

        return await DealCoachService(self.session, self.actor).worry_ranking(limit=10)

    async def _approvals(self, now: datetime) -> list[dict[str, Any]]:
        from src.services.approval_request_service import ApprovalRequestService
        from src.services.mission_control_rules import categorize_approvals

        rows = await ApprovalRequestService(self.session, self.actor).list_requests(
            status="pending", limit=50
        )
        return categorize_approvals(
            [
                {
                    "id": r.id,
                    "request_type": r.request_type,
                    "sla_due_at": r.sla_due_at,
                    "entity_type": r.entity_type,
                    "entity_id": str(r.entity_id) if r.entity_id else None,
                }
                for r in rows
            ],
            now=now,
        )

    async def _previous_summary(self) -> dict[str, Any] | None:
        prev = (
            await self.session.execute(
                select(OperationsReview)
                .where(OperationsReview.org_id == self.org_id)
                .order_by(OperationsReview.created_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        return dict(prev.summary or {}) if prev else None

    # ── escalation routing (governed notifications; never mutates business) ─
    async def _route_escalations(self, review: OperationsReview) -> int:
        from src.models.agent_decision import NotificationChannel
        from src.services.notification_service import NotificationService

        notifier = NotificationService(self.session, self.actor)
        sent = 0
        seen: set[tuple[uuid.UUID, str]] = set()
        for e in review.escalations:
            recipients = await self._recipients_for(e)
            for uid in recipients:
                key = (uid, e["code"])
                if key in seen or sent >= _MAX_NOTIFICATIONS:
                    continue
                seen.add(key)
                subject = e.get("subject") or {}
                link_type = subject.get("type")
                link_id = subject.get("id")
                await notifier.enqueue(
                    recipient_user_id=uid,
                    channel=NotificationChannel.IN_APP,
                    title=f"[Ops] {e['code'].replace('_', ' ').title()}",
                    body=f"{e['why']} → {e['suggested_action']}",
                    linked_entity_type=link_type,
                    linked_entity_id=uuid.UUID(str(link_id))
                    if link_id and _is_uuid(link_id) else None,
                )
                sent += 1
        return sent

    async def _recipients_for(self, escalation: dict[str, Any]) -> set[uuid.UUID]:
        from src.models.user import User

        roles: set[str] = set()
        for persona in escalation.get("audience") or []:
            roles.update(_PERSONA_ROLES.get(persona, []))
        recipients: set[uuid.UUID] = set()
        if roles:
            rows = (
                await self.session.execute(
                    select(User.id).where(
                        User.org_id == self.org_id,
                        User.is_active.is_(True),
                        User.role.in_(list(roles)),
                    )
                )
            ).scalars().all()
            recipients.update(rows)
        # The operator who can act: the subject's owner (deal / account).
        owner = await self._subject_owner(escalation.get("subject") or {})
        if owner is not None:
            recipients.add(owner)
        return recipients

    async def _subject_owner(self, subject: dict[str, Any]) -> uuid.UUID | None:
        stype = subject.get("type")
        sid = subject.get("id")
        if not sid or not _is_uuid(sid):
            return None
        sid_u = uuid.UUID(str(sid))
        if stype == "accounts":
            from src.models.account import Account

            return (
                await self.session.execute(
                    select(Account.owner_user_id).where(
                        Account.org_id == self.org_id, Account.id == sid_u
                    )
                )
            ).scalar_one_or_none()
        if stype == "opportunities":
            from src.models.opportunity import Opportunity

            return (
                await self.session.execute(
                    select(Opportunity.owner_user_id).where(
                        Opportunity.org_id == self.org_id, Opportunity.id == sid_u
                    )
                )
            ).scalar_one_or_none()
        return None

    # ── serialization ─────────────────────────────────────────────────────
    def _as_dict(self, review: OperationsReview) -> dict[str, Any]:
        return {
            "id": str(review.id),
            "trigger": review.trigger,
            "fiscal_year": review.fiscal_year,
            "summary": review.summary,
            "escalations": review.escalations,
            "diff": review.changed_since_prev,
            "narrative": review.narrative,
            "evidence_refs": review.evidence_refs,
            "as_of": review.created_at.isoformat() if review.created_at else None,
        }

    def as_dict(self, review: OperationsReview) -> dict[str, Any]:
        return self._as_dict(review)


def _is_uuid(val: Any) -> bool:
    try:
        uuid.UUID(str(val))
        return True
    except (ValueError, AttributeError, TypeError):
        return False
