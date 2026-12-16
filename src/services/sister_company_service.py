"""Sister-company / pass-through opportunity orchestration.

V&R §8.15 — FR-SC-01, FR-SC-02, FR-SC-03.

The Pinacca story:
  When a sister company (e.g., an overseas sister company referring a deal to Pinacca US) wins
  a deal that we attributed-revenue-share with, the StaffMind marks the linked
  opportunity as "won by sister-co" so it shows up in our totals but is
  attributed to the right rep. This service owns that flow.

Iron Rules:
  IR-4 — all reads route through OpportunityService.list (scope-aware)
  IR-5 — auto-close decisions go via HITL (this is financially material)
  IR-8 — degraded-mode default: if the sister-co system is unreachable,
         the auto-close request is queued, not silently lost.
"""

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
    """FR-SC-01 / FR-SC-02 / FR-SC-03 orchestration.

    Scoping: every method is org-scoped via TenantScopedService.
    Writers: only org_admin or sales_manager can flip is_pass_through (FR-SC-01)
              or trigger auto_close_won (FR-SC-02).
    """

    def __init__(self, session: AsyncSession, actor: Actor) -> None:
        super().__init__(session, actor)
        self._opp_svc = OpportunityService(session, actor)

    # ------------------------------------------------------------------
    # FR-SC-01 — Pass-Through Flag
    # ------------------------------------------------------------------
    async def mark_pass_through(
        self,
        opportunity_id: uuid.UUID,
        *,
        sister_company_id: uuid.UUID,
    ) -> Opportunity:
        """FR-SC-01 — flag an opportunity as pass-through to a sister company.

        Writes:
          opportunity.is_pass_through = True
          opportunity.pass_through_sister_company_id = <id>

        Authorization: org_admin / sales_manager only.
        """
        if self.actor.role not in ("org_admin", "super_admin", "sales_manager"):
            raise PermissionDenied(
                "Only org_admin or sales_manager can flag opportunities as pass-through."
            )

        # IR-4: scoped get
        opp = await self._opp_svc.get(opportunity_id)
        if opp is None:
            raise NotFound(f"Opportunity {opportunity_id} not found in scope.")

        # Verify the sister-company belongs to the same tenant.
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

    # ------------------------------------------------------------------
    # FR-SC-02 — Auto Close-Won propagation
    # ------------------------------------------------------------------
    async def auto_close_won(
        self,
        opportunity_id: uuid.UUID,
        *,
        sister_co_won_at: datetime,
        sister_co_tcv: Decimal | None = None,
        sister_co_reference: str | None = None,
    ) -> Opportunity:
        """FR-SC-02 — when the sister company wins the underlying engagement,
        propagate the won status to the linked StaffMind opportunity. The opportunity
        is set to close_outcome=WON_PROVISIONAL (pending sister-co reconciliation).

        IR-5: financially material — routes through OpportunityService.close_won
              (provisional=True -> WON_PROVISIONAL) which owns the HITL gate,
              audit-trail, forecast recompute, and downstream Claim/Delivery-PMO
              hand-off triggers. Direct field mutations would bypass all of that,
              so they are forbidden here.
        """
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
            # Idempotent — already closed.
            return opp

        # The sister company's reported figure is an OUTCOME, so it goes in
        # `won_amount` — not over `tcv_amount`, which is what this used to do.
        # Overwriting the estimate to record the outcome destroyed the number
        # the forecast had been built on, so "what did we think this was worth"
        # became unanswerable for exactly the deals where it mattered most.
        # This was the clearest evidence that the platform needed a captured
        # won amount at all.
        reported = (
            sister_co_tcv
            if sister_co_tcv is not None and sister_co_tcv > Decimal("0")
            else None
        )

        # IR-5: hand off to OpportunityService.close_won — it owns HITL,
        # audit log, forecast upsert, SOW auto-fetch, and Delivery-PMO push.
        # The amount rides along so the forecast recompute inside close_won
        # sees it, which is what the pre-close mutation was reaching for.
        opp = await self._opp_svc.close_won(
            opportunity_id=opp.id,
            provisional=True,
            won_amount=reported,
            # Currency omitted: the sister-co feed reports an amount only, so
            # it is the pursuit currency by default. Guessing another would be
            # an FX error invented out of nothing.
            won_amount_source=SOURCE_SISTER_CO,
        )

        # Preserve the sister-co's actual won timestamp (close_won stamps now()).
        if sister_co_won_at is not None:
            opp.close_outcome_at = sister_co_won_at
        opp.heat = OppHeat.HOT
        await self.session.flush()
        return opp

    # ------------------------------------------------------------------
    # FR-SC-03 — Dashboard surface
    # ------------------------------------------------------------------
    async def dashboard_rows(self) -> list[dict]:
        """FR-SC-03 — per-sister-company roll-up of pass-through opportunities.

        Used by /reports/sister-company-dashboard.
        """
        # IR-4: scoped via OpportunityService.list which already applies scope.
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
            # Won-scoped ⇒ the resolver. NOTE the branch below compares
            # `close_outcome` against enum .value STRINGS, so with an
            # ORM-loaded enum the won branch never matches and every won deal
            # falls into `open_tcv` (pending.md §4 — pre-existing, not fixed
            # here because correcting it MOVES reported numbers and is its own
            # decision). Routing the amount now means that fix lands correct.
            tcv = booked_amount(o).amount or Decimal("0")
            if o.close_outcome in (CloseOutcome.WON.value,
                                    CloseOutcome.WON_PROVISIONAL.value):
                row["won_tcv"] += tcv
            elif o.close_outcome == CloseOutcome.LOST.value:
                row["lost_tcv"] += tcv
            else:
                row["open_tcv"] += tcv

        # Stringify decimals for JSON response.
        return [
            {**r, "open_tcv": str(r["open_tcv"]), "won_tcv": str(r["won_tcv"]),
             "lost_tcv": str(r["lost_tcv"])}
            for r in by_sc.values()
        ]
