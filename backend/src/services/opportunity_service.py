
from __future__ import annotations

import secrets
import uuid
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any, ClassVar

from sqlalchemy import and_, delete, func, or_, select
from sqlalchemy.exc import IntegrityError

from src.core.exceptions import Conflict, DegradedMode, NotFound, Validation
from src.core.logging import get_logger
from src.models.document import Document, DocumentEntityType
from src.models.goal import OpportunityGoalTag
from src.models.lead import Lead, LeadStatus, SqlStatus
from src.models.opportunity import (
    ClosedLostReason,
    CloseOutcome,
    EngagementType,
    OppHeat,
    Opportunity,
    OpportunityPartner,
    OppStage,
    OppSubStatus,
    PartnerType,
)
from src.models.target_bob_forecast import DownSizeEvent, SalesForecast
from src.services.aggregation import (
    DEFAULT_MAX_BUCKETS,
    Bucket,
    SummaryDimension,
    assemble_summary,
    resolve_bucket_labels,
)
from src.services.base import DELETE_ROLES, PIPELINE_WRITE_ROLES, TenantScopedService
from src.services.booked_amount import (
    SOURCE_REP_ENTRY,
    booked_amount,
    booked_amount_sql,
    clear_won_amount,
    set_won_amount,
)
from src.services.stage_transitions import (
    validate_close_won,
    validate_close_won_evidence,
    validate_revert_won,
    validate_stage_transition,
)

log = get_logger(__name__)


def _short_id() -> str:
    return f"OPP-{secrets.token_hex(3).upper()}"


def _as_list(v):
    if v is None:
        return None
    return list(v) if isinstance(v, (list, tuple, set)) else [v]


UNASSIGNED_REGION_ID = "unassigned"
UNASSIGNED_REGION_NAME = "Global (Unassigned)"

MAX_WON_REASONS = 8


def _clean_won_reasons(raw: list[str] | None) -> list[str]:
    if not raw:
        return []
    out: list[str] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, str):
            continue
        value = item.strip()[:255]
        if not value:
            continue
        key = value.casefold()
        if key in seen:
            continue
        seen.add(key)
        out.append(value)
        if len(out) >= MAX_WON_REASONS:
            break
    return out


def region_filter_condition(region_id):
    regions = _as_list(region_id)
    if not regions:
        return None
    real = [r for r in regions if str(r) != UNASSIGNED_REGION_ID]
    conds = []
    if real:
        conds.append(Opportunity.region_id.in_(real))
    if len(real) < len(regions):
        conds.append(Opportunity.region_id.is_(None))
    return conds[0] if len(conds) == 1 else or_(*conds)

def _build_list_conditions(
    *, stage, owner_user_id, account_id, service_offering_id,
    close_outcome, heat, engagement_type, region_id, has_promise, open_only, q,
    close_from=None, close_to=None, outcome_from=None, outcome_to=None,
    tcv_min=None, tcv_max=None, prob_min=None, prob_max=None,
    booked_min=None, booked_max=None,
    date_from=None, date_to=None,
    name_contains=None, account_contains=None,
    primary_contact_id=None,
):
    conds = []
    stages = _as_list(stage)
    outcomes = _as_list(close_outcome)
    stage_or = []
    if stages:
        c = Opportunity.stage.in_(stages)
        if open_only:
            c = and_(c, Opportunity.close_outcome.is_(None))
        stage_or.append(c)
    if outcomes:
        stage_or.append(Opportunity.close_outcome.in_(outcomes))
    if stage_or:
        conds.append(stage_or[0] if len(stage_or) == 1 else or_(*stage_or))
    elif open_only:
        conds.append(Opportunity.close_outcome.is_(None))
    owners = _as_list(owner_user_id)
    if owners:
        conds.append(Opportunity.owner_user_id.in_(owners))
    accounts = _as_list(account_id)
    if accounts:
        conds.append(Opportunity.account_id.in_(accounts))
    contacts = _as_list(primary_contact_id)
    if contacts:
        conds.append(Opportunity.primary_contact_id.in_(contacts))
    offerings = _as_list(service_offering_id)
    if offerings:
        conds.append(Opportunity.service_offering_id.in_(offerings))
    if close_from is not None:
        conds.append(Opportunity.expected_close_date >= close_from)
    if close_to is not None:
        conds.append(Opportunity.expected_close_date < close_to)
    if outcome_from is not None:
        conds.append(Opportunity.close_outcome_at >= outcome_from)
    if outcome_to is not None:
        conds.append(Opportunity.close_outcome_at < outcome_to)
    from src.services.timezone import parse_utc_bound

    _created_from = parse_utc_bound(date_from, end_of_day=False)
    _created_to = parse_utc_bound(date_to, end_of_day=True)
    if _created_from is not None:
        conds.append(Opportunity.created_at >= _created_from)
    if _created_to is not None:
        conds.append(Opportunity.created_at <= _created_to)
    if tcv_min is not None:
        conds.append(Opportunity.tcv_amount >= tcv_min)
    if tcv_max is not None:
        conds.append(Opportunity.tcv_amount <= tcv_max)
    if prob_min is not None:
        conds.append(Opportunity.probability_pct >= prob_min)
    if prob_max is not None:
        conds.append(Opportunity.probability_pct <= prob_max)
    if booked_min is not None or booked_max is not None:
        booked_expr, _ = booked_amount_sql()
        conds.append(
            Opportunity.close_outcome.in_(
                [CloseOutcome.WON, CloseOutcome.WON_PROVISIONAL]
            )
        )
        if booked_min is not None:
            conds.append(booked_expr >= booked_min)
        if booked_max is not None:
            conds.append(booked_expr <= booked_max)
    heats = _as_list(heat)
    if heats:
        conds.append(Opportunity.heat.in_(heats))
    engagements = _as_list(engagement_type)
    if engagements:
        conds.append(Opportunity.engagement_type.in_(engagements))
    region_cond = region_filter_condition(region_id)
    if region_cond is not None:
        conds.append(region_cond)
    if has_promise is not None:
        conds.append(Opportunity.has_promise.is_(has_promise))
    if q and q.strip():
        like = f"%{q.strip()}%"
        from src.models.account import Account as _AcctQ

        conds.append(
            Opportunity.name.ilike(like)
            | Opportunity.short_id.ilike(like)
            | select(_AcctQ.id)
            .where(_AcctQ.id == Opportunity.account_id)
            .where(_AcctQ.name.ilike(like))
            .exists()
        )
    if name_contains and name_contains.strip():
        conds.append(Opportunity.name.ilike(f"%{name_contains.strip()}%"))
    if account_contains and account_contains.strip():
        from src.models.account import Account as _AcctCol

        conds.append(
            select(_AcctCol.id)
            .where(_AcctCol.id == Opportunity.account_id)
            .where(_AcctCol.name.ilike(f"%{account_contains.strip()}%"))
            .exists()
        )
    return conds


def _list_filter_signature() -> tuple[frozenset[str], dict[str, Any]]:
    import inspect

    params = inspect.signature(_build_list_conditions).parameters
    names = frozenset(n for n in params if n != "self")
    defaults = {
        n: (None if p.default is inspect.Parameter.empty else p.default)
        for n, p in params.items()
        if n != "self"
    }
    return names, defaults


LIST_FILTER_NAMES, _LIST_FILTER_DEFAULTS = _list_filter_signature()


def _account_name_sql() -> Any:
    from src.models.account import Account as _AcctS

    return (
        select(_AcctS.name)
        .where(_AcctS.id == Opportunity.account_id)
        .scalar_subquery()
    )


def _owner_name_sql() -> Any:
    from src.models.user import User as _UserS

    return (
        select(_UserS.first_name + " " + _UserS.last_name)
        .where(_UserS.id == Opportunity.owner_user_id)
        .scalar_subquery()
    )


