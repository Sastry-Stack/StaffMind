
from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import aliased

from src.core.exceptions import Conflict, NotFound, PermissionDenied, Validation
from src.models.opportunity import CloseOutcome, Opportunity
from src.models.target_bob_forecast import BobSnapshot, GtmTarget
from src.models.revenue_actual import RevenueActual
from src.services.base import TenantScopedService
from src.services.booked_amount import booked_amount, booked_amount_sql
from src.services.revenue_guards import (
    downsize_reduction_pct,
    requires_exec_approval,
)


class TargetService(TenantScopedService):
    async def upsert_target(
        self,
        *,
        fiscal_year: int,
        service_offering_id: uuid.UUID,
        salesperson_user_id: uuid.UUID | None,
        target_amount: Decimal,
        currency: str,
        quarter: int | None = None,
        region_id: uuid.UUID | None = None,
        version: int = 1,
        version_label: str | None = None,
    ) -> GtmTarget:
        self.require_role("sales_manager", "exec", "org_admin", "super_admin")
        await self._assert_may_write_target(
            region_id=region_id, salesperson_user_id=salesperson_user_id
        )
        if target_amount < 0:
            raise Validation("target_amount must be ≥ 0.")
        if quarter is not None and quarter not in (1, 2, 3, 4):
            raise Validation("quarter must be 1..4 or null (annual).")
        existing = (
            await self.session.execute(
                select(GtmTarget)
                .where(GtmTarget.org_id == self.org_id)
                .where(GtmTarget.fiscal_year == fiscal_year)
                .where(
                    GtmTarget.quarter == quarter
                    if quarter is not None
                    else GtmTarget.quarter.is_(None)
                )
                .where(GtmTarget.service_offering_id == service_offering_id)
                .where(
                    (GtmTarget.salesperson_user_id == salesperson_user_id)
                    if salesperson_user_id is not None
                    else GtmTarget.salesperson_user_id.is_(None)
                )
                .where(
                    (GtmTarget.region_id == region_id)
                    if region_id is not None
                    else GtmTarget.region_id.is_(None)
                )
                .where(GtmTarget.version == version)
            )
        ).scalar_one_or_none()
        if existing is not None:
            existing.target_amount = target_amount
            existing.currency = currency
            existing.version_label = version_label
            target = existing
        else:
            target = GtmTarget(
                org_id=self.org_id,
                fiscal_year=fiscal_year,
                quarter=quarter,
                service_offering_id=service_offering_id,
                salesperson_user_id=salesperson_user_id,
                region_id=region_id,
                target_amount=target_amount,
                currency=currency,
                version=version,
                version_label=version_label,
            )
            self.session.add(target)
            await self.session.flush()
        await self.write_audit(
            action="target.upserted",
            entity_type="gtm_targets",
            entity_id=target.id,
            context={
                "fiscal_year": fiscal_year,
                "quarter": quarter,
                "service_offering_id": str(service_offering_id),
                "salesperson_user_id": str(salesperson_user_id) if salesperson_user_id else None,
                "region_id": str(region_id) if region_id else None,
                "amount": str(target_amount),
            },
        )
        return target

    async def update_target(
        self,
        *,
        target_id: uuid.UUID,
        target_amount: Decimal,
        version_label: str | None = None,
    ) -> GtmTarget:
        self.require_role(
            "sales_manager", "sales_leader", "exec", "org_admin", "super_admin"
        )
        if target_amount < 0:
            raise Validation("target_amount must be ≥ 0.")

        target = (
            await self.session.execute(
                select(GtmTarget)
                .where(GtmTarget.org_id == self.org_id)
                .where(GtmTarget.id == target_id)
            )
        ).scalar_one_or_none()
        if target is None:
            raise NotFound("Target not found in this tenant.")

        from src.services.org_settings_service import OrgSettingsService
        settings = await OrgSettingsService(self.session, self.actor).get_settings()
        approval_threshold_pct = float(settings.down_size_approval_threshold or 25.0)
        reduction_pct = downsize_reduction_pct(target.target_amount, target_amount)
        if requires_exec_approval(reduction_pct, approval_threshold_pct) and self.actor.role not in (
            "exec", "org_admin", "super_admin",
        ):
            raise PermissionDenied(
                f"Reduction of {reduction_pct:.1f}% exceeds the {approval_threshold_pct:.0f}% "
                f"threshold — Executive Sponsor approval required (role: exec / org_admin / super_admin).",
                details={
                    "reduction_pct": round(reduction_pct, 1),
                    "threshold_pct": approval_threshold_pct,
                    "approvers": ["exec", "org_admin", "super_admin"],
                },
            )

        prior_amount = target.target_amount
        target.target_amount = target_amount
        if version_label is not None:
            target.version_label = version_label
        await self.session.flush()
        await self.write_audit(
            action="target.updated",
            entity_type="gtm_targets",
            entity_id=target.id,
            context={
                "prior_amount": str(prior_amount),
                "new_amount": str(target_amount),
                "version_label": version_label,
            },
        )
        return target

    async def _assert_may_write_target(
        self,
        *,
        region_id: uuid.UUID | None,
        salesperson_user_id: uuid.UUID | None,
    ) -> None:
        if self.is_own_records_only and salesperson_user_id != self.actor.user_id:
            raise PermissionDenied(
                "Your access is limited to your own records, so you can only "
                "change your own target.",
                details={"field": "salesperson_user_id"},
            )
        if not self.is_region_scoped:
            return

        visible = self.effective_region_ids
        if region_id is not None:
            if region_id not in visible:
                raise PermissionDenied(
                    "That target belongs to a region you do not have access to.",
                    details={"region_id": str(region_id)},
                )
            return
        if salesperson_user_id is not None:
            from src.models.user import User

            sp_region = (
                await self.session.execute(
                    select(User.region_id)
                    .where(User.id == salesperson_user_id)
                    .where(User.org_id == self.org_id)
                )
            ).scalar_one_or_none()
            if sp_region is None or sp_region not in visible:
                raise PermissionDenied(
                    "That target belongs to someone outside the regions you "
                    "have access to.",
                    details={"salesperson_user_id": str(salesperson_user_id)},
                )
            return
        raise PermissionDenied(
            "That is the organisation-wide plan. Your access is limited to "
            "specific regions, so you cannot change it.",
            details={"scope": "company"},
        )

    async def delete_target(self, *, target_id: uuid.UUID) -> None:
        self.require_role(
            "sales_manager", "sales_leader", "exec", "org_admin", "super_admin"
        )
        target = (
            await self.session.execute(
                select(GtmTarget)
                .where(GtmTarget.org_id == self.org_id)
                .where(GtmTarget.id == target_id)
            )
        ).scalar_one_or_none()
        if target is None:
            raise NotFound("Target not found in this tenant.")
        await self._assert_may_write_target(
            region_id=target.region_id,
            salesperson_user_id=target.salesperson_user_id,
        )
        await self.write_audit(
            action="target.deleted",
            entity_type="gtm_targets",
            entity_id=target.id,
            context={
                "fiscal_year": target.fiscal_year,
                "quarter": target.quarter,
                "service_offering_id": str(target.service_offering_id),
                "salesperson_user_id": (
                    str(target.salesperson_user_id) if target.salesperson_user_id else None
                ),
                "region_id": str(target.region_id) if target.region_id else None,
                "amount": str(target.target_amount),
                "version": target.version,
            },
        )
        await self.session.delete(target)
        await self.session.flush()

    async def create_new_version_for_target(
        self,
        *,
        target_id: uuid.UUID,
        new_amount: Decimal,
        version_label: str | None = None,
    ) -> GtmTarget:
        self.require_role(
            "sales_manager", "sales_leader", "exec", "org_admin", "super_admin"
        )
        if new_amount < 0:
            raise Validation("new_amount must be ≥ 0.")

        from src.services.org_settings_service import OrgSettingsService
        settings = await OrgSettingsService(self.session, self.actor).get_settings()
        approval_threshold_pct = float(settings.down_size_approval_threshold or 25.0)


        base = (
            await self.session.execute(
                select(GtmTarget)
                .where(GtmTarget.org_id == self.org_id)
                .where(GtmTarget.id == target_id)
            )
        ).scalar_one_or_none()
        if base is None:
            raise NotFound("Target not found in this tenant.")

        max_version = (
            await self.session.execute(
                select(func.max(GtmTarget.version))
                .where(GtmTarget.org_id == self.org_id)
                .where(GtmTarget.fiscal_year == base.fiscal_year)
                .where(GtmTarget.service_offering_id == base.service_offering_id)
                .where(
                    (GtmTarget.salesperson_user_id == base.salesperson_user_id)
                    if base.salesperson_user_id is not None
                    else GtmTarget.salesperson_user_id.is_(None)
                )
            )
        ).scalar_one()
        new_version = int(max_version) + 1

        latest_amount = (
            await self.session.execute(
                select(GtmTarget.target_amount)
                .where(GtmTarget.org_id == self.org_id)
                .where(GtmTarget.fiscal_year == base.fiscal_year)
                .where(GtmTarget.service_offering_id == base.service_offering_id)
                .where(
                    (GtmTarget.salesperson_user_id == base.salesperson_user_id)
                    if base.salesperson_user_id is not None
                    else GtmTarget.salesperson_user_id.is_(None)
                )
                .where(GtmTarget.version == int(max_version))
            )
        ).scalar_one_or_none() or base.target_amount
        reduction_pct = downsize_reduction_pct(latest_amount, new_amount)
        if requires_exec_approval(reduction_pct, approval_threshold_pct) and self.actor.role not in (
            "exec", "org_admin", "super_admin",
        ):
            raise PermissionDenied(
                f"Reduction of {reduction_pct:.1f}% exceeds the {approval_threshold_pct:.0f}% "
                f"threshold — Executive Sponsor approval required (role: exec / org_admin / super_admin).",
                details={
                    "reduction_pct": round(reduction_pct, 1),
                    "threshold_pct": approval_threshold_pct,
                    "approvers": ["exec", "org_admin", "super_admin"],
                },
            )

        new_row = GtmTarget(
            org_id=self.org_id,
            fiscal_year=base.fiscal_year,
            service_offering_id=base.service_offering_id,
            salesperson_user_id=base.salesperson_user_id,
            target_amount=new_amount,
            currency=base.currency,
            version=new_version,
            version_label=version_label,
        )
        self.session.add(new_row)
        await self.session.flush()
        await self.write_audit(
            action="target.replanned",
            entity_type="gtm_targets",
            entity_id=new_row.id,
            context={
                "fiscal_year": base.fiscal_year,
                "new_version": new_version,
                "version_label": version_label,
                "prior_amount": str(base.target_amount),
                "new_amount": str(new_amount),
                "source_target_id": str(base.id),
            },
        )
        return new_row

    async def create_new_version(
        self,
        fiscal_year: int,
        version_label: str,
    ) -> int:
        from src.core.exceptions import PermissionDenied

        if self.actor.role not in ("org_admin", "super_admin", "sales_manager"):
            raise PermissionDenied(
                "Only org_admin / super_admin / sales_manager may create a new "
                "GtmTarget version."
            )

        max_version = (
            await self.session.execute(
                select(func.max(GtmTarget.version))
                .where(GtmTarget.org_id == self.org_id)
                .where(GtmTarget.fiscal_year == fiscal_year)
            )
        ).scalar_one_or_none()
        if max_version is None:
            return 0

        rows = (
            await self.session.execute(
                select(GtmTarget)
                .where(GtmTarget.org_id == self.org_id)
                .where(GtmTarget.fiscal_year == fiscal_year)
                .where(GtmTarget.version == max_version)
            )
        ).scalars().all()

        cloned = 0
        new_version = int(max_version) + 1
        for t in rows:
            self.session.add(
                GtmTarget(
                    org_id=self.org_id,
                    fiscal_year=fiscal_year,
                    service_offering_id=t.service_offering_id,
                    salesperson_user_id=t.salesperson_user_id,
                    target_amount=t.target_amount,
                    currency=t.currency,
                    version=new_version,
                    version_label=version_label,
                )
            )
            cloned += 1
        await self.session.flush()
        await self.write_audit(
            action="target.version_created",
            entity_type="gtm_targets",
            entity_id=self.org_id,
            context={
                "fiscal_year": fiscal_year,
                "new_version": new_version,
                "version_label": version_label,
                "cloned_count": cloned,
            },
        )
        return cloned

    async def list_targets(
        self,
        *,
        fiscal_year: int | None = None,
        quarter: int | None = None,
        salesperson_user_id: uuid.UUID | None = None,
        service_offering_id: uuid.UUID | None = None,
        region_id: uuid.UUID | None = None,
        collapse_quarters: bool = True,
    ) -> list[GtmTarget]:
        from sqlalchemy import or_

        from src.models.user import User

        if self.actor.is_restricted_partner:
            return []

        stmt = select(GtmTarget).where(GtmTarget.org_id == self.org_id)
        if fiscal_year is not None:
            stmt = stmt.where(GtmTarget.fiscal_year == fiscal_year)
        if quarter is not None:
            stmt = stmt.where(GtmTarget.quarter == quarter)
        if salesperson_user_id is not None:
            stmt = stmt.where(GtmTarget.salesperson_user_id == salesperson_user_id)
        if service_offering_id is not None:
            stmt = stmt.where(GtmTarget.service_offering_id == service_offering_id)
        if region_id is not None:
            stmt = stmt.where(GtmTarget.region_id == region_id)

        if self.is_region_scoped:
            sp = aliased(User)
            stmt = stmt.outerjoin(
                sp,
                (sp.id == GtmTarget.salesperson_user_id)
                & (sp.org_id == self.org_id),
            ).where(
                or_(
                    GtmTarget.salesperson_user_id.is_(None),
                    self.region_predicate(sp.region_id),
                )
            )

        rows = list((await self.session.execute(stmt)).scalars().all())

        by_key: dict[tuple, GtmTarget] = {}
        for t in rows:
            key = (
                t.fiscal_year, t.quarter, t.service_offering_id,
                t.salesperson_user_id, t.region_id,
            )
            prev = by_key.get(key)
            if prev is None or t.version > prev.version:
                by_key[key] = t
        deduped = list(by_key.values())

        if quarter is not None or not collapse_quarters:
            return deduped

        annual_by_key: dict[tuple, GtmTarget] = {}
        quarters_by_key: dict[tuple, list[GtmTarget]] = defaultdict(list)
        for t in deduped:
            akey = (t.fiscal_year, t.service_offering_id, t.salesperson_user_id, t.region_id)
            if t.quarter is None:
                annual_by_key[akey] = t
            else:
                quarters_by_key[akey].append(t)

        result: list[GtmTarget] = list(annual_by_key.values())
        for akey, qs in quarters_by_key.items():
            if akey in annual_by_key:
                continue
            total = sum((q.target_amount for q in qs), Decimal("0"))
            result.append(
                GtmTarget(
                    org_id=self.org_id,
                    fiscal_year=akey[0],
                    quarter=None,
                    service_offering_id=akey[1],
                    salesperson_user_id=akey[2],
                    region_id=akey[3],
                    target_amount=total,
                    currency=qs[0].currency,
                    version=1,
                )
            )
        return result


