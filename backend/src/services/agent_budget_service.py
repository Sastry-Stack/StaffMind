
from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select

from src.core.exceptions import BudgetExceeded, NotFound, PermissionDenied
from src.models.organization import Organization
from src.services.base import TenantScopedService

_BUDGET_VIEWER_ROLES: frozenset[str] = frozenset({
    "org_admin", "super_admin", "exec", "sales_ops", "marketing_lead", "sales_manager",
})


class AgentBudgetService(TenantScopedService):
    async def check_can_spend(self, *, est_cost_usd: Decimal | None = None) -> Decimal:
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
