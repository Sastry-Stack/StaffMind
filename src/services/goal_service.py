"""Goal / Aspiration service. Spec: §05.08, §04.6.

Iron Rule 4 — all three layers enforced (tenancy + region via account JOIN
+ restricted-partner via Goal.account_id). Goals inherit their scope from
the owning account (goals_aspirations has no own region column).
"""

from __future__ import annotations

import uuid
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import aliased

from src.core.exceptions import NotFound
from src.models.account import Account
from src.models.goal import GoalAspiration, GoalStatus, OpportunityGoalTag
from src.models.opportunity import CloseOutcome, Opportunity
from src.services.base import TenantScopedService


class GoalService(TenantScopedService):
    async def list(
        self,
        *,
        account_id: uuid.UUID | None = None,
        fiscal_year: int | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[GoalAspiration], int]:
        # Iron Rule 4 — tenancy + region (via account JOIN) + restricted-partner.
        stmt = select(GoalAspiration).where(GoalAspiration.org_id == self.org_id)
        cnt = select(func.count(GoalAspiration.id)).where(GoalAspiration.org_id == self.org_id)
        if self.is_region_scoped:
            acct = aliased(Account)
            stmt = stmt.join(acct, acct.id == GoalAspiration.account_id).where(
                self.region_predicate(acct.region_id)
            )
            acct2 = aliased(Account)
            cnt = cnt.join(acct2, acct2.id == GoalAspiration.account_id).where(
                self.region_predicate(acct2.region_id)
            )
        stmt = await self.apply_restricted_partner_scope(stmt, GoalAspiration.account_id)
        cnt = await self.apply_restricted_partner_scope(cnt, GoalAspiration.account_id)
        if account_id is not None:
            stmt = stmt.where(GoalAspiration.account_id == account_id)
            cnt = cnt.where(GoalAspiration.account_id == account_id)
        if fiscal_year is not None:
            stmt = stmt.where(GoalAspiration.fiscal_year == fiscal_year)
            cnt = cnt.where(GoalAspiration.fiscal_year == fiscal_year)
        stmt = stmt.order_by(GoalAspiration.created_at.desc()).limit(limit).offset(offset)
        items = (await self.session.execute(stmt)).scalars().all()
        total = int((await self.session.execute(cnt)).scalar_one() or 0)
        return list(items), total

    async def create(
        self,
        *,
        account_id: uuid.UUID,
        name: str,
        target_currency: str,
        fiscal_year: int,
        target_tcv: Decimal | None = None,
    ) -> GoalAspiration:
        # Iron Rule 4 write-side — account must be visible to actor.
        await self.assert_account_visible(account_id)
        if self.is_region_scoped:
            acct_region = (await self.session.execute(
                select(Account.region_id)
                .where(Account.org_id == self.org_id)
                .where(Account.id == account_id)
            )).scalar_one_or_none()
            if not self.region_allows(acct_region):
                from src.core.exceptions import PermissionDenied
                raise PermissionDenied(
                    "Cannot create a goal on an out-of-region account.",
                )
        goal = GoalAspiration(
            org_id=self.org_id,
            account_id=account_id,
            name=name,
            target_tcv=target_tcv,
            target_currency=target_currency,
            fiscal_year=fiscal_year,
        )
        self.session.add(goal)
        await self.session.flush()
        await self.write_audit(
            action="goal.created", entity_type="goals_aspirations",
            entity_id=goal.id, context={"name": name},
        )
        return goal

    async def update(
        self,
        goal_id: uuid.UUID,
        *,
        name: str | None = None,
        target_currency: str | None = None,
        fiscal_year: int | None = None,
        target_tcv: Decimal | None = None,
        clear_target_tcv: bool = False,
    ) -> GoalAspiration:
        """Edit a goal's own fields (name / target / fiscal year) — same
        visibility gate as create/get (account must be visible; out-of-
        region refused). Tagging opportunities and won/pipeline rollup are
        untouched by this — a goal being edited doesn't move anything it's
        tagged to."""
        goal = await self.get(goal_id)
        before = {
            "name": goal.name, "target_tcv": str(goal.target_tcv) if goal.target_tcv else None,
            "target_currency": goal.target_currency, "fiscal_year": goal.fiscal_year,
        }
        if name is not None:
            goal.name = name
        if target_currency is not None:
            goal.target_currency = target_currency
        if fiscal_year is not None:
            goal.fiscal_year = fiscal_year
        if clear_target_tcv:
            goal.target_tcv = None
        elif target_tcv is not None:
            goal.target_tcv = target_tcv
        await self.session.flush()
        await self.write_audit(
            action="goal.updated", entity_type="goals_aspirations",
            entity_id=goal.id, context={"before": before, "name": goal.name},
        )
        return goal

    async def get(self, goal_id: uuid.UUID) -> GoalAspiration:
        # Iron Rule 4 — tenancy + region (via account JOIN) + restricted-partner.
        stmt = (
            select(GoalAspiration)
            .where(GoalAspiration.org_id == self.org_id)
            .where(GoalAspiration.id == goal_id)
        )
        if self.is_region_scoped:
            acct = aliased(Account)
            stmt = stmt.join(acct, acct.id == GoalAspiration.account_id).where(
                self.region_predicate(acct.region_id)
            )
        stmt = await self.apply_restricted_partner_scope(stmt, GoalAspiration.account_id)
        goal = (await self.session.execute(stmt)).scalar_one_or_none()
        if goal is None:
            raise NotFound("Goal not found.")
        return goal

    async def rollup(self, goal_id: uuid.UUID) -> dict[str, Decimal | int]:
        """Per goal: target, won_to_date, provisional_won, in_pipeline, gap.
        The .get() call enforces region + restricted-partner; only opportunities
        the actor can see are aggregated."""
        goal = await self.get(goal_id)
        target = goal.target_tcv or Decimal("0")

        # Tagged opportunities — scope through opportunity service contract.
        opps_stmt = (
            select(Opportunity)
            .join(OpportunityGoalTag, OpportunityGoalTag.opportunity_id == Opportunity.id)
            .where(OpportunityGoalTag.goal_id == goal.id)
            .where(Opportunity.org_id == self.org_id)
            .where(Opportunity.is_deleted.is_(False))
        )
        opps_stmt = self.apply_region_scope(opps_stmt, Opportunity.region_id)
        opps_stmt = self.apply_ownership_scope(opps_stmt, Opportunity.owner_user_id)
        opps_stmt = await self.apply_restricted_partner_scope(
            opps_stmt, Opportunity.account_id
        )
        opps = (await self.session.execute(opps_stmt)).scalars().all()

        from src.services import revenue_formulas as rf
        from src.services.booked_amount import booked_amount

        won_to_date = Decimal("0")
        provisional_won = Decimal("0")
        open_pairs: list[tuple[Decimal | None, int | None]] = []
        for o in opps:
            # The won branches resolve through `booked_amount` (a captured
            # final amount beats the pursuit estimate); the OPEN branch keeps
            # `tcv_amount`, because an open deal has no outcome to book and the
            # estimate is the only honest input to weighted pipeline.
            #
            # NOTE the rollup is single-currency by construction (it feeds
            # `rf.gap` against one target) — a pre-existing limitation this
            # change does not widen: `booked.currency` is not consulted here
            # for the same reason `o.tcv_currency` never was.
            booked = booked_amount(o)
            if o.close_outcome == CloseOutcome.WON:
                if booked.amount is None:
                    continue
                won_to_date += booked.amount
            elif o.close_outcome == CloseOutcome.WON_PROVISIONAL:
                if booked.amount is None:
                    continue
                provisional_won += booked.amount
            elif o.close_outcome is None and o.has_promise:
                if o.tcv_amount is None:
                    continue
                open_pairs.append((o.tcv_amount, o.probability_pct))
        in_pipeline = rf.weighted_pipeline(open_pairs)

        # Library gap (§I #9): target - FIRM bookings. Provisional and
        # pipeline are their own columns — this was the third of five
        # conflicting gap formulas (CTO-REVIEW-V1 C-1).
        gap = rf.gap(target, won_to_date)
        return {
            "target": target,
            "won_to_date": won_to_date,
            "provisional_won": provisional_won,
            "in_pipeline": in_pipeline,
            "gap": gap,
            "tagged_opportunities": len(opps),
        }

    async def set_status(self, goal_id: uuid.UUID, status: GoalStatus) -> GoalAspiration:
        self.require_role("sales_manager", "exec", "org_admin", "super_admin")
        goal = await self.get(goal_id)
        prior = goal.status
        goal.status = status
        await self.write_audit(
            action="goal.status_changed",
            entity_type="goals_aspirations",
            entity_id=goal.id,
            context={"prior": prior.value, "new": status.value},
        )
        return goal