class ForecastService(TenantScopedService):

    async def sum_converted(
        self,
        pairs: list[tuple[Decimal, str]],
        reporting_currency: str,
    ) -> tuple[Decimal, bool]:
        from src.services.fx_rate_service import FxRateService

        total = Decimal("0")
        indicative = False
        fx: FxRateService | None = None
        for amount, ccy in pairs:
            if amount is None:
                continue
            if ccy == reporting_currency:
                total += amount
                continue
            if fx is None:
                fx = FxRateService(self.session, self.actor)
            converted, flag = await fx.convert(
                amount=amount, from_currency=ccy, to_currency=reporting_currency
            )
            total += converted
            indicative = indicative or flag
        return total.quantize(Decimal("0.01")), indicative

    async def _fy_bounds(self, fiscal_year: int) -> tuple[date, date]:
        from src.services.org_settings_service import OrgSettingsService
        from src.services.revenue_guards import fiscal_year_bounds

        org_settings = await OrgSettingsService(self.session, self.actor).get_settings()
        return fiscal_year_bounds(
            fiscal_year, int(org_settings.fiscal_year_start_month or 1)
        )

    def _scoped_opps_base(self):
        stmt = (
            select(Opportunity)
            .where(Opportunity.org_id == self.org_id)
            .where(Opportunity.is_deleted.is_(False))
        )
        return stmt

    API_MIN_FISCAL_YEAR = 2020

    async def fiscal_year_range(self) -> dict:
        from src.services.org_settings_service import OrgSettingsService
        from src.services.revenue_guards import fiscal_year_and_period

        settings = await OrgSettingsService(self.session, self.actor).get_settings()
        sm = int(settings.fiscal_year_start_month or 1)
        today = date.today()
        current_fy, _ = fiscal_year_and_period(today, sm)

        years: set[int] = set()

        for model in (GtmTarget, RevenueActual):
            rows = (await self.session.execute(
                select(model.fiscal_year)
                .where(model.org_id == self.org_id)
                .distinct()
            )).all()
            years.update(int(r[0]) for r in rows if r[0] is not None)

        stmt = (
            select(
                func.min(Opportunity.expected_close_date),
                func.max(Opportunity.expected_close_date),
                func.min(Opportunity.close_outcome_at),
                func.max(Opportunity.close_outcome_at),
            )
            .where(Opportunity.org_id == self.org_id)
            .where(Opportunity.is_deleted.is_(False))
        )
        stmt = self.apply_region_scope(stmt, Opportunity.region_id)
        stmt = self.apply_ownership_scope(stmt, Opportunity.owner_user_id)
        row = (await self.session.execute(stmt)).one_or_none()
        if row is not None:
            for value in row:
                if value is None:
                    continue
                d = value.date() if isinstance(value, datetime) else value
                fy, _ = fiscal_year_and_period(d, sm)
                years.add(int(fy))

        has_data = bool(years)
        latest = max([*years, current_fy]) if years else current_fy
        latest = max(latest, current_fy + 1)
        earliest = min(years) if years else current_fy
        clamped = earliest < self.API_MIN_FISCAL_YEAR
        earliest = max(earliest, self.API_MIN_FISCAL_YEAR)
        earliest = min(earliest, latest)

        return {
            "earliest_fiscal_year": earliest,
            "latest_fiscal_year": latest,
            "current_fiscal_year": current_fy,
            "fiscal_year_start_month": sm,
            "has_data": has_data,
            "basis": (
                "clamped_to_api_minimum" if clamped
                else "revenue_data" if has_data
                else "no_revenue_data"
            ),
        }

    async def cumulative_forecast(
        self,
        fiscal_year: int,
        salesperson_user_id: uuid.UUID | None = None,
        region_id: uuid.UUID | str | None = None,
        service_offering_id: uuid.UUID | None = None,
    ) -> dict:
        from src.services import revenue_formulas as rf
        from src.services.opportunity_service import region_filter_condition

        tgt_svc = TargetService(self.session, self.actor)
        targets = await tgt_svc.list_targets(fiscal_year=fiscal_year)
        if region_id is not None:
            level_rows = [
                t for t in targets
                if getattr(t, "region_id", None) is not None
                and str(t.region_id) == str(region_id)
            ]
            target_level = "region"
        elif self.is_region_scoped:
            visible = {str(r) for r in self.effective_region_ids}
            level_rows = [
                t for t in targets
                if getattr(t, "region_id", None) is not None
                and str(t.region_id) in visible
            ]
            covered = {str(t.region_id) for t in level_rows}
            if visible - covered:
                level_rows = []
            target_level = "region"
            if self.is_own_records_only:
                level_rows = []
        elif self.is_own_records_only:
            level_rows = [
                t for t in targets
                if t.salesperson_user_id == self.actor.user_id
            ]
            target_level = "salesperson"
        elif salesperson_user_id is not None:
            level_rows = [
                t for t in targets if t.salesperson_user_id == salesperson_user_id
            ]
            target_level = "salesperson"
        else:
            level_rows, target_level = rf.select_target_level(targets)
        if service_offering_id is not None:
            level_rows = [
                t for t in level_rows
                if str(getattr(t, "service_offering_id", None)) == str(service_offering_id)
            ]
        reporting_currency = level_rows[0].currency if level_rows else "USD"
        target_total, fx1 = await self.sum_converted(
            [(t.target_amount, t.currency) for t in level_rows], reporting_currency
        )

        fy_start, fy_end = await self._fy_bounds(fiscal_year)

        booked_amt, booked_ccy = booked_amount_sql()
        won_stmt = (
            select(
                booked_ccy,
                Opportunity.close_outcome,
                func.coalesce(func.sum(booked_amt), 0),
            )
            .where(Opportunity.org_id == self.org_id)
            .where(Opportunity.is_deleted.is_(False))
            .where(
                Opportunity.close_outcome.in_(
                    [CloseOutcome.WON, CloseOutcome.WON_PROVISIONAL]
                )
            )
            .where(Opportunity.close_outcome_at >= fy_start)
            .where(Opportunity.close_outcome_at < fy_end)
            .group_by(booked_ccy, Opportunity.close_outcome)
        )
        won_stmt = self.apply_region_scope(won_stmt, Opportunity.region_id)
        won_stmt = self.apply_ownership_scope(won_stmt, Opportunity.owner_user_id)
        won_stmt = await self.apply_restricted_partner_scope(
            won_stmt, Opportunity.account_id
        )
        if salesperson_user_id is not None:
            won_stmt = won_stmt.where(
                Opportunity.owner_user_id == salesperson_user_id
            )
        region_cond = region_filter_condition(region_id)
        if region_cond is not None:
            won_stmt = won_stmt.where(region_cond)
        if service_offering_id is not None:
            won_stmt = won_stmt.where(
                Opportunity.service_offering_id == service_offering_id
            )
        firm_pairs: list[tuple[Decimal, str]] = []
        prov_pairs: list[tuple[Decimal, str]] = []
        for ccy, outcome, total in (await self.session.execute(won_stmt)).all():
            if outcome == CloseOutcome.WON:
                firm_pairs.append((total, ccy))
            else:
                prov_pairs.append((total, ccy))
        won_firm, fx2 = await self.sum_converted(firm_pairs, reporting_currency)
        won_prov, fx3 = await self.sum_converted(prov_pairs, reporting_currency)

        pipe_stmt = (
            select(
                Opportunity.tcv_amount,
                Opportunity.probability_pct,
                Opportunity.tcv_currency,
            )
            .where(Opportunity.org_id == self.org_id)
            .where(Opportunity.is_deleted.is_(False))
            .where(Opportunity.close_outcome.is_(None))
            .where(Opportunity.has_promise.is_(True))
            .where(Opportunity.expected_close_date >= fy_start)
            .where(Opportunity.expected_close_date < fy_end)
        )
        pipe_stmt = self.apply_region_scope(pipe_stmt, Opportunity.region_id)
        pipe_stmt = self.apply_ownership_scope(pipe_stmt, Opportunity.owner_user_id)
        pipe_stmt = await self.apply_restricted_partner_scope(
            pipe_stmt, Opportunity.account_id
        )
        if salesperson_user_id is not None:
            pipe_stmt = pipe_stmt.where(
                Opportunity.owner_user_id == salesperson_user_id
            )
        if region_cond is not None:
            pipe_stmt = pipe_stmt.where(region_cond)
        if service_offering_id is not None:
            pipe_stmt = pipe_stmt.where(
                Opportunity.service_offering_id == service_offering_id
            )
        by_ccy: dict[str, list[tuple[Decimal | None, int | None]]] = defaultdict(list)
        for amount, prob, ccy in (await self.session.execute(pipe_stmt)).all():
            by_ccy[ccy].append((amount, prob))
        weighted_pairs = [
            (rf.weighted_pipeline(items), ccy) for ccy, items in by_ccy.items()
        ]
        pipeline_weighted, fx4 = await self.sum_converted(
            weighted_pairs, reporting_currency
        )

        return {
            "target": target_total,
            "target_level": target_level,
            "won_to_date": won_firm,
            "won_provisional": won_prov,
            "in_pipeline_weighted": pipeline_weighted,
            "gap": rf.gap(target_total, won_firm),
            "coverage": rf.coverage(
                pipeline_weighted=pipeline_weighted,
                target=target_total,
                bookings=won_firm,
            ),
            "reporting_currency": reporting_currency,
            "fx_indicative": fx1 or fx2 or fx3 or fx4,
            "period_start": fy_start,
            "period_end": fy_end,
        }

    async def booked_revenue_runrate(
        self, fiscal_year: int, reporting_currency: str = "USD",
        region_id: uuid.UUID | str | None = None,
        service_offering_id: uuid.UUID | None = None,
    ) -> dict:
        fy_start, fy_end = await self._fy_bounds(fiscal_year)
        booked_amt, booked_ccy = booked_amount_sql()
        stmt = (
            select(
                Opportunity.close_outcome_at,
                booked_amt,
                booked_ccy,
            )
            .where(Opportunity.org_id == self.org_id)
            .where(Opportunity.is_deleted.is_(False))
            .where(Opportunity.close_outcome == CloseOutcome.WON)
            .where(Opportunity.close_outcome_at >= fy_start)
            .where(Opportunity.close_outcome_at < fy_end)
        )
        stmt = self.apply_region_scope(stmt, Opportunity.region_id)
        stmt = self.apply_ownership_scope(stmt, Opportunity.owner_user_id)
        stmt = await self.apply_restricted_partner_scope(stmt, Opportunity.account_id)
        from src.services.opportunity_service import region_filter_condition
        region_cond = region_filter_condition(region_id)
        if region_cond is not None:
            stmt = stmt.where(region_cond)
        if service_offering_id is not None:
            stmt = stmt.where(Opportunity.service_offering_id == service_offering_id)

        month_pairs: dict[str, list[tuple[Decimal, str]]] = defaultdict(list)
        for closed_at, tcv, ccy in (await self.session.execute(stmt)).all():
            if closed_at is None or tcv is None:
                continue
            month_pairs[f"{closed_at.year:04d}-{closed_at.month:02d}"].append(
                (tcv, ccy)
            )
        from src.services.org_settings_service import OrgSettingsService
        from src.services.revenue_guards import fiscal_year_and_period

        org_settings = await OrgSettingsService(self.session, self.actor).get_settings()
        start_month = int(org_settings.fiscal_year_start_month or 1)

        by_month: dict[str, Decimal] = {}
        by_quarter: dict[str, Decimal] = {}
        indicative = False
        for month_key, pairs in month_pairs.items():
            total, flag = await self.sum_converted(pairs, reporting_currency)
            indicative = indicative or flag
            by_month[month_key] = total
            year, month = int(month_key[:4]), int(month_key[5:7])
            fy, period = fiscal_year_and_period(date(year, month, 1), start_month)
            qkey = f"FY{fy:04d}Q{(period - 1) // 3 + 1}"
            by_quarter[qkey] = by_quarter.get(qkey, Decimal("0")) + total
        return {
            "by_month": by_month,
            "by_quarter": by_quarter,
            "reporting_currency": reporting_currency,
            "fx_indicative": indicative,
            "recognition_basis": (
                "full TCV recognized in the close month (firm wins only); "
                "payment-schedule spreading lands with Ledger 3 (RD §H.3)"
            ),
        }

    async def bookings_in_window(
        self,
        *,
        start: date,
        end: date,
        reporting_currency: str = "USD",
        salesperson_user_id: uuid.UUID | None = None,
    ) -> Decimal:
        booked_amt, booked_ccy = booked_amount_sql()
        stmt = (
            select(
                booked_ccy,
                func.coalesce(func.sum(booked_amt), 0),
            )
            .where(Opportunity.org_id == self.org_id)
            .where(Opportunity.is_deleted.is_(False))
            .where(Opportunity.close_outcome == CloseOutcome.WON)
            .where(Opportunity.close_outcome_at >= start)
            .where(Opportunity.close_outcome_at < end)
            .group_by(booked_ccy)
        )
        stmt = self.apply_region_scope(stmt, Opportunity.region_id)
        stmt = self.apply_ownership_scope(stmt, Opportunity.owner_user_id)
        stmt = await self.apply_restricted_partner_scope(stmt, Opportunity.account_id)
        if salesperson_user_id is not None:
            stmt = stmt.where(Opportunity.owner_user_id == salesperson_user_id)
        pairs = [(total, ccy) for ccy, total in (await self.session.execute(stmt)).all()]
        total, _ = await self.sum_converted(pairs, reporting_currency)
        return total

    async def open_book(
        self,
        *,
        fiscal_year: int,
        reporting_currency: str = "USD",
        sample_limit: int = 200,
    ) -> dict:
        from src.services import revenue_formulas as rf
        from src.services.fx_rate_service import FxRateService
        from src.services.org_settings_service import OrgSettingsService

        settings = await OrgSettingsService(self.session, self.actor).get_settings()
        start_month = int(settings.fiscal_year_start_month or 1)
        last_month_of_fy = (start_month - 2) % 12 + 1
        fy_start, fy_end = await self._fy_bounds(fiscal_year)
        today = date.today()

        stmt = (
            select(
                Opportunity.id,
                Opportunity.name,
                Opportunity.stage,
                Opportunity.tcv_amount,
                Opportunity.probability_pct,
                Opportunity.tcv_currency,
                Opportunity.expected_close_date,
            )
            .where(Opportunity.org_id == self.org_id)
            .where(Opportunity.is_deleted.is_(False))
            .where(Opportunity.close_outcome.is_(None))
        )
        stmt = self.apply_region_scope(stmt, Opportunity.region_id)
        stmt = self.apply_ownership_scope(stmt, Opportunity.owner_user_id)
        stmt = await self.apply_restricted_partner_scope(stmt, Opportunity.account_id)
        rows = (await self.session.execute(stmt)).all()

        fx: FxRateService | None = None
        indicative = False

        async def to_reporting(amount: Decimal, ccy: str) -> Decimal:
            nonlocal fx, indicative
            if ccy == reporting_currency:
                return amount
            if fx is None:
                fx = FxRateService(self.session, self.actor)
            converted, flag = await fx.convert(
                amount=amount, from_currency=ccy, to_currency=reporting_currency
            )
            indicative = indicative or flag
            return converted

        deals: list[dict] = []
        total = Decimal("0")
        late = Decimal("0")
        stale = Decimal("0")
        close_past_count = 0
        for oid, name, stage, tcv, prob, ccy, close in rows:
            weighted = await to_reporting(
                rf.weighted_pipeline([(tcv, prob)]), ccy
            )
            total += weighted
            close_past = bool(close and close < today)
            closes_late = bool(
                close
                and fy_start <= close < fy_end
                and close.month == last_month_of_fy
            )
            if close_past:
                stale += weighted
                close_past_count += 1
            if closes_late:
                late += weighted
            deals.append(
                {
                    "id": str(oid),
                    "name": name,
                    "weighted": float(weighted),
                    "expected_close": close.isoformat() if close else None,
                    "stage": stage.value,
                    "close_past": close_past,
                    "closes_late_period": closes_late,
                }
            )
        deals.sort(key=lambda d: d["weighted"], reverse=True)
        return {
            "open_book_weighted": float(total),
            "late_period_weighted": float(late),
            "stale_close_weighted": float(stale),
            "close_past_count": close_past_count,
            "open_deal_count": len(rows),
            "sample": deals[:sample_limit],
            "fx_indicative": indicative,
        }

    async def clone_from_prior_fiscal(self, prior_fy: int, new_fy: int) -> int:
        self.require_role(
            "sales_manager", "sales_leader", "exec", "org_admin", "super_admin"
        )
        tgt_svc = TargetService(self.session, self.actor)
        prior = await tgt_svc.list_targets(fiscal_year=prior_fy)
        label = f"cloned_from_FY{prior_fy}"
        cloned = 0
        for t in prior:
            existing = (
                await self.session.execute(
                    select(GtmTarget)
                    .where(GtmTarget.org_id == self.org_id)
                    .where(GtmTarget.fiscal_year == new_fy)
                    .where(GtmTarget.service_offering_id == t.service_offering_id)
                    .where(
                        (GtmTarget.salesperson_user_id == t.salesperson_user_id)
                        if t.salesperson_user_id is not None
                        else GtmTarget.salesperson_user_id.is_(None)
                    )
                    .where(GtmTarget.version == 1)
                )
            ).scalar_one_or_none()
            if existing is not None:
                continue
            self.session.add(
                GtmTarget(
                    org_id=self.org_id,
                    fiscal_year=new_fy,
                    service_offering_id=t.service_offering_id,
                    salesperson_user_id=t.salesperson_user_id,
                    target_amount=t.target_amount,
                    currency=t.currency,
                    version=1,
                    version_label=label,
                )
            )
            cloned += 1
        await self.session.flush()
        return cloned

    async def recompute_all(self) -> int:
        self.require_role("sales_ops", "sales_manager", "exec", "org_admin", "super_admin")
        opp_stmt = (
            select(Opportunity)
            .where(Opportunity.org_id == self.org_id)
            .where(Opportunity.is_deleted.is_(False))
        )
        opp_stmt = self.apply_region_scope(opp_stmt, Opportunity.region_id)
        opp_stmt = self.apply_ownership_scope(opp_stmt, Opportunity.owner_user_id)
        opps = (await self.session.execute(opp_stmt)).scalars().all()
        from src.services.opportunity_service import OpportunityService

        opp_svc = OpportunityService(self.session, self.actor)
        for o in opps:
            await opp_svc._upsert_forecast(o)
        await self.write_audit(
            action="forecast.recomputed",
            entity_type="organizations",
            entity_id=self.org_id,
            context={"opportunity_count": len(opps)},
        )
        return len(opps)

    async def quarterly_report(
        self,
        *,
        fiscal_year: int,
        quarter: int,
        region_id: uuid.UUID | str | None = None,
    ) -> dict:
        if quarter not in (1, 2, 3, 4):
            raise Validation("quarter must be 1..4")

        from src.services.org_settings_service import OrgSettingsService

        org_settings = await OrgSettingsService(self.session, self.actor).get_settings()
        fy_start_month = int(org_settings.fiscal_year_start_month or 1)

        def _add_months(d: date, months: int) -> date:
            m0 = (d.year * 12 + (d.month - 1)) + months
            return date(m0 // 12, m0 % 12 + 1, 1)

        fy_first = date(fiscal_year, fy_start_month, 1)
        period_start = _add_months(fy_first, 3 * (quarter - 1))
        period_end = _add_months(period_start, 3)

        from sqlalchemy import or_

        from src.models.user import User

        if self.actor.is_restricted_partner:
            from src.core.exceptions import PermissionDenied
            raise PermissionDenied(
                "Restricted-partner actors cannot run the quarterly report.",
            )

        from src.services import revenue_formulas as rf
        from src.services.opportunity_service import region_filter_condition

        tgt_svc = TargetService(self.session, self.actor)
        annual = await tgt_svc.list_targets(fiscal_year=fiscal_year)
        q_rows = await tgt_svc.list_targets(
            fiscal_year=fiscal_year, quarter=quarter, collapse_quarters=False
        )
        q_by_key: dict[tuple, GtmTarget] = {
            (t.service_offering_id, t.salesperson_user_id, t.region_id): t
            for t in q_rows
        }

        level_rows, _level = rf.select_target_level(annual)
        if region_id is not None:
            level_rows = [
                t for t in annual
                if getattr(t, "region_id", None) is not None
                and str(t.region_id) == str(region_id)
            ]
        reporting_currency = level_rows[0].currency if level_rows else "USD"
        fx_flags: list[bool] = []

        target_by_user: dict[str, list] = defaultdict(list)
        for t in level_rows:
            user_key = str(t.salesperson_user_id) if t.salesperson_user_id else "company"
            k = (t.service_offering_id, t.salesperson_user_id, t.region_id)
            q_row = q_by_key.get(k)
            if q_row is not None:
                target_by_user[user_key].append(
                    (q_row.target_amount, q_row.currency)
                )
            else:
                target_by_user[user_key].append((t.target_amount / 4, t.currency))

        bob_stmt = (
            select(BobSnapshot)
            .where(BobSnapshot.org_id == self.org_id)
            .where(BobSnapshot.period_start >= period_start)
            .where(BobSnapshot.period_end <= period_end)
        )
        if self.is_region_scoped:
            sp2 = aliased(User)
            bob_stmt = bob_stmt.outerjoin(
                sp2,
                (sp2.id == BobSnapshot.salesperson_user_id)
                & (sp2.org_id == self.org_id),
            ).where(
                or_(
                    BobSnapshot.salesperson_user_id.is_(None),
                    self.region_predicate(sp2.region_id),
                )
            )
        bob_rows = (await self.session.execute(bob_stmt)).scalars().all()
        bob_by_user: dict[str, list] = defaultdict(list)
        for b in bob_rows:
            key = str(b.salesperson_user_id) if b.salesperson_user_id else "company"
            bob_by_user[key].append((b.bob_amount, b.currency))

        closed_stmt = (
            select(Opportunity)
            .where(Opportunity.org_id == self.org_id)
            .where(Opportunity.is_deleted.is_(False))
            .where(
                Opportunity.close_outcome.in_(
                    [CloseOutcome.WON, CloseOutcome.WON_PROVISIONAL]
                )
            )
            .where(Opportunity.close_outcome_at >= period_start)
            .where(Opportunity.close_outcome_at < period_end)
        )
        closed_stmt = self.apply_region_scope(closed_stmt, Opportunity.region_id)
        closed_stmt = self.apply_ownership_scope(closed_stmt, Opportunity.owner_user_id)
        region_cond = region_filter_condition(region_id)
        if region_cond is not None:
            closed_stmt = closed_stmt.where(region_cond)
        closed_opps = (await self.session.execute(closed_stmt)).scalars().all()

        open_stmt = (
            select(Opportunity)
            .where(Opportunity.org_id == self.org_id)
            .where(Opportunity.is_deleted.is_(False))
            .where(Opportunity.close_outcome.is_(None))
            .where(Opportunity.has_promise.is_(True))
            .where(Opportunity.expected_close_date >= period_start)
            .where(Opportunity.expected_close_date < period_end)
        )
        open_stmt = self.apply_region_scope(open_stmt, Opportunity.region_id)
        open_stmt = self.apply_ownership_scope(open_stmt, Opportunity.owner_user_id)
        if region_cond is not None:
            open_stmt = open_stmt.where(region_cond)
        open_opps = (await self.session.execute(open_stmt)).scalars().all()

        won_by_user: dict[str, list] = defaultdict(list)
        provisional_by_user: dict[str, list] = defaultdict(list)
        pipeline_by_user: dict[str, list] = defaultdict(list)
        for o in closed_opps:
            user_key = str(o.owner_user_id)
            booked = booked_amount(o)
            pair = (booked.amount or Decimal("0"), booked.currency)
            if o.close_outcome == CloseOutcome.WON:
                won_by_user[user_key].append(pair)
            else:
                provisional_by_user[user_key].append(pair)
        for o in open_opps:
            user_key = str(o.owner_user_id)
            pipeline_by_user[user_key].append(
                (
                    rf.weighted_pipeline([(o.tcv_amount, o.probability_pct)]),
                    o.tcv_currency,
                )
            )

        rows = []
        all_user_keys = set(target_by_user) | set(bob_by_user) | set(won_by_user) | set(provisional_by_user) | set(pipeline_by_user)
        user_names = await self.resolve_user_names(
            k for k in all_user_keys if k != "company"
        )
        cumulative = {
            "target": Decimal("0"), "bob": Decimal("0"),
            "won_to_date": Decimal("0"), "provisional": Decimal("0"),
            "in_pipeline": Decimal("0"), "gap": Decimal("0"),
        }
        for key in sorted(all_user_keys):
            target, x1 = await self.sum_converted(
                target_by_user[key], reporting_currency
            )
            bob, x2 = await self.sum_converted(bob_by_user[key], reporting_currency)
            won, x3 = await self.sum_converted(won_by_user[key], reporting_currency)
            prov, x4 = await self.sum_converted(
                provisional_by_user[key], reporting_currency
            )
            pipe, x5 = await self.sum_converted(
                pipeline_by_user[key], reporting_currency
            )
            fx_flags.extend([x1, x2, x3, x4, x5])
            gap = rf.gap(target, won)
            rows.append({
                "salesperson_user_id": key if key != "company" else None,
                "name": user_names.get(key) if key != "company" else None,
                "target": target,
                "bob": bob,
                "won_to_date": won,
                "provisional": prov,
                "in_pipeline": pipe,
                "gap": gap,
            })
            for k, v in (("target", target), ("bob", bob), ("won_to_date", won),
                         ("provisional", prov), ("in_pipeline", pipe), ("gap", gap)):
                cumulative[k] += v

        return {
            "fiscal_year": fiscal_year,
            "quarter": quarter,
            "period_start": period_start.isoformat(),
            "period_end": period_end.isoformat(),
            "currency": reporting_currency,
            "fx_indicative": any(fx_flags),
            "rows": rows,
            "cumulative": cumulative,
            "bob_source_note": (
                "BoB is sourced from Delivery PMO snapshots; StaffMind is read-only on this table per Iron Rule 3. "
                "Shows zeros until the Delivery integration is connected."
                + (
                    " This ledger is org-wide: Book of Business has no region"
                    " dimension, so it is not narrowed by the selected region."
                    if region_id is not None else ""
                )
            ),
        }


class SowService(TenantScopedService):

    async def attach_manual(
        self,
        *,
        opportunity_id: uuid.UUID,
        total_amount: Decimal,
        currency: str,
        signed_at_iso: str | None,
        payment_terms: dict,
    ) -> uuid.UUID:
        from src.models.sow_claim import SowReference
        from src.services.opportunity_service import OpportunityService

        self.require_role("sales_manager", "exec", "org_admin", "super_admin")
        opp_svc = OpportunityService(self.session, self.actor)
        opp = await opp_svc.get(opportunity_id)
        if opp.close_outcome != CloseOutcome.WON_PROVISIONAL:
            raise Conflict(
                "Opportunity must be in provisional-won state before attaching a SOW for hard-close."
            )

        from datetime import datetime
        signed_at = datetime.fromisoformat(signed_at_iso) if signed_at_iso else None

        sow = SowReference(
            org_id=self.org_id,
            opportunity_id=opp.id,
            total_amount=total_amount,
            currency=currency,
            signed_at=signed_at,
            payment_terms=payment_terms,
        )
        self.session.add(sow)
        await self.session.flush()
        amount_matches_tcv = (
            opp.tcv_amount is not None and Decimal(total_amount) == Decimal(opp.tcv_amount)
        )
        await self.write_audit(
            action="opportunity.sow_attached",
            entity_type="opportunities",
            entity_id=opp.id,
            context={
                "sow_id": str(sow.id),
                "amount": str(total_amount),
                "opp_tcv_amount": str(opp.tcv_amount) if opp.tcv_amount is not None else None,
                "amount_matches_tcv": amount_matches_tcv,
            },
        )
        await opp_svc.close_won(
            opp.id,
            provisional=False,
            won_exception_reason="sow_attached",
            evidence_ref=str(sow.id),
        )
        return sow.id
