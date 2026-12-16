"""Ledger 4 — Actuals service. RD §H.

Realized revenue, kept in its own table and consumed by reads — never mixed
into Targets / Forecast / BoB rows or their formulas (RD §H separation).

Dual-path (native-autonomous + human-in-the-loop where authority is needed):
  * `record_manual` — a real operator entry, gated to
    delivery_pmo_user / org_admin / super_admin. Reps never write actuals.
  * `ingest_feed` — the automated Delivery/PMO → StaffMind return path under the
    system actor: match-or-audit, idempotent on the unique key.

Both derive fiscal_year/period from `recognized_at` via the ONE fiscal helper
(`fiscal_year_and_period`), honor the org fiscal calendar, and only attach to
a FIRM-WON opportunity (realized revenue exists only for backed wins — a
provisional/verbal win takes no actuals, H-8/RD §C.2). Every write audits. Reads FX-convert through FxRateService and roll month → year via the
Formula Library — this service owns NO revenue formula.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import select

from src.core.exceptions import PermissionDenied, Validation
from src.core.logging import get_logger
from src.models.opportunity import CloseOutcome, Opportunity
from src.models.revenue_actual import RevenueActual
from src.services.base import TenantScopedService
from src.services.revenue_guards import fiscal_year_and_period, fiscal_year_bounds

log = get_logger(__name__)

# Only these roles hand-enter actuals. Reps are refused (403).
_MANUAL_WRITE_ROLES: frozenset[str] = frozenset(
    {"delivery_pmo_user", "org_admin", "super_admin"}
)
# FIRM wins only (H-8 / RD §C.2): a provisional (verbal, unbacked) win must
# never accrue realized revenue — an executed contract would have hard-closed
# the deal via the CLM path first. Actuals against WON_PROVISIONAL are refused
# on the manual path and audited-skipped on the feed path.
_FIRM_WON_OUTCOMES = frozenset({CloseOutcome.WON})


class RevenueActualsService(TenantScopedService):
    async def _start_month(self) -> int:
        from src.services.org_settings_service import OrgSettingsService

        s = await OrgSettingsService(self.session, self.actor).get_settings()
        return int(s.fiscal_year_start_month or 1)

    async def _won_opp(self, opportunity_id: uuid.UUID) -> Opportunity:
        """Scoped fetch (Iron Rule 4 → 404 cross-tenant/region) + firm-Won
        gate. Actuals only exist against firm (backed) wins."""
        from src.services.opportunity_service import OpportunityService

        opp = await OpportunityService(self.session, self.actor).get(opportunity_id)
        if opp.close_outcome not in _FIRM_WON_OUTCOMES:
            raise Validation(
                "Actuals can only be recorded against a firm won opportunity "
                "(realized revenue). This deal is not firm-won — a provisional "
                "win must be backed (contract or governed exception) first.",
                details={"opportunity_id": str(opportunity_id)},
            )
        return opp

    def _period_bounds(self, fiscal_year: int, period: int, start_month: int):
        """[period_start, period_end) for a fiscal month index (1..12)."""
        fy_start, _ = fiscal_year_bounds(fiscal_year, start_month)
        # advance (period-1) months from the fiscal-year start
        month0 = fy_start.month - 1 + (period - 1)
        year = fy_start.year + month0 // 12
        month = month0 % 12 + 1
        start = fy_start.replace(year=year, month=month, day=1)
        # first day of next month
        end_year = year + (1 if month == 12 else 0)
        end_month = 1 if month == 12 else month + 1
        end = start.replace(year=end_year, month=end_month, day=1)
        return start, end

    async def record_manual(
        self,
        *,
        opportunity_id: uuid.UUID,
        amount: Decimal,
        currency: str,
        recognized_at: datetime,
        note: str | None = None,
        source_reference: str | None = None,
    ) -> RevenueActual:
        if self.actor.role not in _MANUAL_WRITE_ROLES:
            raise PermissionDenied(
                "Recording actuals requires delivery_pmo_user, org_admin, or "
                "super_admin.",
                details={
                    "actor_role": self.actor.role,
                    "required_any_of": sorted(_MANUAL_WRITE_ROLES),
                },
            )
        await self._won_opp(opportunity_id)
        start_month = await self._start_month()
        fy, period = fiscal_year_and_period(recognized_at, start_month)
        p_start, p_end = self._period_bounds(fy, period, start_month)
        ref = source_reference or f"manual:{self.actor.user_id}:{recognized_at.isoformat()}"

        row = RevenueActual(
            org_id=self.org_id,
            opportunity_id=opportunity_id,
            fiscal_year=fy,
            fiscal_period=period,
            period_start=p_start,
            period_end=p_end,
            amount=amount,
            currency=currency.upper(),
            source="manual",
            source_reference=ref,
            recognized_at=recognized_at,
            entered_by_user_id=self.actor.user_id,
            note=note,
        )
        self.session.add(row)
        await self.session.flush()
        await self.write_audit(
            action="revenue_actual.recorded",
            entity_type="revenue_actuals",
            entity_id=row.id,
            context={
                "opportunity_id": str(opportunity_id),
                "amount": str(amount),
                "currency": currency.upper(),
                "fiscal_year": fy,
                "fiscal_period": period,
                "source": "manual",
            },
        )
        return row

    async def ingest_feed(
        self,
        *,
        opportunity_id: uuid.UUID,
        amount: Decimal,
        currency: str,
        recognized_at: datetime,
        source_reference: str,
    ) -> RevenueActual | None:
        """Automated Delivery/PMO → StaffMind path (system actor). Idempotent on the
        unique key; a no-match opportunity is AUDITED and skipped (never
        guessed). Returns the row, or None on a no-match/duplicate."""
        opp = (
            await self.session.execute(
                select(Opportunity).where(
                    Opportunity.org_id == self.org_id,
                    Opportunity.id == opportunity_id,
                )
            )
        ).scalar_one_or_none()
        if opp is None or opp.close_outcome not in _FIRM_WON_OUTCOMES:
            if opp is None:
                reason = "no_match"
            elif opp.close_outcome == CloseOutcome.WON_PROVISIONAL:
                reason = "won_provisional_unbacked"
            else:
                reason = "not_won"
            await self.write_audit(
                action="revenue_actual.feed_unmatched",
                entity_type="revenue_actuals",
                entity_id=None,
                context={
                    "opportunity_id": str(opportunity_id),
                    "source_reference": source_reference,
                    "reason": reason,
                },
            )
            return None

        start_month = await self._start_month()
        fy, period = fiscal_year_and_period(recognized_at, start_month)
        # Idempotency: same (org, opp, fy, period, ref) already ingested → skip.
        existing = (
            await self.session.execute(
                select(RevenueActual).where(
                    RevenueActual.org_id == self.org_id,
                    RevenueActual.opportunity_id == opportunity_id,
                    RevenueActual.fiscal_year == fy,
                    RevenueActual.fiscal_period == period,
                    RevenueActual.source_reference == source_reference,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            return None

        p_start, p_end = self._period_bounds(fy, period, start_month)
        row = RevenueActual(
            org_id=self.org_id,
            opportunity_id=opportunity_id,
            fiscal_year=fy,
            fiscal_period=period,
            period_start=p_start,
            period_end=p_end,
            amount=amount,
            currency=currency.upper(),
            source="pmo_feed",
            source_reference=source_reference,
            recognized_at=recognized_at,
            entered_by_user_id=None,
            note=None,
        )
        self.session.add(row)
        await self.session.flush()
        await self.write_audit(
            action="revenue_actual.feed_ingested",
            entity_type="revenue_actuals",
            entity_id=row.id,
            context={
                "opportunity_id": str(opportunity_id),
                "amount": str(amount),
                "source_reference": source_reference,
                "fiscal_year": fy,
                "fiscal_period": period,
            },
        )
        return row

    async def list(
        self,
        *,
        fiscal_year: int | None = None,
        opportunity_id: uuid.UUID | None = None,
    ) -> list[RevenueActual]:
        stmt = select(RevenueActual).where(RevenueActual.org_id == self.org_id)
        # Iron Rule 4 — the sales_manager "team view" is the region view, and
        # restricted partners keep their allow-list overlay: scope through the
        # parent opportunity (actuals carry no region/account of their own).
        if self.is_region_scoped or self.actor.is_restricted_partner:
            stmt = stmt.join(
                Opportunity, Opportunity.id == RevenueActual.opportunity_id
            ).where(Opportunity.org_id == self.org_id)
            stmt = self.apply_region_scope(stmt, Opportunity.region_id)
            stmt = self.apply_ownership_scope(stmt, Opportunity.owner_user_id)
            stmt = await self.apply_restricted_partner_scope(
                stmt, Opportunity.account_id
            )
        if fiscal_year is not None:
            stmt = stmt.where(RevenueActual.fiscal_year == fiscal_year)
        if opportunity_id is not None:
            stmt = stmt.where(RevenueActual.opportunity_id == opportunity_id)
        stmt = stmt.order_by(
            RevenueActual.fiscal_year, RevenueActual.fiscal_period
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def total_for_fiscal_year(
        self, fiscal_year: int, *, to_currency: str = "USD"
    ) -> tuple[Decimal, bool]:
        """FX-converted sum of all actuals in a fiscal year (full population,
        no row caps). Returns (total, any_fx_indicative). Signed rows mean
        corrections net out correctly. This is a SUM (aggregation), not a
        revenue formula — variance/attainment live in the Formula Library."""
        from src.services.fx_rate_service import FxRateService

        rows = await self.list(fiscal_year=fiscal_year)
        fx = FxRateService(self.session, self.actor)
        total = Decimal("0.00")
        indicative = False
        for r in rows:
            converted, stale = await fx.convert(
                amount=r.amount, from_currency=r.currency, to_currency=to_currency
            )
            total += converted
            indicative = indicative or stale
        return total.quantize(Decimal("0.01")), indicative
