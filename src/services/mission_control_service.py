"""Mission Control — the leadership surface's composer (MISSION-007).

A COMPOSITION LAYER, by law: every block is the verbatim output of a
specialist — the Revenue Controller's read and movement, the Deal Coach's
worry ranking, the approval store's pending judgments, the snapshot and
integration-health state. Nothing here computes revenue, risk, or ranking;
where data does not exist yet, the block says so honestly (no fake charts,
no placeholders).

Leadership-gated: reps have Today; Mission Control is the portfolio room.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select

from src.core.exceptions import PermissionDenied
from src.core.logging import get_logger
from src.services.base import TenantScopedService
from src.services.mission_control_rules import build_forecast_brief, categorize_approvals

log = get_logger(__name__)

_MODE_BY_ROLE = {
    "exec": "executive",
    "super_admin": "executive",
    "sales_manager": "manager",
    "org_admin": "revops",
    "sales_ops": "revops",
}

_STAFFMIND_PROMPTS = {
    "executive": [
        "How likely are we to hit plan?",
        "Which deal worries you most?",
        "What changed since Monday?",
        "What should I intervene on?",
    ],
    "manager": [
        "Which deals need coaching this week?",
        "What changed on my team's book?",
        "Which commitments are overdue?",
        "Draft a coaching task for my riskiest deal.",
    ],
    "revops": [
        "Explain the latest revenue review's evidence.",
        "What changed between the last two snapshots?",
        "Which approvals are past SLA?",
        "What data looks stale?",
    ],
}


class MissionControlService(TenantScopedService):
    async def briefing(self) -> dict[str, Any]:
        mode = _MODE_BY_ROLE.get(self.actor.role)
        if mode is None:
            raise PermissionDenied(
                "Mission Control is the leadership surface — your day lives "
                "in Today.",
            )
        now = datetime.now(UTC)
        movement = await self._movement()
        review = await self._controller_read()
        worries = await self._coach_worries()
        approvals = await self._approval_bottlenecks(now)
        customers = await self._customer_attention()
        autonomous = await self._autonomous_ops()

        blocks: dict[str, Any] = {
            "movement": movement,
            "controller_read": review,
            "top_risks": {
                "coach_worries": worries,  # the Coach's own ranking, verbatim
                "controller_insights": (review or {}).get("insights", []),
            },
            "approval_bottlenecks": approvals,
            "customer_attention": customers,
            "autonomous_ops": autonomous,
            "forecast_call_brief": build_forecast_brief(
                movement,
                (review or {}).get("insights", []),
                worries,
            ),
            "staffmind_prompts": _STAFFMIND_PROMPTS[mode],
        }
        if mode == "executive":
            blocks["scenario_bands"] = {
                "available": False,
                "note": "P10/P50/P90 bands await the forecast-snapshot ledger "
                "(RD §G.6) — shown honestly as unavailable, never faked.",
            }
        if mode == "revops":
            blocks["machine_health"] = await self._machine_health()

        await self.write_audit(
            action="mission_control.briefed",
            entity_type="revenue_reviews",
            entity_id=None,
            context={"mode": mode, "blocks": sorted(blocks.keys())},
        )
        return {"mode": mode, "as_of": now.isoformat(), "blocks": blocks}

    # ── Sources (verbatim consumption) ───────────────────────────────────

    async def _movement(self) -> dict[str, Any]:
        from src.services.revenue_controller_service import RevenueControllerService

        return await RevenueControllerService(self.session, self.actor).movement()

    async def _controller_read(self) -> dict[str, Any] | None:
        from src.services.revenue_controller_service import RevenueControllerService

        rc = RevenueControllerService(self.session, self.actor)
        review = await rc.latest_review()
        if review is None:
            review = await rc.review(trigger="mission_control")
        return {
            "id": str(review.id),
            "narrative": review.narrative,
            "insights": review.insights,
            "evidence_refs": review.evidence_refs,
            "reviewed_at": review.created_at.isoformat() if review.created_at else None,
            "fiscal_year": review.fiscal_year,
        }

    async def _coach_worries(self) -> list[dict[str, Any]]:
        from src.services.deal_coach_service import DealCoachService

        return await DealCoachService(self.session, self.actor).worry_ranking(limit=5)

    async def _customer_attention(self) -> dict[str, Any]:
        """The post-Won book from the Customer Workspace portfolio (MVP-4):
        customers needing attention, renewals in-window/at-risk, open
        expansion — relayed verbatim, never recomputed. Scope IS the view
        (a manager sees their region's customers)."""
        from src.services.customer_workspace_service import CustomerWorkspaceService

        p = await CustomerWorkspaceService(self.session, self.actor).portfolio()
        return {
            "needs_attention": p["customers_needing_attention"],
            "renewals_in_window": p["renewals_in_window"],
            "expansion_opportunities": p["expansion_opportunities"],
            "scanned": p["scanned"],
            "truncated": p["truncated"],
        }

    async def _approval_bottlenecks(self, now: datetime) -> list[dict[str, Any]]:
        from src.services.approval_request_service import ApprovalRequestService

        rows = await ApprovalRequestService(self.session, self.actor).list_requests(
            status="pending", limit=25
        )
        return categorize_approvals(
            [
                {
                    "id": r.id,
                    "request_type": r.request_type,
                    "sla_due_at": r.sla_due_at,
                    "entity_type": r.entity_type,
                    "entity_id": str(r.entity_id) if r.entity_id else None,
                    "rationale": r.rationale,
                }
                for r in rows
            ],
            now=now,
        )

    async def _autonomous_ops(self) -> dict[str, Any]:
        """The latest overnight autonomous cycle (MVP-5) — relayed verbatim.
        Honest absence when no cycle has run yet."""
        from src.services.autonomous_ops_service import AutonomousOpsService

        svc = AutonomousOpsService(self.session, self.actor)
        latest = await svc.latest()
        if latest is None:
            return {"available": False,
                    "note": "No autonomous operating cycle has run yet."}
        return {
            "available": True,
            "as_of": latest.created_at.isoformat() if latest.created_at else None,
            "narrative": latest.narrative,
            "summary": latest.summary,
            "escalations": latest.escalations,
            "changed_since_prev": latest.changed_since_prev,
            "evidence_refs": list(latest.evidence_refs or [])[:10],
        }

    async def _machine_health(self) -> dict[str, Any]:
        """RevOps: is the machine honest? Snapshot freshness + integration
        circuit states — read verbatim; honest absences for feeds that
        don't exist yet (actuals reconciliation, CLM queues)."""
        from src.models.agent_decision import IntegrationHealth
        from src.models.revenue_review import RevenueSnapshot

        latest_snap = (
            await self.session.execute(
                select(RevenueSnapshot)
                .where(RevenueSnapshot.org_id == self.org_id)
                .order_by(RevenueSnapshot.created_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        integrations = (
            (
                await self.session.execute(
                    select(IntegrationHealth).where(
                        IntegrationHealth.org_id == self.org_id
                    )
                )
            )
            .scalars()
            .all()
        )
        return {
            "latest_snapshot_at": latest_snap.created_at.isoformat()
            if latest_snap and latest_snap.created_at
            else None,
            "integrations": [
                {
                    "name": ih.integration_name,
                    "circuit_state": ih.circuit_state.value,
                    "last_failure_at": ih.last_failure_at.isoformat()
                    if ih.last_failure_at
                    else None,
                }
                for ih in integrations
            ],
            "absent_honestly": [
                "actuals reconciliation queue (PMO feed not yet live — 006 §8)",
                "CLM unmatched-contract queue (webhook integration not yet live — 006 §2)",
            ],
        }