class OpportunityService(TenantScopedService):
    _SORT_COLUMNS: ClassVar[dict[str, str]] = {
        "name": "name",
        "tcv": "tcv_amount",
        "close_date": "expected_close_date",
        "probability": "probability_pct",
        "stage": "stage",
        "heat": "heat",
        "created": "created_at",
        "updated": "updated_at",
    }
    _SORT_EXPRESSIONS: ClassVar[dict[str, Callable[[], Any]]] = {
        "booked": lambda: booked_amount_sql()[0],
        "account": _account_name_sql,
        "owner": _owner_name_sql,
    }

    async def list(
        self,
        *,
        stage: OppStage | list[OppStage] | None = None,
        owner_user_id: uuid.UUID | list[uuid.UUID] | None = None,
        account_id: uuid.UUID | list[uuid.UUID] | None = None,
        primary_contact_id: uuid.UUID | list[uuid.UUID] | None = None,
        service_offering_id: uuid.UUID | list[uuid.UUID] | None = None,
        close_outcome: CloseOutcome | list[CloseOutcome] | None = None,
        heat: OppHeat | list[OppHeat] | None = None,
        engagement_type: EngagementType | list[EngagementType] | None = None,
        region_id: uuid.UUID | list[uuid.UUID] | None = None,
        has_promise: bool | None = None,
        open_only: bool = False,
        q: str | None = None,
        close_from: date | None = None,
        close_to: date | None = None,
        outcome_from: datetime | None = None,
        outcome_to: datetime | None = None,
        tcv_min: Decimal | None = None,
        tcv_max: Decimal | None = None,
        booked_min: Decimal | None = None,
        booked_max: Decimal | None = None,
        prob_min: int | None = None,
        prob_max: int | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
        name_contains: str | None = None,
        account_contains: str | None = None,
        sort: str | None = None,
        order: str = "desc",
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Opportunity], int]:
        stmt = (
            select(Opportunity)
            .where(Opportunity.org_id == self.org_id)
            .where(Opportunity.is_deleted.is_(False))
        )
        stmt = self.apply_region_scope(stmt, Opportunity.region_id)
        stmt = self.apply_ownership_scope(stmt, Opportunity.owner_user_id)
        stmt = await self.apply_restricted_partner_scope(stmt, Opportunity.account_id)
        conds = _build_list_conditions(
            stage=stage, owner_user_id=owner_user_id, account_id=account_id,
            service_offering_id=service_offering_id, close_outcome=close_outcome,
            heat=heat, engagement_type=engagement_type, region_id=region_id,
            has_promise=has_promise, open_only=open_only, q=q,
            close_from=close_from, close_to=close_to,
            outcome_from=outcome_from, outcome_to=outcome_to,
            tcv_min=tcv_min, tcv_max=tcv_max,
            prob_min=prob_min, prob_max=prob_max,
            booked_min=booked_min, booked_max=booked_max,
            date_from=date_from, date_to=date_to,
            name_contains=name_contains, account_contains=account_contains,
            primary_contact_id=primary_contact_id,
        )
        for c in conds:
            stmt = stmt.where(c)
        sort_key = (sort or "").strip().lower()
        if sort_key in self._SORT_EXPRESSIONS:
            sort_col = self._SORT_EXPRESSIONS[sort_key]()
        else:
            sort_col = getattr(
                Opportunity, self._SORT_COLUMNS.get(sort_key, "created_at")
            )
        sort_col = sort_col.asc() if str(order).lower() == "asc" else sort_col.desc()
        stmt = stmt.order_by(sort_col, Opportunity.id).limit(limit).offset(offset)
        items = (await self.session.execute(stmt)).scalars().all()

        total_stmt = (
            select(func.count(Opportunity.id))
            .where(Opportunity.org_id == self.org_id)
            .where(Opportunity.is_deleted.is_(False))
        )
        total_stmt = self.apply_region_scope(total_stmt, Opportunity.region_id)
        total_stmt = self.apply_ownership_scope(total_stmt, Opportunity.owner_user_id)
        total_stmt = await self.apply_restricted_partner_scope(
            total_stmt, Opportunity.account_id
        )
        for c in conds:
            total_stmt = total_stmt.where(c)
        total = int((await self.session.execute(total_stmt)).scalar_one() or 0)
        return list(items), total

    _SUMMARIZE_DIMENSIONS: ClassVar[dict[str, SummaryDimension]] = {
        "stage": SummaryDimension(
            expr=lambda: Opportunity.stage,
            order=tuple(s.value for s in OppStage),
        ),
        "heat": SummaryDimension(expr=lambda: Opportunity.heat),
        "close_outcome": SummaryDimension(
            expr=lambda: Opportunity.close_outcome, null_label="open"
        ),
        "engagement_type": SummaryDimension(
            expr=lambda: Opportunity.engagement_type
        ),
        "owner": SummaryDimension(
            expr=lambda: Opportunity.owner_user_id, labels="user"
        ),
        "account": SummaryDimension(
            expr=lambda: Opportunity.account_id,
            labels="account",
            cite_kind="account",
        ),
        "region": SummaryDimension(
            expr=lambda: Opportunity.region_id, labels="region"
        ),
        "service_offering": SummaryDimension(
            expr=lambda: Opportunity.service_offering_id, labels="offering"
        ),
        "currency": SummaryDimension(expr=lambda: Opportunity.tcv_currency),
        "close_month": SummaryDimension(
            expr=lambda: func.date_trunc(
                "month", Opportunity.expected_close_date
            ),
            null_label="(no close date)",
        ),
    }

    async def summarize(
        self,
        *,
        group_by: str = "stage",
        include_weighted: bool = True,
        max_buckets: int = DEFAULT_MAX_BUCKETS,
        **filters: Any,
    ) -> dict[str, Any]:
        dim = self._SUMMARIZE_DIMENSIONS.get(group_by)
        if dim is None:
            raise Validation(
                f"Opportunities cannot be grouped by {group_by!r}. Supported: "
                + ", ".join(sorted(self._SUMMARIZE_DIMENSIONS))
                + "."
            )
        unknown = sorted(set(filters) - LIST_FILTER_NAMES)
        if unknown:
            raise Validation(
                f"Unknown opportunity filter(s): {', '.join(unknown)}. "
                f"Supported: {', '.join(sorted(LIST_FILTER_NAMES))}."
            )
        conds = _build_list_conditions(**{**_LIST_FILTER_DEFAULTS, **filters})
        key = dim.expr()

        async def _scoped(stmt):
            stmt = stmt.where(Opportunity.org_id == self.org_id).where(
                Opportunity.is_deleted.is_(False)
            )
            stmt = self.apply_region_scope(stmt, Opportunity.region_id)
            stmt = self.apply_ownership_scope(stmt, Opportunity.owner_user_id)
            stmt = await self.apply_restricted_partner_scope(
                stmt, Opportunity.account_id
            )
            for c in conds:
                stmt = stmt.where(c)
            return stmt

        booked_expr, _ = booked_amount_sql()
        won_only = Opportunity.close_outcome.in_(
            [CloseOutcome.WON, CloseOutcome.WON_PROVISIONAL]
        )
        agg = await _scoped(
            select(
                key.label("bucket_key"),
                Opportunity.tcv_currency,
                func.count(Opportunity.id),
                func.coalesce(func.sum(Opportunity.tcv_amount), 0),
                func.coalesce(
                    func.sum(booked_expr).filter(won_only), 0
                ),
                func.coalesce(func.count(Opportunity.id).filter(won_only), 0),
            )
        )
        agg = agg.group_by(key, Opportunity.tcv_currency)
        buckets = [
            Bucket(
                key=k,
                currency=ccy,
                count=int(n or 0),
                value=Decimal(str(v or 0)),
                booked=Decimal(str(booked or 0)),
                won_count=int(won or 0),
            )
            for k, ccy, n, v, booked, won in (
                await self.session.execute(agg)
            ).all()
        ]

        if include_weighted:
            from src.services import revenue_formulas as rf

            pair_stmt = await _scoped(
                select(
                    key.label("bucket_key"),
                    Opportunity.tcv_currency,
                    Opportunity.tcv_amount,
                    Opportunity.probability_pct,
                )
            )
            pairs: dict[tuple[Any, Any], list[tuple[Decimal | None, int | None]]] = {}
            for k, ccy, amount, prob in (
                await self.session.execute(pair_stmt)
            ).all():
                pairs.setdefault((k, ccy), []).append((amount, prob))
            weighted_by_key = {
                pair_key: rf.weighted_pipeline(items)
                for pair_key, items in pairs.items()
            }
            for b in buckets:
                b.weighted = weighted_by_key.get((b.key, b.currency))

        labels: dict[uuid.UUID, str] = {}
        if dim.labels:
            labels = await resolve_bucket_labels(
                self.session,
                kind=dim.labels,
                ids=[b.key for b in buckets],
                org_id=self.org_id,
            )
        return assemble_summary(
            buckets,
            group_by=group_by,
            dimension=dim,
            labels=labels,
            max_buckets=max_buckets,
            measure="tcv",
            weighted_measure="weighted" if include_weighted else None,
            booked_measure="booked",
            bucket_noun=f"{group_by} groups",
        )

    async def get(self, opportunity_id: uuid.UUID) -> Opportunity:
        stmt = (
            select(Opportunity)
            .where(Opportunity.org_id == self.org_id)
            .where(Opportunity.id == opportunity_id)
            .where(Opportunity.is_deleted.is_(False))
        )
        stmt = self.apply_region_scope(stmt, Opportunity.region_id)
        stmt = self.apply_ownership_scope(stmt, Opportunity.owner_user_id)
        stmt = await self.apply_restricted_partner_scope(stmt, Opportunity.account_id)
        opp = (await self.session.execute(stmt)).scalar_one_or_none()
        if opp is None:
            raise NotFound("Opportunity not found.")
        return opp

    async def create(
        self,
        *,
        name: str,
        account_id: uuid.UUID | None,
        service_offering_id: uuid.UUID,
        region_id: uuid.UUID,
        tcv_currency: str,
        tcv_amount: Decimal | None = None,
        expected_close_date: date | None = None,
        primary_contact_id: uuid.UUID | None = None,
        originating_lead_id: uuid.UUID | None = None,
        engagement_type: EngagementType | None = None,
        rfp_flag: bool = False,
        poc_required: bool = False,
        heat: OppHeat = OppHeat.COLD,
        probability_pct: int = 0,
        has_promise: bool = True,
        owner_user_id: uuid.UUID | None = None,
        additional_service_offering_ids: list[uuid.UUID] | None = None,
    ) -> Opportunity:
        self.require_role(*PIPELINE_WRITE_ROLES)
        if not 0 <= probability_pct <= 100:
            raise Validation("probability_pct must be 0..100")
        if not self.region_allows(region_id):
            from src.core.exceptions import PermissionDenied
            raise PermissionDenied(
                "Cannot create an opportunity outside your region.",
                details={"actor_regions": sorted(str(r) for r in self.effective_region_ids),
                         "requested_region": str(region_id)},
            )
        await self.assert_region_in_org(region_id)
        if account_id is not None:
            await self.assert_account_visible(account_id)
        from src.models.service_offering import ServiceOffering

        await self.assert_in_org(
            ServiceOffering, service_offering_id, label="Service offering"
        )
        if primary_contact_id is not None:
            if account_id is None:
                raise Validation(
                    "A deal with no account cannot carry a primary contact — "
                    "there is no account to check the contact against.",
                )
            await self.assert_contact_on_account(primary_contact_id, account_id)
        if originating_lead_id is not None:
            await self.assert_in_org(Lead, originating_lead_id, label="Lead")
        opp = Opportunity(
            org_id=self.org_id,
            short_id=_short_id(),
            name=name,
            account_id=account_id,
            primary_contact_id=primary_contact_id,
            originating_lead_id=originating_lead_id,
            owner_user_id=owner_user_id or self.actor.user_id,
            service_offering_id=service_offering_id,
            stage=OppStage.QUALIFYING,
            stage_changed_at=datetime.now(UTC),
            heat=heat,
            probability_pct=probability_pct,
            has_promise=has_promise,
            tcv_amount=tcv_amount,
            tcv_currency=tcv_currency,
            expected_close_date=expected_close_date,
            engagement_type=engagement_type,
            rfp_flag=rfp_flag,
            poc_required=poc_required,
            region_id=region_id,
        )
        self.session.add(opp)
        await self.session.flush()
        await self.write_audit(
            action="opportunity.created",
            entity_type="opportunities",
            entity_id=opp.id,
            context={"name": name, "stage": opp.stage.value},
        )
        if additional_service_offering_ids:
            from src.models.opportunity import OpportunityServiceOffering
            seen: set[uuid.UUID] = {service_offering_id}
            for off_id in additional_service_offering_ids:
                if off_id in seen:
                    continue
                seen.add(off_id)
                await self.assert_in_org(ServiceOffering, off_id, label="Service offering")
                self.session.add(OpportunityServiceOffering(
                    org_id=self.org_id, opportunity_id=opp.id, service_offering_id=off_id,
                ))
            await self.session.flush()
        await self._upsert_forecast(opp)
        return opp

    async def convert_lead(self, *, lead_id: uuid.UUID, **kwargs: Any) -> Opportunity:
        self.require_role(*PIPELINE_WRITE_ROLES)
        from src.schemas.account import AccountCreate
        from src.services.account_service import AccountService
        from src.services.lead_service import LeadService
        lead = await LeadService(self.session, self.actor).get(lead_id)
        if lead.status == LeadStatus.DISQUALIFIED:
            raise Conflict("Lead is disqualified and cannot be converted.")
        if lead.sql_status != SqlStatus.APPROVED:
            raise Conflict("Lead must be SQL-approved before conversion.")
        if lead.converted_opportunity_id is not None:
            raise Conflict("Lead already converted.")
        if lead.account_id is None:
            auto_name = kwargs.pop("auto_account_name", None) or lead.company_name
            if not auto_name:
                raise Validation(
                    "Lead has no account_id; pass auto_account_name to create "
                    "a stub Account during conversion, or set lead.account_id "
                    "before calling convert_lead."
                )
            acct_svc = AccountService(self.session, self.actor)
            candidates = await acct_svc.dedup_check(auto_name)
            if candidates and candidates[0].similarity >= 0.92:
                lead.account_id = candidates[0].id
                await self.write_audit(
                    action="lead.account_attached_via_dedup_on_convert",
                    entity_type="leads",
                    entity_id=lead.id,
                    context={
                        "matched_account_id": str(candidates[0].id),
                        "similarity": candidates[0].similarity,
                    },
                )
            else:
                new_acct = await acct_svc.create(
                    AccountCreate(
                        name=auto_name,
                        region_id=lead.region_id,
                        website=lead.company_website,
                        industry_type_id=lead.company_industry_type_id,
                        employee_count=lead.company_employee_count,
                        address_city=lead.company_city,
                        country=lead.company_country,
                    )
                )
                lead.account_id = new_acct.id
                await self.write_audit(
                    action="lead.account_auto_created_on_convert",
                    entity_type="leads",
                    entity_id=lead.id,
                    context={"new_account_id": str(new_acct.id), "name": auto_name},
                )
            await self.session.flush()

        supplied = (kwargs.pop("lead_notes", None) or "").strip()
        if not (lead.description or "").strip():
            if not supplied:
                raise Validation(
                    "This lead has no notes. Add what the ask is before "
                    "converting it — the opportunity is worked by people who "
                    "were not on the first call.",
                    details={"field": "lead_notes"},
                )
            lead.description = supplied
            await self.write_audit(
                action="lead.notes_added_on_convert",
                entity_type="leads",
                entity_id=lead.id,
                context={"chars": len(supplied), "reason": "required to convert"},
            )

        seeded_contact_id: uuid.UUID | None = None
        if (
            lead.primary_contact_id is None
            and lead.account_id is not None
            and lead.contact_first_name
            and lead.contact_last_name
            and lead.contact_email
        ):
            from src.services.contact_service import ContactService
            try:
                contact = await ContactService(self.session, self.actor).create(
                    account_id=lead.account_id,
                    first_name=lead.contact_first_name,
                    last_name=lead.contact_last_name,
                    email=lead.contact_email,
                    phone=lead.contact_phone,
                    title=lead.contact_title,
                )
                lead.primary_contact_id = seeded_contact_id = contact.id
                await self.session.flush()
                await self.write_audit(
                    action="lead.contact_seeded_on_convert",
                    entity_type="leads",
                    entity_id=lead.id,
                    context={"contact_id": str(contact.id), "email": lead.contact_email},
                )
            except (Conflict, Validation):
                pass

        if kwargs.get("tcv_amount") is None and lead.estimated_value is not None:
            kwargs["tcv_amount"] = lead.estimated_value
        if not kwargs.get("tcv_currency") and lead.currency:
            kwargs["tcv_currency"] = lead.currency

        if kwargs.get("heat") is None:
            kwargs["heat"] = OppHeat.WARM

        opp = await self.create(
            originating_lead_id=lead.id,
            account_id=lead.account_id,
            primary_contact_id=lead.primary_contact_id,
            region_id=lead.region_id,
            owner_user_id=lead.owner_user_id,
            **kwargs,
        )
        lead.converted_opportunity_id = opp.id
        lead.status = LeadStatus.CONVERTED
        lead.is_deleted = True
        lead.deleted_at = datetime.now(UTC)
        lead.deleted_by = self.actor.user_id
        await self._carry_documents_to_opportunity(lead=lead, opp=opp)
        await self._carry_research_to_records(lead=lead, new_contact_id=seeded_contact_id)
        await self.write_audit(
            action="lead.converted",
            entity_type="leads",
            entity_id=lead.id,
            context={"opportunity_id": str(opp.id)},
        )
        return opp

    async def _carry_research_to_records(
        self, *, lead: Lead, new_contact_id: uuid.UUID | None
    ) -> None:
        await self.session.flush()
        try:
            from src.services.research_service import ResearchService

            async with self.session.begin_nested():
                await ResearchService(self.session, self.actor).on_lead_converted(
                    lead, new_contact_id=new_contact_id
                )
        except Exception as exc:
            log.warning("research.on_lead_converted_failed", lead=str(lead.id), error=str(exc))

    async def _carry_documents_to_opportunity(
        self, *, lead: Lead, opp: Opportunity
    ) -> None:
        rows = await self.session.execute(
            select(Document).where(
                Document.org_id == self.actor.org_id,
                Document.entity_type == DocumentEntityType.LEAD,
                Document.entity_id == lead.id,
                Document.is_deleted.is_(False),
            )
        )
        docs = list(rows.scalars())
        if not docs:
            return
        for d in docs:
            d.entity_type = DocumentEntityType.OPPORTUNITY
            d.entity_id = opp.id
        await self.session.flush()
        await self.write_audit(
            action="document.carried_to_opportunity",
            entity_type="opportunities",
            entity_id=opp.id,
            context={
                "lead_id": str(lead.id),
                "count": len(docs),
                "document_ids": [str(d.id) for d in docs],
            },
        )

    async def change_stage(
        self, opportunity_id: uuid.UUID, *, new_stage: OppStage, reason: str | None = None
    ) -> Opportunity:
        opp = await self.get(opportunity_id)
        self.require_role(*PIPELINE_WRITE_ROLES)
        prior = opp.stage
        if prior == new_stage:
            return opp
        validate_stage_transition(
            current=prior,
            new=new_stage,
            close_outcome=opp.close_outcome,
            reason=reason,
            tcv_amount=opp.tcv_amount if opp.tcv_amount is not None else Decimal("0"),
            expected_close_date=opp.expected_close_date,
            check_close_date=True,
        )
        opp.stage = new_stage
        opp.stage_changed_at = datetime.now(UTC)
        if prior == OppStage.CLOSING and new_stage != OppStage.CLOSING:
            opp.sub_status = None
        await self.write_audit(
            action="opportunity.stage_changed",
            entity_type="opportunities",
            entity_id=opp.id,
            context={"from": prior.value, "to": new_stage.value, "reason": reason},
        )
        if prior != OppStage.DEVELOPING and new_stage == OppStage.DEVELOPING:
            await self._provision_teams_channel(opp)
            await self._notify_paired_presales_on_developing(opp)
        await self._upsert_forecast(opp)
        try:
            from src.jobs.tasks import reassess_deal

            reassess_deal.delay(str(self.org_id), str(opp.id), "stage_changed")
        except Exception as exc:
            log.warning("deal_coach.enqueue_failed", error=str(exc))
        return opp

    async def reopen_closed_lost(
        self, opportunity_id: uuid.UUID, *, reason: str
    ) -> Opportunity:
        REOPEN_WINDOW_DAYS = 90
        self.require_role("sales_manager", "exec", "org_admin", "super_admin")
        reason_clean = (reason or "").strip()
        if not reason_clean:
            raise Validation("Re-open reason is required.")
        opp = await self.get(opportunity_id)
        if opp.close_outcome is None:
            raise Conflict("Opportunity is already open; nothing to re-open.")
        if opp.close_outcome != CloseOutcome.LOST:
            raise Conflict(
                "Only closed-lost opportunities can be re-opened here. "
                "To correct a mis-booked win, use the governed revert-won "
                "path (manager+, reasoned, audited).",
            )
        if opp.close_outcome_at is None:
            raise Conflict("Cannot determine when this opportunity was closed.")
        age = datetime.now(UTC) - opp.close_outcome_at
        if age > timedelta(days=REOPEN_WINDOW_DAYS):
            raise Conflict(
                f"Closed more than {REOPEN_WINDOW_DAYS} days ago — re-open window expired. "
                "Create a new opportunity instead.",
            )

        prior_outcome = opp.close_outcome
        prior_stage = opp.stage
        opp.close_outcome = None
        opp.close_outcome_at = None
        opp.stage = OppStage.CLOSING
        opp.stage_changed_at = datetime.now(UTC)
        await self.write_audit(
            action="opportunity.reopened",
            entity_type="opportunities",
            entity_id=opp.id,
            context={
                "prior_close_outcome": prior_outcome.value,
                "prior_stage": prior_stage.value,
                "new_stage": OppStage.CLOSING.value,
                "reason": reason_clean,
                "days_since_close": age.days,
            },
        )
        await self._upsert_forecast(opp)
        return opp

    async def revert_won(
        self, opportunity_id: uuid.UUID, *, reason: str
    ) -> Opportunity:
        REOPEN_WINDOW_DAYS = 90
        reason_clean = (reason or "").strip()
        opp = await self.get(opportunity_id)

        is_provisional = opp.close_outcome == CloseOutcome.WON_PROVISIONAL
        if is_provisional and opp.owner_user_id == self.actor.user_id:
            pass
        else:
            self.require_role("sales_manager", "exec", "org_admin", "super_admin")

        if not reason_clean:
            raise Validation("A reason is required to revert a won deal.")

        from src.models.revenue_actual import RevenueActual

        has_actuals = (
            await self.session.execute(
                select(RevenueActual.id)
                .where(RevenueActual.org_id == self.org_id)
                .where(RevenueActual.opportunity_id == opp.id)
                .limit(1)
            )
        ).scalar_one_or_none() is not None
        validate_revert_won(
            close_outcome=opp.close_outcome,
            contract_backed=bool(
                opp.contract_id
                or opp.contract_number
                or opp.contract_status == "executed"
            ),
            has_actuals=has_actuals,
        )
        if opp.close_outcome_at is not None:
            age = datetime.now(UTC) - opp.close_outcome_at
            if age > timedelta(days=REOPEN_WINDOW_DAYS):
                raise Conflict(
                    f"Won more than {REOPEN_WINDOW_DAYS} days ago — the "
                    "correction window has expired. Escalate to revenue ops.",
                )

        prior_outcome = opp.close_outcome
        was_hard = prior_outcome == CloseOutcome.WON
        delivery_was_pushed = opp.handoff_pushed_at is not None

        opp.close_outcome = None
        opp.close_outcome_at = None
        opp.closed_won_reasons = []
        opp.closed_won_notes = None
        opp.stage = OppStage.CLOSING
        opp.stage_changed_at = datetime.now(UTC)
        opp.probability_pct = 0
        opp.has_promise = False
        opp.handoff_pushed_at = None
        reverted_amount = opp.won_amount
        reverted_ccy = opp.won_currency
        clear_won_amount(opp)

        account_deactivated = False
        if was_hard:
            account_deactivated = await self._deactivate_account_on_revert(opp)
            await self._withdraw_cs_handoff_on_revert(opp)

        await self.write_audit(
            action="opportunity.won_reverted",
            entity_type="opportunities",
            entity_id=opp.id,
            context={
                "prior_close_outcome": prior_outcome.value,
                "reason": reason_clean,
                "account_deactivated": account_deactivated,
                "cs_handoff_withdrawn": was_hard,
                "delivery_correction_required": delivery_was_pushed,
                "won_amount_cleared": (
                    str(reverted_amount) if reverted_amount is not None else None
                ),
                "won_currency_cleared": reverted_ccy,
            },
        )
        await self._upsert_forecast(opp)
        return opp

    async def _deactivate_account_on_revert(self, opp: Opportunity) -> bool:
        from src.models.account import Account, AccountStatus

        account = (
            await self.session.execute(
                select(Account).where(
                    Account.id == opp.account_id, Account.org_id == self.org_id
                )
            )
        ).scalar_one_or_none()
        if account is None or account.account_status != AccountStatus.ACTIVE_CUSTOMER:
            return False
        other_win = (
            await self.session.execute(
                select(Opportunity.id)
                .where(Opportunity.org_id == self.org_id)
                .where(Opportunity.account_id == account.id)
                .where(Opportunity.id != opp.id)
                .where(Opportunity.close_outcome == CloseOutcome.WON)
                .where(Opportunity.is_deleted.is_(False))
                .limit(1)
            )
        ).scalar_one_or_none()
        if other_win is not None:
            return False
        account.account_status = AccountStatus.PROSPECT
        await self.session.flush()
        await self.write_audit(
            action="account.deactivated_on_won_revert",
            entity_type="accounts",
            entity_id=account.id,
            context={"opportunity_id": str(opp.id)},
        )
        return True

    async def _withdraw_cs_handoff_on_revert(self, opp: Opportunity) -> None:
        from src.models.customer_success_handoff import CustomerSuccessHandoff

        handoff = (
            await self.session.execute(
                select(CustomerSuccessHandoff).where(
                    CustomerSuccessHandoff.opportunity_id == opp.id,
                    CustomerSuccessHandoff.org_id == self.org_id,
                )
            )
        ).scalars().first()
        if handoff is None:
            return
        await self.session.delete(handoff)
        await self.session.flush()
        await self.write_audit(
            action="cs_handoff.withdrawn_on_won_revert",
            entity_type="opportunities",
            entity_id=opp.id,
            context={"cs_handoff_id": str(handoff.id)},
        )

    async def _notify_paired_presales_on_developing(self, opp: Opportunity) -> None:
        from src.models.agent_decision import NotificationChannel
        from src.services.notification_service import NotificationService
        from src.services.sales_pairing_service import SalesPairingService

        try:
            pairing_svc = SalesPairingService(self.session, self.actor)
            ps_user = await pairing_svc.resolve_presales_for_opp(opp)
            if ps_user is None:
                return
            notif_svc = NotificationService(self.session, self.actor)
            await notif_svc.enqueue(
                recipient_user_id=ps_user.id,
                channel=NotificationChannel.IN_APP,
                title=f"Deal moved to Developing — {opp.name}",
                body=(
                    f"You are the paired pre-sales for this service offering. "
                    f"{opp.name} just entered Developing."
                ),
                linked_entity_type="opportunities",
                linked_entity_id=opp.id,
            )
        except Exception as exc:  # pragma: no cover — never block stage
            log.warning(
                "opportunity.presales_notify.failed",
                opportunity_id=str(opp.id),
                reason=str(exc),
            )

    async def _provision_teams_channel(self, opp: Opportunity) -> None:
        from src.core.exceptions import DegradedMode
        from src.integrations import circuit_breaker
        from src.integrations import graph as graph_integ
        from src.models.agent_decision import TeamsChannel

        existing = (
            await self.session.execute(
                select(TeamsChannel)
                .where(TeamsChannel.org_id == self.org_id)
                .where(TeamsChannel.opportunity_id == opp.id)
            )
        ).scalar_one_or_none()
        if existing is not None:
            return

        try:
            async with circuit_breaker.guarded(
                self.session,
                org_id=self.org_id,
                integration_name="microsoft_graph",
            ):
                channel = await graph_integ.create_opportunity_channel(
                    opportunity_short_id=opp.short_id
                )
            self.session.add(
                TeamsChannel(
                    org_id=self.org_id,
                    opportunity_id=opp.id,
                    teams_channel_id=channel.channel_id,
                    channel_name=channel.channel_name,
                    is_archived=False,
                )
            )
            await self.session.flush()
            await self.write_audit(
                action="opportunity.teams_channel_created",
                entity_type="opportunities",
                entity_id=opp.id,
                context={
                    "channel_id": channel.channel_id,
                    "channel_name": channel.channel_name,
                },
            )
        except DegradedMode as exc:
            await self.write_audit(
                action="opportunity.teams_channel_deferred",
                entity_type="opportunities",
                entity_id=opp.id,
                context={
                    "channel_name_hint": f"opp-{opp.short_id.lower()}",
                    "reason": str(exc)[:300],
                },
            )
            log.warning(
                "opportunity.teams_channel.deferred",
                opportunity_id=str(opp.id),
                reason=str(exc),
            )

    async def set_sub_status(
        self, opportunity_id: uuid.UUID, sub_status: OppSubStatus | None
    ) -> Opportunity:
        opp = await self.get(opportunity_id)
        if opp.stage != OppStage.CLOSING:
            raise Conflict("Sub-status only applies to Closing stage.")
        opp.sub_status = sub_status
        await self.write_audit(
            action="opportunity.sub_status_changed",
            entity_type="opportunities",
            entity_id=opp.id,
            context={"sub_status": sub_status.value if sub_status else None},
        )
        return opp

    async def set_heat(self, opportunity_id: uuid.UUID, heat: OppHeat) -> Opportunity:
        opp = await self.get(opportunity_id)
        prior = opp.heat
        opp.heat = heat
        await self.write_audit(
            action="opportunity.heat_changed",
            entity_type="opportunities",
            entity_id=opp.id,
            context={"prior": prior.value, "new": heat.value},
        )
        return opp

    async def set_probability(self, opportunity_id: uuid.UUID, pct: int) -> Opportunity:
        if not 0 <= pct <= 100:
            raise Validation("probability_pct must be 0..100")
        opp = await self.get(opportunity_id)
        prior = opp.probability_pct
        opp.probability_pct = pct
        await self.write_audit(
            action="opportunity.probability_changed",
            entity_type="opportunities",
            entity_id=opp.id,
            context={"prior": prior, "new": pct},
        )
        await self._upsert_forecast(opp)
        return opp

    async def set_promise(self, opportunity_id: uuid.UUID, has_promise: bool) -> Opportunity:
        opp = await self.get(opportunity_id)
        prior = opp.has_promise
        opp.has_promise = has_promise
        await self.write_audit(
            action="opportunity.promise_set" if has_promise else "opportunity.promise_unset",
            entity_type="opportunities",
            entity_id=opp.id,
            context={"prior": prior, "new": has_promise},
        )
        await self._upsert_forecast(opp)
        return opp

    async def set_proposal_url(
        self,
        opportunity_id: uuid.UUID,
        *,
        url: str | None,
    ) -> Opportunity:
        opp = await self.get(opportunity_id)
        prior = opp.proposal_url
        if url is None:
            opp.proposal_url = None
        else:
            import urllib.parse

            parsed = urllib.parse.urlparse(url)
            if parsed.scheme not in ("http", "https") or not parsed.netloc:
                raise Validation(
                    "proposal_url must be an absolute http(s) URL."
                )
            opp.proposal_url = url
        await self.write_audit(
            action="opportunity.proposal_url_set",
            entity_type="opportunities",
            entity_id=opp.id,
            context={"prior": prior, "new": opp.proposal_url},
        )
        return opp

    async def delete(self, opportunity_id: uuid.UUID) -> None:
        self.require_role(*DELETE_ROLES)
        opp = await self.get(opportunity_id)
        opp.is_deleted = True
        opp.deleted_at = datetime.now(UTC)
        opp.deleted_by = self.actor.user_id
        await self._delete_forecast_rows(opp.id)
        await self.write_audit(
            action="opportunity.deleted",
            entity_type="opportunities",
            entity_id=opp.id,
            context={"by_role": self.actor.role},
        )

    async def list_deleted(
        self, *, limit: int = 50, offset: int = 0
    ) -> tuple[list[Opportunity], int]:
        from sqlalchemy import func

        items = (
            select(Opportunity)
            .where(Opportunity.org_id == self.org_id)
            .where(Opportunity.is_deleted.is_(True))
        )
        items = self.apply_region_scope(items, Opportunity.region_id)
        items = self.apply_ownership_scope(items, Opportunity.owner_user_id)
        items = await self.apply_restricted_partner_scope(items, Opportunity.id)
        total_stmt = (
            select(func.count(Opportunity.id))
            .where(Opportunity.org_id == self.org_id)
            .where(Opportunity.is_deleted.is_(True))
        )
        total_stmt = self.apply_region_scope(total_stmt, Opportunity.region_id)
        total_stmt = self.apply_ownership_scope(total_stmt, Opportunity.owner_user_id)
        total_stmt = await self.apply_restricted_partner_scope(total_stmt, Opportunity.id)
        total = int((await self.session.execute(total_stmt)).scalar() or 0)
        items = items.order_by(Opportunity.deleted_at.desc()).limit(limit).offset(offset)
        rows = list((await self.session.execute(items)).scalars().all())
        return rows, total

    async def _scoped_by_ids(
        self, ids: list[uuid.UUID], *, include_deleted: bool
    ) -> list[Opportunity]:
        stmt = select(Opportunity).where(Opportunity.org_id == self.org_id).where(Opportunity.id.in_(ids))
        if not include_deleted:
            stmt = stmt.where(Opportunity.is_deleted.is_(False))
        stmt = self.apply_region_scope(stmt, Opportunity.region_id)
        stmt = self.apply_ownership_scope(stmt, Opportunity.owner_user_id)
        stmt = await self.apply_restricted_partner_scope(stmt, Opportunity.account_id)
        return list((await self.session.execute(stmt)).scalars().all())

    async def bulk_soft_delete(self, ids: list[uuid.UUID]) -> int:
        self.require_role(*DELETE_ROLES)
        if not ids:
            return 0
        await self.assert_all_in_org(Opportunity, ids, label="opportunities")
        now = datetime.now(UTC)
        n = 0
        for opp in await self._scoped_by_ids(ids, include_deleted=False):
            opp.is_deleted = True
            opp.deleted_at = now
            opp.deleted_by = self.actor.user_id
            n += 1
            await self.write_audit(
                action="opportunity.deleted", entity_type="opportunities", entity_id=opp.id,
                context={"by_role": self.actor.role, "bulk": True},
            )
        return n

    async def bulk_restore(self, ids: list[uuid.UUID]) -> int:
        self.require_role(*DELETE_ROLES)
        if not ids:
            return 0
        await self.assert_all_in_org(Opportunity, ids, label="opportunities")
        n = 0
        for opp in await self._scoped_by_ids(ids, include_deleted=True):
            if not opp.is_deleted:
                continue
            opp.is_deleted = False
            opp.deleted_at = None
            opp.deleted_by = None
            n += 1
            await self.write_audit(
                action="opportunity.restored", entity_type="opportunities", entity_id=opp.id,
                context={"by_role": self.actor.role, "bulk": True},
            )
        return n

    async def update_details(
        self,
        opportunity_id: uuid.UUID,
        *,
        name: str | None = None,
        tcv_amount: Decimal | None = None,
        tcv_currency: str | None = None,
        expected_close_date: date | None = None,
        notes: str | None = None,
        competitor_intel: str | None = None,
        region_id: uuid.UUID | None = None,
        primary_contact_id: uuid.UUID | None = None,
        service_offering_id: uuid.UUID | None = None,
        account_id: uuid.UUID | None = None,
        name_set: bool = False,
        tcv_amount_set: bool = False,
        tcv_currency_set: bool = False,
        expected_close_date_set: bool = False,
        notes_set: bool = False,
        competitor_intel_set: bool = False,
        region_id_set: bool = False,
        primary_contact_id_set: bool = False,
        service_offering_id_set: bool = False,
        account_id_set: bool = False,
        engagement_type: EngagementType | None = None,
        engagement_type_set: bool = False,
    ) -> Opportunity:
        opp = await self.get(opportunity_id)
        self.require_role(*PIPELINE_WRITE_ROLES)
        if opp.owner_user_id != self.actor.user_id:
            self.require_role("sales_manager", "exec", "org_admin", "super_admin")
        if opp.close_outcome is not None:
            raise Conflict(
                "This deal is closed — closed records are immutable. "
                "Reopen it (governed) before editing details.",
            )
        changes: dict[str, dict[str, object]] = {}

        if name_set and name and opp.name != name:
            changes["name"] = {"prior": opp.name, "new": name}
            opp.name = name

        if tcv_amount_set and opp.tcv_amount != tcv_amount:
            changes["tcv_amount"] = {
                "prior": str(opp.tcv_amount) if opp.tcv_amount is not None else None,
                "new": str(tcv_amount) if tcv_amount is not None else None,
            }
            opp.tcv_amount = tcv_amount

        if tcv_currency_set and tcv_currency and opp.tcv_currency != tcv_currency:
            changes["tcv_currency"] = {"prior": opp.tcv_currency, "new": tcv_currency}
            opp.tcv_currency = tcv_currency

        if expected_close_date_set and opp.expected_close_date != expected_close_date:
            changes["expected_close_date"] = {
                "prior": opp.expected_close_date.isoformat() if opp.expected_close_date else None,
                "new": expected_close_date.isoformat() if expected_close_date else None,
            }
            opp.expected_close_date = expected_close_date

        if notes_set and opp.notes != notes:
            changes["notes"] = {
                "prior_len": len(opp.notes) if opp.notes else 0,
                "new_len": len(notes) if notes else 0,
            }
            opp.notes = notes

        if competitor_intel_set and opp.competitor_intel != competitor_intel:
            changes["competitor_intel"] = {
                "prior_len": len(opp.competitor_intel) if opp.competitor_intel else 0,
                "new_len": len(competitor_intel) if competitor_intel else 0,
            }
            opp.competitor_intel = competitor_intel

        if region_id_set and region_id is not None and opp.region_id != region_id:
            if not self.region_allows(region_id):
                from src.core.exceptions import PermissionDenied
                raise PermissionDenied(
                    "Cannot move an opportunity to a region outside your scope.",
                )
            await self.assert_region_in_org(region_id)
            changes["region_id"] = {
                "prior": str(opp.region_id),
                "new": str(region_id),
            }
            opp.region_id = region_id

        if account_id_set and account_id is not None and opp.account_id != account_id:
            await self.assert_account_visible(account_id)
            changes["account_id"] = {
                "prior": str(opp.account_id),
                "new": str(account_id),
            }
            opp.account_id = account_id
            if opp.primary_contact_id is not None and not (
                primary_contact_id_set and primary_contact_id is not None
            ):
                changes["primary_contact_id"] = {
                    "prior": str(opp.primary_contact_id),
                    "new": None,
                    "reason": "contact belonged to the previous account",
                }
                opp.primary_contact_id = None

        if primary_contact_id_set and opp.primary_contact_id != primary_contact_id:
            if primary_contact_id is not None:
                await self.assert_contact_on_account(
                    primary_contact_id, opp.account_id
                )
            changes["primary_contact_id"] = {
                "prior": str(opp.primary_contact_id) if opp.primary_contact_id else None,
                "new": str(primary_contact_id) if primary_contact_id else None,
            }
            opp.primary_contact_id = primary_contact_id

        if service_offering_id_set and service_offering_id is not None and opp.service_offering_id != service_offering_id:
            from src.models.service_offering import ServiceOffering
            await self.assert_in_org(
                ServiceOffering, service_offering_id, label="Service offering"
            )
            changes["service_offering_id"] = {
                "prior": str(opp.service_offering_id),
                "new": str(service_offering_id),
            }
            opp.service_offering_id = service_offering_id

        if engagement_type_set and opp.engagement_type != engagement_type:
            changes["engagement_type"] = {
                "prior": opp.engagement_type.value if opp.engagement_type else None,
                "new": engagement_type.value if engagement_type else None,
            }
            opp.engagement_type = engagement_type

        if not changes:
            return opp

        await self.write_audit(
            action="opportunity.details_updated",
            entity_type="opportunities",
            entity_id=opp.id,
            context={"changes": changes},
        )
        if "tcv_amount" in changes:
            await self._upsert_forecast(opp)
        return opp

    async def tag_goal(self, opportunity_id: uuid.UUID, goal_id: uuid.UUID) -> None:
        opp = await self.get(opportunity_id)
        from src.models.goal import GoalAspiration

        await self.assert_in_org(GoalAspiration, goal_id, label="Goal")
        self.session.add(
            OpportunityGoalTag(
                org_id=self.org_id, opportunity_id=opp.id, goal_id=goal_id
            )
        )
        try:
            await self.session.flush()
        except IntegrityError:
            await self.session.rollback()
            raise Conflict("Goal tag already exists.")
        await self.write_audit(
            action="opportunity.goal_tagged",
            entity_type="opportunities",
            entity_id=opp.id,
            context={"goal_id": str(goal_id)},
        )

    async def untag_goal(self, opportunity_id: uuid.UUID, goal_id: uuid.UUID) -> None:
        opp = await self.get(opportunity_id)
        await self.session.execute(
            delete(OpportunityGoalTag)
            .where(OpportunityGoalTag.org_id == self.org_id)
            .where(OpportunityGoalTag.opportunity_id == opp.id)
            .where(OpportunityGoalTag.goal_id == goal_id)
        )
        await self.write_audit(
            action="opportunity.goal_untagged",
            entity_type="opportunities",
            entity_id=opp.id,
            context={"goal_id": str(goal_id)},
        )

    async def add_partner(
        self,
        opportunity_id: uuid.UUID,
        *,
        partner_name: str,
        partner_type: PartnerType,
    ) -> OpportunityPartner:
        opp = await self.get(opportunity_id)
        partner = OpportunityPartner(
            org_id=self.org_id,
            opportunity_id=opp.id,
            partner_name=partner_name,
            partner_type=partner_type,
        )
        self.session.add(partner)
        try:
            await self.session.flush()
        except Exception:
            await self.session.rollback()
            raise Conflict(f"Partner {partner_name} already attached.")
        await self.write_audit(
            action="opportunity.partner_added",
            entity_type="opportunities",
            entity_id=opp.id,
            context={"partner": partner_name, "type": partner_type.value},
        )
        return partner

    async def list_partners(self, opportunity_id: uuid.UUID) -> list[OpportunityPartner]:
        opp = await self.get(opportunity_id)
        rows = (
            await self.session.execute(
                select(OpportunityPartner)
                .where(OpportunityPartner.opportunity_id == opp.id)
                .order_by(OpportunityPartner.created_at)
            )
        ).scalars().all()
        return list(rows)

    async def remove_partner(
        self, opportunity_id: uuid.UUID, partner_id: uuid.UUID
    ) -> None:
        opp = await self.get(opportunity_id)
        partner = (
            await self.session.execute(
                select(OpportunityPartner)
                .where(OpportunityPartner.id == partner_id)
                .where(OpportunityPartner.opportunity_id == opp.id)
            )
        ).scalar_one_or_none()
        if partner is None:
            raise NotFound("Partner not found on this opportunity.")
        await self.session.delete(partner)
        await self.write_audit(
            action="opportunity.partner_removed",
            entity_type="opportunities",
            entity_id=opp.id,
            context={"partner_id": str(partner_id), "name": partner.partner_name},
        )

    async def list_tagged_goals(self, opportunity_id: uuid.UUID) -> list[uuid.UUID]:
        opp = await self.get(opportunity_id)
        rows = (
            await self.session.execute(
                select(OpportunityGoalTag.goal_id)
                .where(OpportunityGoalTag.org_id == self.org_id)
                .where(OpportunityGoalTag.opportunity_id == opp.id)
            )
        ).all()
        return [r[0] for r in rows]

    async def reassign(
        self, opportunity_id: uuid.UUID, new_owner_user_id: uuid.UUID
    ) -> Opportunity:
        from src.services.base import OPPORTUNITY_OWNER_ROLES

        self.require_role("sales_manager", "exec", "org_admin", "super_admin")
        opp = await self.get(opportunity_id)
        if opp.close_outcome is not None:
            raise Conflict(
                "This deal is closed, so it keeps its owner — the result is "
                "already credited to them. Re-open it first if the owner is "
                "genuinely wrong.",
                details={
                    "opportunity_id": str(opp.id),
                    "close_outcome": opp.close_outcome.value,
                },
            )
        await self.assert_assignable_owner(new_owner_user_id)
        await self.assert_owner_role_allowed(
            new_owner_user_id, OPPORTUNITY_OWNER_ROLES, label="an opportunity"
        )
        prior = opp.owner_user_id
        opp.owner_user_id = new_owner_user_id
        await self.write_audit(
            action="opportunity.owner_changed",
            entity_type="opportunities",
            entity_id=opp.id,
            context={"prior": str(prior), "new": str(new_owner_user_id)},
        )
        return opp

    async def close_won(
        self,
        opportunity_id: uuid.UUID,
        *,
        provisional: bool,
        reasons: list[str] | None = None,
        notes: str | None = None,
        system_authority: str | None = None,
        won_exception_reason: str | None = None,
        evidence_ref: str | None = None,
        won_amount: Decimal | None = None,
        won_currency: str | None = None,
        won_amount_source: str = SOURCE_REP_ENTRY,
    ) -> Opportunity:
        opp = await self.get(opportunity_id)
        validate_close_won(close_outcome=opp.close_outcome, provisional=provisional)
        if not provisional and system_authority is None:
            self.require_role("sales_manager", "exec", "org_admin", "super_admin")
        validate_close_won_evidence(
            provisional=provisional,
            system_authority=system_authority,
            has_contract_ref=bool(opp.contract_id or opp.contract_number),
            won_exception_reason=won_exception_reason,
            evidence_ref=evidence_ref,
        )
        opp.stage = OppStage.CLOSING
        opp.close_outcome = (
            CloseOutcome.WON_PROVISIONAL if provisional else CloseOutcome.WON
        )
        opp.close_outcome_at = datetime.now(UTC)
        opp.probability_pct = 100
        opp.has_promise = True
        amount_captured = set_won_amount(
            opp,
            amount=won_amount,
            currency=won_currency,
            source=won_amount_source,
        )
        if reasons is not None:
            opp.closed_won_reasons = _clean_won_reasons(reasons)
        if notes is not None:
            cleaned_notes = notes.strip()
            opp.closed_won_notes = cleaned_notes or None
        if won_exception_reason and evidence_ref:
            stamp = f"[won-exception: {won_exception_reason}] evidence: {evidence_ref.strip()}"
            opp.closed_won_notes = (
                f"{opp.closed_won_notes}\n{stamp}" if opp.closed_won_notes else stamp
            )
        await self.write_audit(
            action="opportunity.closed_won_provisional" if provisional else "opportunity.closed_won_hard",
            entity_type="opportunities",
            entity_id=opp.id,
            context={
                "provisional": provisional,
                "reasons": list(opp.closed_won_reasons or []),
                "notes": opp.closed_won_notes,
                "system_authority": system_authority,
                "won_exception_reason": won_exception_reason,
                "evidence_ref": evidence_ref.strip() if evidence_ref else None,
                "won_amount": str(opp.won_amount) if amount_captured else None,
                "won_currency": opp.won_currency if amount_captured else None,
                "won_amount_source": opp.won_amount_source if amount_captured else None,
                "amount_basis": (
                    "captured" if amount_captured else "tcv_estimate"
                ),
            },
        )
        await self._upsert_forecast(opp)
        try:
            from src.services.bob_snapshot_service import BobSnapshotService
            await BobSnapshotService(self.session, self.actor).push_closed_won(
                opportunity_id=opp.id,
            )
        except Exception as exc:
            await self.write_audit(
                action="opportunity.closed_won_push_deferred",
                entity_type="opportunities",
                entity_id=opp.id,
                context={"reason": str(exc)[:300]},
            )
            log.warning(
                "opportunity.closed_won.push_deferred",
                opportunity_id=str(opp.id),
                reason=str(exc),
            )

        try:
            from src.services.sow_auto_fetch_service import SowAutoFetchService
            sow_result = await SowAutoFetchService(
                self.session, self.actor
            ).fetch_and_attach(opp.id)
            log.info(
                "opportunity.closed_won.sow_auto_fetch",
                opportunity_id=str(opp.id),
                attached=sow_result is not None,
            )
        except DegradedMode as exc:
            log.warning(
                "opportunity.closed_won.sow_auto_fetch_deferred",
                opportunity_id=str(opp.id),
                reason=str(exc),
            )
        except Exception as exc:
            log.warning(
                "opportunity.closed_won.sow_auto_fetch_failed",
                opportunity_id=str(opp.id),
                reason=str(exc),
            )

        try:
            from src.services.delivery_pmo_handoff_service import (
                DeliveryPmoHandoffService,
            )
            handoff_result = await DeliveryPmoHandoffService(
                self.session, self.actor
            ).push_handoff(opp.id)
            log.info(
                "opportunity.closed_won.delivery_pmo_handoff",
                opportunity_id=str(opp.id),
                status=handoff_result.get("status"),
            )
            if handoff_result.get("status") == "delivered":
                opp.handoff_pushed_at = datetime.now(UTC)
                await self.session.flush()
        except DegradedMode as exc:
            log.warning(
                "opportunity.closed_won.handoff_deferred",
                opportunity_id=str(opp.id),
                reason=str(exc),
            )
        except Exception as exc:
            log.warning(
                "opportunity.closed_won.handoff_failed",
                opportunity_id=str(opp.id),
                reason=str(exc),
            )

        if not provisional:
            await self._activate_account_on_won(opp)
            await self._create_cs_handoff_on_won(opp)
        return opp

    async def _activate_account_on_won(self, opp: Opportunity) -> None:
        from src.models.account import Account, AccountStatus

        account = (
            await self.session.execute(
                select(Account).where(
                    Account.id == opp.account_id, Account.org_id == self.org_id
                )
            )
        ).scalar_one_or_none()
        if account is None or account.account_status == AccountStatus.ACTIVE_CUSTOMER:
            return
        prior = account.account_status.value
        account.account_status = AccountStatus.ACTIVE_CUSTOMER
        await self.session.flush()
        await self.write_audit(
            action="account.activated_on_won",
            entity_type="accounts",
            entity_id=account.id,
            context={"prior_status": prior, "opportunity_id": str(opp.id)},
        )

    async def _create_cs_handoff_on_won(self, opp: Opportunity) -> None:
        try:
            from src.services.action_engine import ActionEngine

            evidence = [f"opportunity:{opp.id}"]
            if opp.contract_id:
                evidence.append(f"contract:{opp.contract_id}")
            summary = (
                f"{opp.name} is now an active customer"
                + (f" (contract {opp.contract_number})" if opp.contract_number else "")
                + ". Sales→CS handoff: onboard and confirm success criteria."
            )
            await ActionEngine(self.session, self.actor).submit(
                intent_type="create_cs_handoff",
                subject_type="opportunities",
                subject_id=opp.id,
                payload={
                    "opportunity_id": str(opp.id),
                    "account_id": str(opp.account_id),
                    "summary": summary,
                },
                evidence_refs=evidence,
                actor_kind="agent",
                actor_agent_id="platform",
                trigger_ref=f"opportunity:{opp.id}:cs_handoff",
                rationale="Deal won and account activated — hand off to Customer Success.",
                on_behalf_of_user_id=opp.owner_user_id,
            )
        except Exception as exc:
            await self.write_audit(
                action="opportunity.cs_handoff_deferred",
                entity_type="opportunities",
                entity_id=opp.id,
                context={"reason": str(exc)[:300]},
            )
            log.warning(
                "opportunity.closed_won.cs_handoff_failed",
                opportunity_id=str(opp.id),
                reason=str(exc),
            )

    async def close_lost(
        self,
        opportunity_id: uuid.UUID,
        *,
        reason: ClosedLostReason,
        competitor: str | None = None,
        notes: str | None = None,
    ) -> Opportunity:
        opp = await self.get(opportunity_id)
        self.require_role(*PIPELINE_WRITE_ROLES)
        if opp.close_outcome is not None:
            raise Conflict("Opportunity already closed.")
        if reason == ClosedLostReason.COMPETITION and not competitor:
            raise Validation("competitor field required when reason=competition.")
        opp.stage = OppStage.CLOSING
        opp.close_outcome = CloseOutcome.LOST
        opp.close_outcome_at = datetime.now(UTC)
        opp.closed_lost_reason = reason
        opp.closed_lost_competitor = competitor
        opp.closed_lost_notes = notes
        opp.probability_pct = 0
        opp.has_promise = False
        await self.write_audit(
            action="opportunity.closed_lost",
            entity_type="opportunities",
            entity_id=opp.id,
            context={
                "reason": reason.value,
                "competitor": competitor,
                "notes_present": notes is not None,
            },
        )
        await self._upsert_forecast(opp)
        return opp

    async def apply_down_size(
        self,
        opportunity_id: uuid.UUID,
        *,
        new_tcv: Decimal,
        currency: str,
        new_end_date: date | None,
        reason: str | None = None,
        supporting_email_ref: str | None = None,
    ) -> Opportunity:
        opp = await self.get(opportunity_id)
        if opp.close_outcome not in (CloseOutcome.WON, CloseOutcome.WON_PROVISIONAL):
            raise Conflict("Down-size applies to closed-won opportunities only.")
        if opp.tcv_amount is None:
            raise Validation("Original TCV is unknown.")
        if (currency or "").upper() != (opp.tcv_currency or "").upper():
            raise Validation(
                f"Down-size must be stated in the deal's currency "
                f"({opp.tcv_currency}); got {currency!r}."
            )
        if new_tcv >= opp.tcv_amount:
            raise Validation("new_tcv must be less than current TCV for a down-size.")

        from src.services.org_settings_service import OrgSettingsService
        from src.services.revenue_guards import (
            downsize_reduction_pct,
            requires_exec_approval,
        )
        settings = await OrgSettingsService(self.session, self.actor).get_settings()
        threshold_pct = settings.down_size_approval_threshold
        delta_pct = downsize_reduction_pct(opp.tcv_amount, new_tcv)
        if requires_exec_approval(delta_pct, threshold_pct) and self.actor.role not in (
            "sales_manager", "exec", "org_admin", "super_admin",
        ):
            raise Conflict(
                f"Down-size > {threshold_pct:g}% requires sales_manager approval."
            )

        original_tcv = opp.tcv_amount
        down_size_event = DownSizeEvent(
            org_id=self.org_id,
            opportunity_id=opp.id,
            applied_at=datetime.now(UTC),
            applied_by_user_id=self.actor.user_id,
            original_tcv=original_tcv,
            new_tcv=new_tcv,
            currency=currency,
            original_end_date=opp.expected_close_date,
            new_end_date=new_end_date,
            reason=reason,
            supporting_email_ref=supporting_email_ref,
        )
        self.session.add(down_size_event)
        opp.tcv_amount = new_tcv
        opp.tcv_currency = currency
        if new_end_date:
            opp.expected_close_date = new_end_date
        await self.write_audit(
            action="opportunity.down_sized",
            entity_type="opportunities",
            entity_id=opp.id,
            context={"delta_pct": delta_pct, "new_tcv": str(new_tcv), "reason": reason},
        )
        await self._upsert_forecast(opp)
        await self.session.flush()

        try:
            from src.services.bob_snapshot_service import BobSnapshotService
            await BobSnapshotService(self.session, self.actor).push_closed_won_adjustment(
                opportunity_id=opp.id,
                down_size_event_id=down_size_event.id,
                original_tcv=original_tcv,
                new_tcv=new_tcv,
                currency=currency,
                new_end_date=new_end_date,
                reason=reason,
            )
        except Exception as exc:
            await self.write_audit(
                action="opportunity.down_size_push_deferred",
                entity_type="opportunities",
                entity_id=opp.id,
                context={"reason": str(exc)[:300]},
            )
            log.warning(
                "opportunity.down_size.push_deferred",
                opportunity_id=str(opp.id),
                reason=str(exc),
            )
        return opp

    async def _delete_forecast_rows(self, opportunity_id: uuid.UUID) -> int:
        from sqlalchemy import delete as sa_delete

        res = await self.session.execute(
            sa_delete(SalesForecast)
            .where(SalesForecast.org_id == self.org_id)
            .where(SalesForecast.opportunity_id == opportunity_id)
        )
        return int(res.rowcount or 0)

    async def _upsert_forecast(self, opp: Opportunity) -> None:
        existing = (
            await self.session.execute(
                select(SalesForecast)
                .where(SalesForecast.org_id == self.org_id)
                .where(SalesForecast.opportunity_id == opp.id)
            )
        ).scalar_one_or_none()

        forecast_currency = opp.tcv_currency
        if opp.close_outcome == CloseOutcome.LOST:
            forecast_amount = Decimal("0")
        elif opp.close_outcome in (CloseOutcome.WON, CloseOutcome.WON_PROVISIONAL):
            booked = booked_amount(opp)
            forecast_amount = booked.amount or Decimal("0")
            forecast_currency = booked.currency
        elif opp.tcv_amount is None:
            forecast_amount = Decimal("0")
        elif opp.has_promise:
            from src.services import revenue_formulas as rf
            forecast_amount = rf.weighted_pipeline([(opp.tcv_amount, opp.probability_pct)])
        else:
            forecast_amount = Decimal("0")

        now = datetime.now(UTC)
        if existing is None:
            self.session.add(
                SalesForecast(
                    org_id=self.org_id,
                    opportunity_id=opp.id,
                    tcv_amount=opp.tcv_amount or Decimal("0"),
                    tcv_currency=opp.tcv_currency,
                    probability_pct=opp.probability_pct,
                    expected_close_date=opp.expected_close_date,
                    stage=opp.stage,
                    has_promise=opp.has_promise,
                    forecast_amount=forecast_amount,
                    forecast_currency=forecast_currency,
                    recomputed_at=now,
                )
            )
        else:
            existing.tcv_amount = opp.tcv_amount or Decimal("0")
            existing.tcv_currency = opp.tcv_currency
            existing.probability_pct = opp.probability_pct
            existing.expected_close_date = opp.expected_close_date
            existing.stage = opp.stage
            existing.has_promise = opp.has_promise
            existing.forecast_amount = forecast_amount
            existing.forecast_currency = forecast_currency
            existing.recomputed_at = now
        await self.session.flush()
