
from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.exceptions import NotFound, PermissionDenied
from src.models.opportunity import CloseOutcome, OppHeat, Opportunity
from src.models.sister_partner import SisterCompany
from src.services.base import ActorContext as Actor
from src.services.base import TenantScopedService
from src.services.booked_amount import SOURCE_SISTER_CO, booked_amount
from src.services.opportunity_service import OpportunityService


class SisterCompanyService(TenantScopedService):

    def __init__(self, session: AsyncSession, actor: Actor) -> None:
        super().__init__(session, actor)
        self._opp_svc = OpportunityService(session, actor)

    async def mark_pass_through(
        self,
        opportunity_id: uuid.UUID,
        *,
        sister_company_id: uuid.UUID,
    ) -> Opportunity:
        if self.actor.role not in ("org_admin", "super_admin", "sales_manager"):
            raise PermissionDenied(
                "Only org_admin or sales_manager can flag opportunities as pass-through."
            )

        opp = await self._opp_svc.get(opportunity_id)
        if opp is None:
            raise NotFound(f"Opportunity {opportunity_id} not found in scope.")

        sc = (await self.session.execute(
            select(SisterCompany)
            .where(SisterCompany.id == sister_company_id)
            .where(SisterCompany.org_id == self.actor.org_id)
        )).scalar_one_or_none()
        if sc is None:
            raise NotFound(f"SisterCompany {sister_company_id} not found in scope.")

        opp.is_pass_through = True
        opp.pass_through_sister_company_id = sister_company_id
        await self.session.flush()
        return opp

    async def auto_close_won(
        self,
        opportunity_id: uuid.UUID,
        *,
        sister_co_won_at: datetime,
        sister_co_tcv: Decimal | None = None,
        sister_co_reference: str | None = None,
    ) -> Opportunity:
        if self.actor.role not in ("org_admin", "super_admin", "sales_manager",
                                   "delivery_pmo_user", "delivery_pmo_system"):
            raise PermissionDenied(
                "Only sister-co orchestration roles can trigger auto_close_won."
            )

        opp = await self._opp_svc.get(opportunity_id)
        if opp is None:
            raise NotFound(f"Opportunity {opportunity_id} not found in scope.")

        if not opp.is_pass_through:
            raise PermissionDenied(
                f"Opportunity {opp.short_id} is not flagged as pass-through. "
                "Set is_pass_through first via mark_pass_through()."
            )

        if opp.close_outcome is not None:
            return opp

        reported = (
            sister_co_tcv
            if sister_co_tcv is not None and sister_co_tcv > Decimal("0")
            else None
        )

        opp = await self._opp_svc.close_won(
            opportunity_id=opp.id,
            provisional=True,
            won_amount=reported,
            won_amount_source=SOURCE_SISTER_CO,
        )

        if sister_co_won_at is not None:
            opp.close_outcome_at = sister_co_won_at
        opp.heat = OppHeat.HOT
        await self.session.flush()
        return opp

    async def dashboard_rows(self) -> list[dict]:
        opps, _ = await self._opp_svc.list(limit=10_000)

        by_sc: dict[uuid.UUID, dict] = {}
        for o in opps:
            if not o.is_pass_through:
                continue
            sc_id = o.pass_through_sister_company_id
            if sc_id is None:
                continue
            row = by_sc.setdefault(sc_id, {
                "sister_company_id": str(sc_id),
                "count": 0,
                "open_tcv": Decimal("0"),
                "won_tcv": Decimal("0"),
                "lost_tcv": Decimal("0"),
            })
            row["count"] += 1
            tcv = booked_amount(o).amount or Decimal("0")
            if o.close_outcome in (CloseOutcome.WON.value,
                                    CloseOutcome.WON_PROVISIONAL.value):
                row["won_tcv"] += tcv
            elif o.close_outcome == CloseOutcome.LOST.value:
                row["lost_tcv"] += tcv
            else:
                row["open_tcv"] += tcv

        return [
            {**r, "open_tcv": str(r["open_tcv"]), "won_tcv": str(r["won_tcv"]),
             "lost_tcv": str(r["lost_tcv"])}
            for r in by_sc.values()
        ]
