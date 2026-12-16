"""Target + Forecast + Quarterly Report. Spec: §05.09, §05.11, §04.7.

Iron Rule 3: BoB is Delivery-owned. This service computes Sales Forecast and
shows BoB snapshots already in the table — it does NOT write bob_snapshots.
"""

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
        """Phase 1 management-screen in-place edit of a single target row.

        Unlike ``create_new_version_for_target`` (which appends a version to
        preserve the plan-change trail), this mutates the row directly — the
        expected behaviour when a manager is correcting a freshly-entered
        number on the management grid. The same down-size approval gate the
        re-plan path enforces still applies: reducing an existing target by
        more than the org threshold requires exec / org_admin / super_admin.
        """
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

        # Down-size approval gate (mirrors create_new_version_for_target).
        from src.services.org_settings_service import OrgSettingsService
        settings = await OrgSettingsService(self.session, self.actor).get_settings()
        approval_threshold_pct = float(settings.down_size_approval_threshold or 25.0)
        # F-05 fix: fail CLOSED. Non-numeric amounts raise Validation inside
        # downsize_reduction_pct — the gate can no longer be silently skipped.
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
        """May this actor create, change or delete THIS plan row?

        Until per-user access existed, target writes were gated on role alone
        (`sales_manager`+) and scoped to the organisation. That was coherent
        while every manager saw the whole organisation. It stopped being
        coherent the moment an administrator could confine one to two regions:
        they could still edit — and delete — the plan for every other region in
        the company, including regions whose numbers they cannot even read.

        The rule follows what they can SEE, because a plan they cannot read is
        not theirs to rewrite:

          * confined to regions ⇒ the row must belong to one of them, either
            directly (`region_id`) or through the salesperson it names. A
            COMPANY-level row (neither) is refused: it is the whole
            organisation's plan, and seeing two regions is not standing to
            change it.
          * confined to their own records ⇒ only their own plan row.

        Unrestricted actors are unaffected, which is every target-writing user
        in an organisation that has not used this feature.
        """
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
            # Attributable through the person it is set for — the same way
            # `list_targets` decides whether a per-rep row is visible.
            #
            # Imported here, not at module scope, because that is how this
            # module already uses `User` (two other methods do the same). The
            # first draft of this method relied on a module-level name that
            # does not exist, and ruff's F821 caught it — the tests did not,
            # because they exercised the region-attributed and company-level
            # branches and never reached this one.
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
        """Hard-delete a single target row (Phase 1 management screen).

        Role-gated to leadership. Deletes only the one row identified by
        ``target_id`` — prior versions in the same natural-key family are
        left intact, so a delete of the latest version simply surfaces the
        previous version again on the next list. Deleting the sole version
        removes the target entirely.
        """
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
        # Deleting a plan is editing it to nothing, so it answers to the same
        # rule — checked on the LOADED row, because the caller supplies only an
        # id and the row is the only thing that knows which region it belongs to.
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
        """FR-T-10 — re-plan a single GtmTarget by spawning a new version.

        Looks up the supplied target_id, finds the latest version in its
        natural-key family (org_id, fiscal_year, service_offering_id,
        salesperson_user_id), and inserts a new row at version=max+1 with
        ``new_amount`` and the supplied ``version_label``. Returns the new
        row. The original rows are preserved — the cockpit's latest-version
        dedup (see list_targets) is what surfaces only the newest.

        Role-gated to leadership.
        """
        self.require_role(
            "sales_manager", "sales_leader", "exec", "org_admin", "super_admin"
        )
        if new_amount < 0:
            raise Validation("new_amount must be ≥ 0.")

        # FR-T-10 (v2) — any reduction of an existing target requires
        # Executive Sponsor approval if the reduction exceeds 25% (default,
        # configurable via OrgSettings.down_size_approval_threshold). The
        # check looks at the latest-version row in the natural-key family so
        # subsequent edits compound correctly.
        from src.services.org_settings_service import OrgSettingsService
        settings = await OrgSettingsService(self.session, self.actor).get_settings()
        approval_threshold_pct = float(settings.down_size_approval_threshold or 25.0)

        # `base` is loaded below — but we need the LATEST amount in the
        # natural-key family to compare against, not the original `base`,
        # so we re-derive it after `base` is loaded. See post-base check.

        base = (
            await self.session.execute(
                select(GtmTarget)
                .where(GtmTarget.org_id == self.org_id)
                .where(GtmTarget.id == target_id)
            )
        ).scalar_one_or_none()
        if base is None:
            raise NotFound("Target not found in this tenant.")

        # Find max version in the natural-key family.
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

        # FR-T-10 — magnitude check. Look up the current latest-amount in
        # the natural-key family. If the new amount is a reduction beyond
        # the configured percentage, require exec / org_admin / super_admin.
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
        # F-05 fix: fail CLOSED (mirror of update_target). A value that cannot
        # be evaluated rejects the re-plan; the exec gate cannot be skipped.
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
        """FR-T-10 — spawn a new GtmTarget version row set for the year.

        Copies the latest version=N to version=N+1 for every (offering,
        salesperson) tuple in the org/fiscal_year, applying the supplied
        ``version_label``. Returns the number of rows cloned.

        Authorization: org_admin / super_admin / sales_manager.
        """
        from src.core.exceptions import PermissionDenied

        if self.actor.role not in ("org_admin", "super_admin", "sales_manager"):
            raise PermissionDenied(
                "Only org_admin / super_admin / sales_manager may create a new "
                "GtmTarget version."
            )

        # 1. Find the max version for this org+fiscal_year. If there are
        #    no rows there is nothing to clone; return 0.
        max_version = (
            await self.session.execute(
                select(func.max(GtmTarget.version))
                .where(GtmTarget.org_id == self.org_id)
                .where(GtmTarget.fiscal_year == fiscal_year)
            )
        ).scalar_one_or_none()
        if max_version is None:
            return 0

        # 2. Pull every row at the current max version and clone it.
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
        """List GTM targets, optionally filtered by dimension.

        Filters (all optional, AND-combined): fiscal_year, quarter,
        salesperson_user_id, service_offering_id, region_id.

        **collapse_quarters (default True)** — the double-counting guard.
        Since Phase 2 a natural key can carry BOTH an annual row (quarter
        IS NULL) and up to four quarterly rows. Every ANNUAL aggregator in
        the app (bob-cockpit, sales-leader-dashboard, cumulative_forecast)
        calls this method and sums `target_amount`, so if we returned both
        the annual row and its quarters they would double-count. With
        collapse_quarters=True we return exactly one annual-equivalent row
        per (fy, offering, salesperson, region) key: the annual row if one
        exists, otherwise a transient synthesized row whose amount is the
        sum of that key's quarterly rows. Callers that want the raw per-row
        detail (the management grid) or a single quarter pass
        collapse_quarters=False and/or a `quarter` filter.

        Iron Rule 4 — three layers: tenancy (org_id), region (region-scoped
        actors see their region or org-wide only), restricted-partner (sees
        no targets — they are not account-scoped).
        """
        from sqlalchemy import or_

        from src.models.user import User

        # Restricted-partner actors never see targets.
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
            # Either the target is org-wide (no salesperson) or its
            # salesperson is in my region.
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

        # FR-T-10 — version-aware: keep only the latest version per full
        # natural key (now including quarter + region_id, matching the
        # widened unique constraint).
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

        # When a specific quarter was requested, or the caller opted out of
        # collapsing, return the deduped rows as-is.
        if quarter is not None or not collapse_quarters:
            return deduped

        # Collapse to one annual-equivalent per (fy, offering, sp, region).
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
                # An explicit annual plan exists — it wins; skip the quarters.
                continue
            total = sum((q.target_amount for q in qs), Decimal("0"))
            # Transient synthetic row (never added to the session) so annual
            # aggregators see the summed quarterly plan as a single number.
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
    """StaffMind-computed Sales Forecast — drives the §05.11 Quarterly Forecast Report.

    Phase-5 additions:
      * FR-T-06 — cumulative_forecast: per-rep target / won / pipeline / gap.
      * FR-T-08 — booked_revenue_runrate: monthly + quarterly closed-won runrate.
      * FR-T-11 — clone_from_prior_fiscal: GTM-target carry-over for new FY.
    """

    # ------------------------------------------------------------------
    # FR-T-06 — Cumulative forecast (target vs. won vs. pipeline).
    # ------------------------------------------------------------------
    async def sum_converted(
        self,
        pairs: list[tuple[Decimal, str]],
        reporting_currency: str,
    ) -> tuple[Decimal, bool]:
        """Σ amounts into ONE currency via FxRateService (CTO-REVIEW-V1 C-2
        — raw cross-currency addition is forbidden). Returns (total,
        indicative) where indicative=True when any conversion used stale or
        mock rates. Same-currency amounts add without an FX call, so
        single-currency orgs never depend on a rates feed."""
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

    # The narrowest fiscal year any revenue endpoint will accept. Eight
    # routers and schemas independently declare `ge=2020`, so a picker that
    # offered 2019 produced a guaranteed 422 — which is exactly what the
    # hardcoded frontend floor of 2019 did. The range below is CLAMPED to
    # this, so the years on offer are always a subset of the years the API
    # will answer. Raising it is a one-line change here; the eight call
    # sites are a separate decision nobody has taken.
    API_MIN_FISCAL_YEAR = 2020

    async def fiscal_year_range(self) -> dict:
        """The fiscal years this org actually has revenue data for.

        Replaces a hardcoded 2019 anchor in the frontend picker. That anchor
        was measured once, against one migration, and could only ever be
        right for that tenant on that day: it offered seven empty years to an
        org whose book starts in 2022, and would hide real history from an
        org whose book starts earlier.

        Derived from the three revenue-bearing sources the pages using this
        picker actually read -- plan (`gtm_targets`), realized
        (`revenue_actuals`) and pipeline (`opportunities`). Account and
        contact `created_at` are deliberately NOT consulted: a 2019 account
        with no deal, target or actual gives the Forecast nothing to show,
        and offering that year is the empty-choice problem again.

        Opportunity dates are converted to FISCAL years via the org's
        `fiscal_year_start_month`, so an April-start org does not see a
        calendar year. Targets and actuals already store a fiscal year.

        Scope: org always; region and ownership through the SHARED helpers,
        so a confined actor is not offered a year that exists only outside
        what they may read -- selecting it would land them on an empty page
        with no way to tell why.
        """
        from src.services.org_settings_service import OrgSettingsService
        from src.services.revenue_guards import fiscal_year_and_period

        settings = await OrgSettingsService(self.session, self.actor).get_settings()
        sm = int(settings.fiscal_year_start_month or 1)
        today = date.today()
        current_fy, _ = fiscal_year_and_period(today, sm)

        years: set[int] = set()

        # 1) Plan + realized: both already carry a fiscal year.
        for model in (GtmTarget, RevenueActual):
            rows = (await self.session.execute(
                select(model.fiscal_year)
                .where(model.org_id == self.org_id)
                .distinct()
            )).all()
            years.update(int(r[0]) for r in rows if r[0] is not None)

        # 2) Pipeline: dates, scoped, converted to fiscal years. Both the
        #    expected close and the decided date matter -- an open deal is
        #    forecast by the first, a closed one is history by the second.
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
        # A year ahead is always offered: targets are SET before the year
        # they describe, so a picker that stops at today cannot plan.
        latest = max([*years, current_fy]) if years else current_fy
        latest = max(latest, current_fy + 1)
        earliest = min(years) if years else current_fy
        clamped = earliest < self.API_MIN_FISCAL_YEAR
        earliest = max(earliest, self.API_MIN_FISCAL_YEAR)
        # Degenerate org (no rows at all): one year back still lets someone
        # look at last year rather than being pinned to today.
        earliest = min(earliest, latest)

        return {
            "earliest_fiscal_year": earliest,
            "latest_fiscal_year": latest,
            "current_fiscal_year": current_fy,
            "fiscal_year_start_month": sm,
            "has_data": has_data,
            # Honest about WHY the floor is where it is, so a missing year
            # reads as a stated limit rather than lost data.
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
        """FR-T-06 — THE cumulative revenue truth (Wave 3, CTO-REVIEW-V1).

        Contract:
          * ``target`` is LEVEL-SELECTED per RD §F.2 (company beats region
            beats rep — levels reconcile, never sum) and FX-converted;
          * ``won_to_date`` is FIRM bookings only; provisional wins are
            ``won_provisional`` — labeled, never mixed (H-8);
          * ``gap``/``coverage`` come from the Formula Library (C-1);
          * every cross-currency amount is converted via FxRateService and
            ``fx_indicative`` flags stale/mock rates (C-2);
          * totals are SQL aggregates over the full scoped population —
            no row caps (C-4).
        The fiscal window used is RETURNED (``period_start`` inclusive /
        ``period_end`` exclusive) so consumers reproduce it instead of
        recomputing it.

        FY attribution: won by close date, pipeline by expected close, both
        honoring fiscal_year_start_month (F-03).

        ``region_id`` narrows the whole read to one region (or, via the
        unassigned sentinel, to the region-less deals) so the headline moves
        with the by-region table instead of contradicting it. The TARGET then
        follows §F.2 one level down: only a REGION-level plan is regionally
        attributable, so a company-level plan yields an honest absence here
        rather than a company number printed beside one region's bookings.
        """
        from src.services import revenue_formulas as rf
        from src.services.opportunity_service import region_filter_condition

        tgt_svc = TargetService(self.session, self.actor)
        targets = await tgt_svc.list_targets(fiscal_year=fiscal_year)
        # A region narrowing decides the level, even when a salesperson is
        # also given. §F.2 is the rule in both directions: a plan counts only
        # at the level you are looking at. A company plan is not divisible by
        # region, and a rep plan is not divisible by region either -- so
        # "rep X, in EMEA" draws on NO plan and says so (target absent,
        # attainment null) rather than printing the rep's whole-year number
        # beside one region's bookings, which would read as underachievement.
        if region_id is not None:
            level_rows = [
                t for t in targets
                if getattr(t, "region_id", None) is not None
                and str(t.region_id) == str(region_id)
            ]
            target_level = "region"
        elif self.is_region_scoped:
            # THE SAME §F.2 RULE, reached from the other direction.
            #
            # The branch above fires when a caller ASKS for one region. This
            # one fires when the VIEWER is confined to some — by role, or
            # because an administrator restricted them in Settings → Users.
            # The arithmetic problem is identical and so is the answer.
            #
            # Without this, every other figure on the page narrows to the
            # viewer's regions while the target stays at company level, and
            # attainment becomes their regions' wins over everybody's quota.
            # Observed: a manager confined to three regions read 58.5% —
            # "behind plan" — when the real statement was "these three regions
            # delivered 4.1M against a 7.0M company target". A number that
            # mixes its numerator and denominator is worse than no number,
            # because nothing on the page says it is mixed.
            #
            # So: only REGION-level rows for regions this viewer may see count.
            # If the organisation has only a company-level plan, there is no
            # target at this scope and `target_total` comes out zero, which the
            # caller renders as an honest absence rather than a percentage.
            visible = {str(r) for r in self.effective_region_ids}
            level_rows = [
                t for t in targets
                if getattr(t, "region_id", None) is not None
                and str(t.region_id) in visible
            ]
            # ALL OR NOTHING ACROSS THE VISIBLE REGIONS.
            #
            # A single-region view cannot be partial: either that region has a
            # plan or it has none. A multi-region view can, and a partial one
            # is the bug we just fixed wearing the opposite sign — the
            # numerator counts wins from every region the viewer can see, so a
            # denominator covering only some of them reports attainment HIGHER
            # than it is. Three regions, two planned: wins from all three over
            # a plan for two, and nothing on the page says the plan is short.
            #
            # Summing what exists is the tempting answer and it is wrong for
            # the same reason printing the company plan was wrong: the two
            # halves of the ratio would describe different populations. So the
            # plan counts only when it covers every region in view.
            covered = {str(t.region_id) for t in level_rows}
            if visible - covered:
                level_rows = []
            target_level = "region"
            # ...and if the viewer is ALSO confined to their own records, the
            # numerator narrowed twice while this narrowed once. A region plan
            # covers everybody selling in that region, so measuring one
            # person's wins against it understates them exactly as badly as
            # the company plan did. There is no (region × salesperson) level in
            # the schema, so the honest answer is that no plan describes this
            # scope.
            if self.is_own_records_only:
                level_rows = []
        elif self.is_own_records_only:
            # The ownership twin of the branch above. Every figure on the page
            # has narrowed to this person's own records, so the plan must be
            # their own too — the per-salesperson level, which §F.2 already
            # recognises and the branch below already uses when a caller names
            # a rep. Here the rep is the viewer rather than a parameter.
            #
            # No plan of their own ⇒ no target at this scope. The company plan
            # is not divisible by person any more than it was by region.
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
        # An OFFERING narrowing composes with whichever level was selected,
        # rather than replacing it the way a region narrowing does. Every
        # target row carries a service_offering_id -- company-level rows
        # included -- so a plan IS divisible by offering and this is genuine
        # attribution, not the borrow §F.2 forbids. (A company plan carries no
        # region, which is why that case had to pick its own level instead.)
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

        # Won: SQL sums grouped by currency x outcome over the FULL scoped
        # population (Iron Rule 4 helpers applied directly — no row cap).
        #
        # Amount and currency come from `booked_amount_sql()`, not from
        # `tcv_amount`/`tcv_currency` directly: a deal that CAPTURED a final
        # amount at close books that figure, and the estimate only stands in
        # where nothing was captured. The currency expression must appear in
        # both the select list and the group_by, because a deal can contract in
        # a different currency than it was pursued in and summing across those
        # would be a silent FX error.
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
        # An EXPLICIT narrowing, alongside (never instead of) the actor-driven
        # region scope applied above -- a region-scoped user asking for another
        # region still gets their own scope intersected, not widened.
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

        # Open pipeline: fetch only (amount, probability, currency) for the
        # full scoped open+promised+in-FY population; the WEIGHTING formula
        # itself lives in the Formula Library.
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
            # The WINDOW travels with the number it was computed over, so a
            # caller can never window on one fiscal year while showing a
            # headline built from another -- and a drill-through to the deals
            # behind this figure can reproduce the exact population without
            # re-deriving fiscal math anywhere else (rule 5).
            # Half-open [start, end): `end` is EXCLUSIVE, matching
            # fiscal_year_bounds and _build_list_conditions.
            "period_start": fy_start,
            "period_end": fy_end,
        }

    # ------------------------------------------------------------------
    # FR-T-08 — Booked-revenue run-rate (monthly + quarterly).
    # ------------------------------------------------------------------
    async def booked_revenue_runrate(
        self, fiscal_year: int, reporting_currency: str = "USD",
        region_id: uuid.UUID | str | None = None,
        service_offering_id: uuid.UUID | None = None,
    ) -> dict:
        """FR-T-08 — FIRM bookings by month/quarter (Wave 3 contract).

        Honesty rules (CTO-REVIEW-V1 C-3/H-8): provisional wins are NOT
        revenue and are excluded; the fiscal calendar is honored (the old
        code filtered by calendar year); amounts are FX-converted. The
        ``recognition_basis`` label says what this actually is — the full
        TCV recognized in the close month. True payment-schedule spreading
        is Ledger 3 (RD §H.3) and requires the CLM schedule feed; until it
        exists this is bookings-by-month, and it says so.
        """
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
        # The SAME narrowing the cumulative read takes, or the month chart
        # draws the whole org under a headline showing one region -- which is
        # the self-contradiction the fiscal-year window was fixing, one
        # component further down the page.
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
        # Quarter keys are FISCAL quarters (Rule 5): a July close in an
        # April-start org is FY-Q2, not calendar Q3. fiscal_year_and_period
        # (revenue_guards) is the one home for that derivation.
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
        """FIRM bookings closed in [start, end) — the Revenue Domain's
        window aggregate. Consumers (e.g. the Revenue Controller's
        momentum) call this instead of re-deriving sums (one-brain).
        `salesperson_user_id` scopes to one rep's own bookings (mirrors
        `cumulative_forecast`) — powers per-rep Today KPI windows."""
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
        """The full open-deal book: aggregates over EVERY scoped open deal
        (never row-capped — CTO-REVIEW-V1 C-4) plus a bounded top-N sample
        for evidence display. The Revenue Controller consumes this instead
        of scanning deals itself (one-brain, D-1).

        Returns: open_book_weighted, late_period_weighted (expected close in
        the final month of the FY), stale_close_weighted (expected close in
        the past), close_past_count, sample (top deals by weighted, capped),
        fx_indicative.
        """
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

    # ------------------------------------------------------------------
    # FR-T-11 — Carry-over (clone prior fiscal year's GTM targets).
    # ------------------------------------------------------------------
    async def clone_from_prior_fiscal(self, prior_fy: int, new_fy: int) -> int:
        """FR-T-11 — duplicate GtmTarget rows from prior_fy into new_fy as a
        starting point for next-FY planning. Cloned rows are version=1 with
        version_label='cloned_from_FY<prior>'.

        Role-gated to leadership (sales_manager / sales_leader / exec /
        org_admin / super_admin). Returns the number of rows cloned.
        """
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
                # Idempotent — don't duplicate.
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
        """Recompute every promise=TRUE opportunity. Returns count.

        Iron Rule 4 — role-gated to sales_ops / sales_manager / exec /
        org_admin / super_admin. For sales_manager (region-scoped), only
        opportunities in their region are recomputed; for the rest
        (leadership), all opportunities in the org.
        """
        self.require_role("sales_ops", "sales_manager", "exec", "org_admin", "super_admin")
        # Phase 1 implementation: forecast upsert happens on every opportunity mutation
        # via OpportunityService._upsert_forecast. This method is a safety net.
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
        """FR-R-05a + §05.11.

        Returns per-salesperson + cumulative numbers:
          target / bob / won_to_date / provisional / in_pipeline / gap
        """
        if quarter not in (1, 2, 3, 4):
            raise Validation("quarter must be 1..4")

        # Fiscal-honest quarter bounds ([start, end) month arithmetic from
        # the org's fiscal_year_start_month — the old code assumed a
        # calendar FY and even EXCLUDED Dec-31 closes via a date(…,12,31)
        # exclusive bound).
        from src.services.org_settings_service import OrgSettingsService

        org_settings = await OrgSettingsService(self.session, self.actor).get_settings()
        fy_start_month = int(org_settings.fiscal_year_start_month or 1)

        def _add_months(d: date, months: int) -> date:
            m0 = (d.year * 12 + (d.month - 1)) + months
            return date(m0 // 12, m0 % 12 + 1, 1)

        fy_first = date(fiscal_year, fy_start_month, 1)
        period_start = _add_months(fy_first, 3 * (quarter - 1))
        period_end = _add_months(period_start, 3)

        # Iron Rule 4 — quarterly report respects region + restricted-partner.
        # Restricted-partner actors see only their allow-list scope.
        from sqlalchemy import or_

        from src.models.user import User

        # Targets for the FY — scope through list_targets to inherit its
        # region rules; restricted-partner sees no targets at all (and so
        # no report).
        if self.actor.is_restricted_partner:
            # An RP user cannot run the forecast report — no targets are
            # account-scoped, so the metric is undefined for them.
            from src.core.exceptions import PermissionDenied
            raise PermissionDenied(
                "Restricted-partner actors cannot run the quarterly report.",
            )

        # FR-T-10 fix (DA Closure #1 iter-2) — route through TargetService
        # so the latest-version dedup applies. The previous raw select(GtmTarget)
        # below summed every version and double-counted on any org that re-plans
        # mid-year. The DA caught this bypass after the cockpit fix; the
        # quarterly_report is the report FR-T-10 explicitly governs (§05.11).
        #
        # Phase 2 — real per-quarter targets. For each (offering, salesperson,
        # region) key we prefer an explicit quarter-`quarter` row if one was
        # set; otherwise we fall back to annual/4 (the historical even split).
        # `annual` is the collapsed annual-equivalent per key; `q_by_key`
        # holds the raw quarter rows for the requested quarter.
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

        # §F.2 — levels reconcile, NEVER sum. Only the SELECTED level's rows
        # feed the report: with a company plan present, rep-level rows must
        # not add on top of it (the old all-levels bucketing summed
        # company + rep into the cumulative target — the exact double-count
        # select_target_level exists to prevent).
        level_rows, _level = rf.select_target_level(annual)
        if region_id is not None:
            # §F.2 one level down, exactly as `cumulative_forecast` does: a
            # region narrowing may draw only on a REGION-level plan, because a
            # company plan is not divisible by region. No region plan means an
            # honest absence, never a borrowed company number printed beside
            # one region's bookings.
            #
            # Filtered from `annual` (ALL rows), not from `level_rows`:
            # select_target_level may have chosen "company" and discarded every
            # region row, so narrowing the selection would find nothing.
            #
            # The q_by_key lookup below keys on region_id too, so the quarter
            # row it finds is the one for the SAME region — annual and quarter
            # cannot disagree about which plan a narrowing selects.
            level_rows = [
                t for t in annual
                if getattr(t, "region_id", None) is not None
                and str(t.region_id) == str(region_id)
            ]
        reporting_currency = level_rows[0].currency if level_rows else "USD"
        fx_flags: list[bool] = []

        # Per-user buckets accumulate (amount, currency) PAIRS and convert
        # at assembly (C-2 — raw cross-currency addition is forbidden).
        target_by_user: dict[str, list] = defaultdict(list)
        for t in level_rows:
            user_key = str(t.salesperson_user_id) if t.salesperson_user_id else "company"
            k = (t.service_offering_id, t.salesperson_user_id, t.region_id)
            q_row = q_by_key.get(k)
            if q_row is not None:
                # Explicit quarter target set — use it verbatim.
                target_by_user[user_key].append(
                    (q_row.target_amount, q_row.currency)
                )
            else:
                # No quarter-specific plan — even-split the annual figure.
                target_by_user[user_key].append((t.target_amount / 4, t.currency))

        # BoB (delivery-owned; READ-ONLY) — same region filter.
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

        # Opportunities. Attribution rule (BoB number #2, CTO-REVIEW-V1
        # vector 7): WON/provisional belong to the quarter they CLOSED in
        # (close_outcome_at); open pipeline to the quarter it EXPECTS to
        # close in. The old single expected-close window put a deal
        # expected in Q2 but won in Q3 into Q2's "won_to_date".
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
        # EXPLICIT narrowing alongside the actor-driven scope above, never
        # instead of it: a region-scoped user asking for another region still
        # gets the intersection, not a widening.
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
            # Won-scoped ⇒ the resolver, not `tcv_amount`. The currency comes
            # from the resolver too: a deal that contracted in another currency
            # must be converted from THAT one, and pairing a captured amount
            # with the estimate's currency is a silent FX error.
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
        # The owner's NAME travels with the row. Without it the page had the
        # ids and nothing else, so it re-fetched the user directory to label
        # them -- a `sales_manager`+ call, which meant every rep's roll-up
        # read "Unknown user" for every line. Resolved here, where the ids
        # came from rows this actor can already see.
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
            # Library gap (§I #9): target - FIRM bookings. BoB, provisional
            # and pipeline are shown as their own columns — subtracting them
            # all understated the gap by up to 2x a booked deal (F-03 #1).
            gap = rf.gap(target, won)
            rows.append({
                "salesperson_user_id": key if key != "company" else None,
                # None on the company-plan row (it has no owner) and None when
                # the user row is gone -- two different absences the page is
                # free to word differently, which it could not do when the
                # only signal was an empty lookup.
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
                "Phase 1 may show zeros until the Delivery integration is live (Phase 4)."
                # `BobSnapshot` carries no region column -- region is only
                # reachable through the salesperson's user record -- so this
                # ledger CANNOT be narrowed the way opportunities can. Saying
                # so beats letting an org-wide number sit silently under a
                # region-narrowed heading.
                + (
                    " This ledger is org-wide: Book of Business has no region"
                    " dimension, so it is not narrowed by the selected region."
                    if region_id is not None else ""
                )
            ),
        }


class SowService(TenantScopedService):
    """Phase 1 manual SOW attach — Phase 4 will add Claim auto-fetch.

    Spec: §05.06 closed-won-validation.
    """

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

        # CTO-REVIEW-V1 H-1: attaching a SOW promotes WON_PROVISIONAL to a
        # HARD close-won — a revenue-recognition event. It carries the same
        # F-02 interim gate as OpportunityService.close_won: never
        # rep-self-attested.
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
        # Flag (never block) a SOW amount that disagrees with the pursuit TCV —
        # they can legitimately differ, but a mismatch is worth an audit trail.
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
        # Promote provisional → HARD through the ONE canonical close-won path
        # (2026-07-06 domain-audit hardening). Hand-rolling `close_outcome =
        # WON` skipped the evidence gate, account activation, CS handoff and
        # the BoB/Delivery push. The signed SOW IS the governed evidence.
        await opp_svc.close_won(
            opp.id,
            provisional=False,
            won_exception_reason="sow_attached",
            evidence_ref=str(sow.id),
        )
        return sow.id
