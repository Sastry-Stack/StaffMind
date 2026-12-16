"""Agent cost ceiling — Phase 2a follow-up closure.

Spec: §06.20 agent-acceptance-gates, Organization.ai_budget_usd /
ai_spent_usd, Iron Rule 9 ("complete" means budget-bounded).

Every AgentBase.run wraps the LLM call with `check_and_charge` so:
  1. Pre-call: confirm spent < budget. If not, raise BudgetExceeded
     (HTTP 402) without consuming any LLM tokens.
  2. Post-call: increment `ai_spent_usd` by the LLM response's
     `cost_usd`. Audit-logged.

Concurrent safety: uses `SELECT ... FOR UPDATE` so two agents starting
at the same edge of budget cannot both succeed and over-spend.
"""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select

from src.core.exceptions import BudgetExceeded, NotFound, PermissionDenied
from src.models.organization import Organization
from src.services.base import TenantScopedService

# Roles permitted to read the org's AI budget. Confirmed via RBAC test sweep
# (scripts/rbac_test_sweep.py) that sales_rep / restricted_partner / pre_sales
# / delivery_pmo_system were leaking the budget figure — this set closes that.
_BUDGET_VIEWER_ROLES: frozenset[str] = frozenset({
    "org_admin", "super_admin", "exec", "sales_ops", "marketing_lead", "sales_manager",
})


class AgentBudgetService(TenantScopedService):
    async def check_can_spend(self, *, est_cost_usd: Decimal | None = None) -> Decimal:
        """Pre-flight check. Returns the remaining budget. Raises
        `BudgetExceeded` if `spent + est >= budget`. If `est_cost_usd` is
        None, only `spent >= budget` is rejected (don't pre-charge)."""
        stmt = (
            select(Organization)
            .where(Organization.id == self.org_id)
            .with_for_update()
        )
        org = (await self.session.execute(stmt)).scalar_one_or_none()
        if org is None:
            raise NotFound("Organization not found.")
        remaining = org.ai_budget_usd - org.ai_spent_usd
        if remaining <= 0:
            raise BudgetExceeded(
                "AI budget exhausted for this org.",
                details={
                    "budget_usd": str(org.ai_budget_usd),
                    "spent_usd": str(org.ai_spent_usd),
                    "remaining_usd": str(remaining),
                },
            )
        if est_cost_usd is not None and remaining - est_cost_usd < 0:
            raise BudgetExceeded(
                "Estimated cost exceeds remaining budget.",
                details={
                    "remaining_usd": str(remaining),
                    "estimated_usd": str(est_cost_usd),
                },
            )
        return remaining

    async def assert_within_budget(self) -> None:
        """Read-only pre-flight for consumers that gate on the shared org AI
        ceiling WITHOUT charging (the interactive runtime agents — Ask StaffMind,
        the Analyst — whose per-turn cost isn't yet metered). Raises
        BudgetExceeded (HTTP 402) when the org has already spent its budget, so
        zeroing an org's ``ai_budget_usd`` is a real kill-switch for every AI
        surface. Unlike ``check_can_spend`` this takes NO row lock — a
        pre-flight that will not charge must not serialize concurrent turns on
        the org row for the whole (multi-second) model call."""
        org = (
            await self.session.execute(
                select(Organization).where(Organization.id == self.org_id)
            )
        ).scalar_one_or_none()
        if org is None:
            raise NotFound("Organization not found.")
        if org.ai_budget_usd - org.ai_spent_usd <= 0:
            raise BudgetExceeded(
                "AI budget exhausted for this org.",
                details={
                    "budget_usd": str(org.ai_budget_usd),
                    "spent_usd": str(org.ai_spent_usd),
                },
            )

    async def charge(self, *, cost_usd: Decimal, agent_id: str) -> None:
        """Post-call: increment `ai_spent_usd`. Audit-logged. Idempotent
        with respect to the `SELECT FOR UPDATE` row lock from
        check_can_spend (which the caller holds for the transaction)."""
        stmt = (
            select(Organization)
            .where(Organization.id == self.org_id)
            .with_for_update()
        )
        org = (await self.session.execute(stmt)).scalar_one_or_none()
        if org is None:
            raise NotFound("Organization not found.")
        org.ai_spent_usd = org.ai_spent_usd + cost_usd
        await self.session.flush()
        await self.write_audit(
            action="agent.budget_charged",
            entity_type="organizations",
            entity_id=org.id,
            context={
                "agent_id": agent_id,
                "cost_usd": str(cost_usd),
                "new_spent_total_usd": str(org.ai_spent_usd),
                "budget_usd": str(org.ai_budget_usd),
            },
        )

    async def status(self) -> dict[str, str]:
        # Role gate — financial/operational data, restrict to leadership +
        # ops + admin roles. Same restriction the cockpit UI already enforces
        # client-side; backend now matches.
        if self.actor.role not in _BUDGET_VIEWER_ROLES:
            raise PermissionDenied(
                "Reading AI budget requires a leadership, ops, or admin role.",
                details={"actor_role": self.actor.role, "required_any_of": sorted(_BUDGET_VIEWER_ROLES)},
            )
        org = (await self.session.execute(
            select(Organization).where(Organization.id == self.org_id)
        )).scalar_one_or_none()
        if org is None:
            raise NotFound("Organization not found.")
        return {
            "budget_usd": str(org.ai_budget_usd),
            "spent_usd": str(org.ai_spent_usd),
            "remaining_usd": str(org.ai_budget_usd - org.ai_spent_usd),
        }
