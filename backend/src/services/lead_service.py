
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, ClassVar

from sqlalchemy import and_, func, or_, select

from src.core.exceptions import Conflict, NotFound, PermissionDenied, Validation
from src.models.activity_transcript import Activity, ActivityType
from src.models.lead import Lead, LeadStatus, MqlStatus, SqlStatus
from src.services.aggregation import (
    DEFAULT_MAX_BUCKETS,
    Bucket,
    SummaryDimension,
    assemble_summary,
    resolve_bucket_labels,
)
from src.services.base import (
    DELETE_ROLES,
    LEAD_WRITE_ROLES,
    MQL_APPROVE_ROLES,
    SQL_APPROVE_AT_CREATE_ROLES,
    TenantScopedService,
    humanize_role,
)
from src.services.name_search import person_name_predicate

_UNSET: Any = object()

COMPANY_DETAIL_FIELDS = (
    "company_website",
    "company_industry_type_id",
    "company_employee_count",
    "company_city",
    "company_country",
)
COMPANY_DETAILS_ON_ACCOUNT_LEAD = (
    "Company details belong to a lead for a new company; "
    "this lead is against an account."
)


def _audit_value(value: Any) -> Any:
    return str(value) if isinstance(value, uuid.UUID) else value


def _as_list(v):
    if v is None:
        return None
    return list(v) if isinstance(v, (list, tuple, set)) else [v]


TERMINAL_STATUSES = (LeadStatus.CONVERTED, LeadStatus.DISQUALIFIED)


def _build_lead_list_conditions(
    *, status, mql_status, sql_status, owner_user_id, source_channel,
    has_promise, q, date_from=None, date_to=None, value_min=None, value_max=None,
    subject_contains=None, account_contains=None, account_id=None,
    region_id=None, primary_contact_id=None, contact_contains=None,
):
    conds = []
    if status is not None:
        conds.append(Lead.status.in_(_as_list(status)))
    if mql_status is not None:
        conds.append(Lead.mql_status.in_(_as_list(mql_status)))
    if sql_status is not None:
        conds.append(Lead.sql_status.in_(_as_list(sql_status)))
    if owner_user_id is not None:
        conds.append(Lead.owner_user_id.in_(_as_list(owner_user_id)))
    if source_channel is not None:
        conds.append(Lead.source_channel.in_(_as_list(source_channel)))
    if primary_contact_id is not None:
        conds.append(Lead.primary_contact_id.in_(_as_list(primary_contact_id)))
    if contact_contains and contact_contains.strip():
        from src.models.contact import Contact as _ContactCol

        like_person = f"%{contact_contains.strip()}%"
        typed = person_name_predicate(
            Lead.contact_first_name, Lead.contact_last_name, contact_contains
        )
        linked = person_name_predicate(
            _ContactCol.first_name, _ContactCol.last_name, contact_contains
        )
        conds.append(
            typed
            | Lead.contact_email.ilike(like_person)
            | select(_ContactCol.id)
            .where(_ContactCol.id == Lead.primary_contact_id)
            .where(linked | _ContactCol.email.ilike(like_person))
            .exists()
        )
    if region_id is not None:
        conds.append(Lead.region_id.in_(_as_list(region_id)))
    if has_promise is not None:
        conds.append(Lead.has_promise.is_(has_promise))
    if q and q.strip():
        like = f"%{q.strip()}%"
        from src.models.account import Account as _AcctQ
        from src.models.contact import Contact as _ContactQ

        person = person_name_predicate(
            Lead.contact_first_name, Lead.contact_last_name, q
        )
        linked_person = person_name_predicate(
            _ContactQ.first_name, _ContactQ.last_name, q
        )
        conds.append(
            Lead.subject.ilike(like)
            | Lead.source_channel.ilike(like)
            | Lead.company_name.ilike(like)
            | person
            | Lead.contact_email.ilike(like)
            | select(_AcctQ.id)
            .where(_AcctQ.id == Lead.account_id)
            .where(_AcctQ.name.ilike(like))
            .exists()
            | select(_ContactQ.id)
            .where(_ContactQ.id == Lead.primary_contact_id)
            .where(linked_person | _ContactQ.email.ilike(like))
            .exists()
        )
    from src.services.timezone import parse_utc_bound

    _from = parse_utc_bound(date_from, end_of_day=False)
    _to = parse_utc_bound(date_to, end_of_day=True)
    if _from is not None:
        conds.append(Lead.created_at >= _from)
    if _to is not None:
        conds.append(Lead.created_at <= _to)
    if value_min is not None:
        conds.append(Lead.estimated_value >= value_min)
    if value_max is not None:
        conds.append(Lead.estimated_value <= value_max)
    if subject_contains and subject_contains.strip():
        conds.append(Lead.subject.ilike(f"%{subject_contains.strip()}%"))
    if account_id is not None:
        conds.append(Lead.account_id.in_(_as_list(account_id)))
    if account_contains and account_contains.strip():
        from src.models.account import Account as _AcctCol

        like_acct = f"%{account_contains.strip()}%"
        conds.append(
            Lead.company_name.ilike(like_acct)
            | select(_AcctCol.id)
            .where(_AcctCol.id == Lead.account_id)
            .where(_AcctCol.name.ilike(like_acct))
            .exists()
        )
    return conds


def _lead_filter_signature() -> tuple[frozenset[str], dict[str, Any]]:
    import inspect

    params = inspect.signature(_build_lead_list_conditions).parameters
    names = frozenset(params)
    defaults = {
        n: (None if p.default is inspect.Parameter.empty else p.default)
        for n, p in params.items()
    }
    return names, defaults


LEAD_FILTER_NAMES, _LEAD_FILTER_DEFAULTS = _lead_filter_signature()


def _visibility_clause(*, include_terminal: bool, include_admin_removed: bool = False):
    if not include_terminal:
        return Lead.is_deleted.is_(False)
    terminal_history = [
        Lead.is_deleted.is_(True),
        Lead.status.in_(TERMINAL_STATUSES),
    ]
    if not include_admin_removed:
        terminal_history.append(Lead.admin_removed_at.is_(None))
    return or_(
        Lead.is_deleted.is_(False),
        and_(*terminal_history),
    )


class LeadService(TenantScopedService):
    _SORT_COLUMNS: ClassVar[dict[str, Any]] = {
        "subject": Lead.subject,
        "created": Lead.created_at,
        "status": Lead.status,
        "value": Lead.estimated_value,
        "source": Lead.source_channel,
    }
    _SORT_JOINS: ClassVar[tuple[str, ...]] = ("owner", "account")

    async def list(
        self,
        *,
        status: LeadStatus | list[LeadStatus] | None = None,
        mql_status: MqlStatus | list[MqlStatus] | None = None,
        sql_status: SqlStatus | list[SqlStatus] | None = None,
        owner_user_id: uuid.UUID | list[uuid.UUID] | None = None,
        source_channel: str | list[str] | None = None,
        has_promise: bool | None = None,
        include_terminal: bool = False,
        q: str | None = None,
        sort: str | None = None,
        order: str = "desc",
        date_from: str | None = None,
        date_to: str | None = None,
        value_min: Decimal | None = None,
        value_max: Decimal | None = None,
        subject_contains: str | None = None,
        account_contains: str | None = None,
        account_id: uuid.UUID | list[uuid.UUID] | None = None,
        region_id: uuid.UUID | list[uuid.UUID] | None = None,
        primary_contact_id: uuid.UUID | list[uuid.UUID] | None = None,
        contact_contains: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Lead], int]:
        is_visible = _visibility_clause(include_terminal=include_terminal)

        stmt = (
            select(Lead)
            .where(Lead.org_id == self.org_id)
            .where(is_visible)
        )
        stmt = self.apply_region_scope(stmt, Lead.region_id)
        stmt = self.apply_ownership_scope(stmt, Lead.owner_user_id)
        if self.actor.is_restricted_partner:
            allow = await self.get_allowed_account_ids()
            if not allow:
                return [], 0
            stmt = stmt.where(Lead.account_id.in_(allow))
        conds = _build_lead_list_conditions(
            status=status, mql_status=mql_status, sql_status=sql_status,
            owner_user_id=owner_user_id, source_channel=source_channel,
            has_promise=has_promise, q=q, date_from=date_from, date_to=date_to,
            value_min=value_min, value_max=value_max,
            subject_contains=subject_contains, account_contains=account_contains,
            account_id=account_id, region_id=region_id,
            primary_contact_id=primary_contact_id,
            contact_contains=contact_contains,
        )
        for c in conds:
            stmt = stmt.where(c)

        from src.models.account import Account as _Acct
        from src.models.user import User as _User

        _sort_map = self._SORT_COLUMNS
        sort_key = (sort or "").strip().lower()
        asc = str(order).lower() == "asc"

        def _dir(*cols):
            return [c.asc() if asc else c.desc() for c in cols]

        if sort_key == "owner":
            stmt = stmt.join(_User, Lead.owner_user_id == _User.id, isouter=True)
            stmt = stmt.order_by(*_dir(_User.last_name, _User.first_name), Lead.id)
        elif sort_key == "account":
            stmt = stmt.join(_Acct, Lead.account_id == _Acct.id, isouter=True)
            stmt = stmt.order_by(*_dir(_Acct.name), Lead.id)
        else:
            stmt = stmt.order_by(*_dir(_sort_map.get(sort_key, Lead.created_at)), Lead.id)
        stmt = stmt.limit(limit).offset(offset)
        items = (await self.session.execute(stmt)).scalars().all()

        cnt = (
            select(func.count(Lead.id))
            .where(Lead.org_id == self.org_id)
            .where(is_visible)
        )
        cnt = self.apply_region_scope(cnt, Lead.region_id)
        cnt = self.apply_ownership_scope(cnt, Lead.owner_user_id)
        if self.actor.is_restricted_partner:
            allow = await self.get_allowed_account_ids()
            if allow:
                cnt = cnt.where(Lead.account_id.in_(allow))
        for c in conds:
            cnt = cnt.where(c)
        total = int((await self.session.execute(cnt)).scalar_one() or 0)
        return list(items), total

    _SUMMARIZE_DIMENSIONS: ClassVar[dict[str, SummaryDimension]] = {
        "status": SummaryDimension(
            expr=lambda: Lead.status, order=tuple(s.value for s in LeadStatus)
        ),
        "mql_status": SummaryDimension(expr=lambda: Lead.mql_status),
        "sql_status": SummaryDimension(expr=lambda: Lead.sql_status),
        "source_channel": SummaryDimension(
            expr=lambda: Lead.source_channel, null_label="(no source)"
        ),
        "owner": SummaryDimension(expr=lambda: Lead.owner_user_id, labels="user"),
        "account": SummaryDimension(
            expr=lambda: Lead.account_id,
            labels="account",
            cite_kind="account",
            null_label="(net-new company)",
        ),
        "region": SummaryDimension(expr=lambda: Lead.region_id, labels="region"),
        "currency": SummaryDimension(expr=lambda: Lead.currency),
        "created_month": SummaryDimension(
            expr=lambda: func.date_trunc("month", Lead.created_at)
        ),
    }

    async def summarize(
        self,
        *,
        group_by: str = "status",
        include_terminal: bool = False,
        max_buckets: int = DEFAULT_MAX_BUCKETS,
        **filters: Any,
    ) -> dict[str, Any]:
        dim = self._SUMMARIZE_DIMENSIONS.get(group_by)
        if dim is None:
            raise Validation(
                f"Leads cannot be grouped by {group_by!r}. Supported: "
                + ", ".join(sorted(self._SUMMARIZE_DIMENSIONS))
                + "."
            )
        unknown = sorted(set(filters) - LEAD_FILTER_NAMES)
        if unknown:
            raise Validation(
                f"Unknown lead filter(s): {', '.join(unknown)}. "
                f"Supported: {', '.join(sorted(LEAD_FILTER_NAMES))}."
            )
        is_visible = _visibility_clause(include_terminal=include_terminal)
        conds = _build_lead_list_conditions(
            **{**_LEAD_FILTER_DEFAULTS, **filters}
        )
        key = dim.expr()
        stmt = (
            select(
                key.label("bucket_key"),
                Lead.currency,
                func.count(Lead.id),
                func.coalesce(func.sum(Lead.estimated_value), 0),
            )
            .where(Lead.org_id == self.org_id)
            .where(is_visible)
        )
        stmt = self.apply_region_scope(stmt, Lead.region_id)
        stmt = self.apply_ownership_scope(stmt, Lead.owner_user_id)
        if self.actor.is_restricted_partner:
            allow = await self.get_allowed_account_ids()
            if not allow:
                return assemble_summary(
                    [], group_by=group_by, dimension=dim,
                    max_buckets=max_buckets, measure="estimated_value",
                    bucket_noun=f"{group_by} groups",
                )
            stmt = stmt.where(Lead.account_id.in_(allow))
        for c in conds:
            stmt = stmt.where(c)
        stmt = stmt.group_by(key, Lead.currency)

        buckets = [
            Bucket(key=k, currency=ccy, count=int(n or 0), value=Decimal(str(v or 0)))
            for k, ccy, n, v in (await self.session.execute(stmt)).all()
        ]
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
            measure="estimated_value",
            bucket_noun=f"{group_by} groups",
        )

    async def _assert_industry_exists(self, industry_type_id: uuid.UUID) -> None:
        from src.models.industry_type import IndustryType

        found = await self.session.scalar(
            select(IndustryType.id).where(IndustryType.id == industry_type_id)
        )
        if found is None:
            raise Validation("Industry not found.")

    async def _assert_subject_unique(
        self, subject: str, *, exclude_id: uuid.UUID | None = None
    ) -> None:
        cleaned = (subject or "").strip()
        if not cleaned:
            return
        stmt = (
            select(Lead)
            .where(Lead.org_id == self.org_id)
            .where(func.lower(func.trim(Lead.subject)) == cleaned.lower())
        )
        if exclude_id is not None:
            stmt = stmt.where(Lead.id != exclude_id)
        clash = (await self.session.execute(stmt.limit(1))).scalar_one_or_none()
        if clash is not None:
            where = {
                LeadStatus.CONVERTED: " (already converted to an opportunity)",
                LeadStatus.DISQUALIFIED: " (disqualified)",
            }.get(clash.status, " (deleted)" if clash.is_deleted else "")
            raise Conflict(
                f"A lead named “{clash.subject}” already exists{where}. "
                "Please enter a different name.",
                details={
                    "field": "subject",
                    "conflicting_lead_id": str(clash.id),
                    "conflicting_subject": clash.subject,
                    "conflicting_status": clash.status.value,
                    "conflicting_is_deleted": bool(clash.is_deleted),
                },
            )

    async def _validate_source_channel(self, code: str) -> None:
        from src.models.lead_source import LeadSource
        row = (
            await self.session.execute(
                select(LeadSource)
                .where(LeadSource.org_id == self.org_id)
                .where(LeadSource.code == code)
            )
        ).scalar_one_or_none()
        if row is None:
            raise Validation(
                f"Unknown source channel '{code}'. Add it in Settings → Lead Sources first.",
                details={"code": code},
            )
        if not row.is_active:
            raise Validation(
                f"Source channel '{code}' is disabled. Re-enable it in Settings → Lead Sources.",
                details={"code": code},
            )

    async def create(
        self,
        *,
        subject: str,
        source_channel: str | None = None,
        region_id: uuid.UUID | None,
        source_sub_channel: str | None = None,
        account_id: uuid.UUID | None = None,
        primary_contact_id: uuid.UUID | None = None,
        estimated_value: Decimal | None = None,
        currency: str | None = None,
        contact_first_name: str | None = None,
        contact_last_name: str | None = None,
        contact_email: str | None = None,
        contact_phone: str | None = None,
        contact_title: str | None = None,
        company_name: str | None = None,
        company_website: str | None = None,
        company_industry_type_id: uuid.UUID | None = None,
        company_employee_count: int | None = None,
        company_city: str | None = None,
        company_country: str | None = None,
        description: str | None = None,
        mql_approved: bool = False,
        mql_score: Decimal | None = None,
        sql_approved: bool = False,
    ) -> Lead:
        self.require_role(*LEAD_WRITE_ROLES)
        if not self.region_allows(region_id):
            raise PermissionDenied(
                "Cannot create a lead outside your region.",
                details={"actor_regions": sorted(str(r) for r in self.effective_region_ids),
                         "requested_region": str(region_id)},
            )
        await self.assert_region_in_org(region_id)
        await self._assert_subject_unique(subject)
        if source_channel is not None:
            await self._validate_source_channel(source_channel)
        company_details = {
            "company_website": company_website,
            "company_industry_type_id": company_industry_type_id,
            "company_employee_count": company_employee_count,
            "company_city": company_city,
            "company_country": company_country,
        }
        if account_id is not None and any(v is not None for v in company_details.values()):
            raise Validation(COMPANY_DETAILS_ON_ACCOUNT_LEAD)
        if company_industry_type_id is not None:
            await self._assert_industry_exists(company_industry_type_id)
        if account_id is not None:
            await self.assert_account_visible(account_id)
        elif self.actor.is_restricted_partner:
            raise PermissionDenied(
                "Restricted-partner actors must create leads with an account_id "
                "within their allow-list.",
            )
        if primary_contact_id is not None:
            if account_id is None:
                from src.models.contact import Contact

                await self.assert_in_org(
                    Contact, primary_contact_id, label="Primary contact",
                )
            else:
                await self.assert_contact_on_account(
                    primary_contact_id, account_id,
                )
        lead = Lead(
            org_id=self.org_id,
            subject=subject,
            source_channel=source_channel,
            source_sub_channel=source_sub_channel,
            account_id=account_id,
            primary_contact_id=primary_contact_id,
            owner_user_id=self.actor.user_id,
            region_id=region_id,
            estimated_value=estimated_value,
            currency=(currency.upper() if currency else None),
            contact_first_name=contact_first_name,
            contact_last_name=contact_last_name,
            contact_email=contact_email,
            contact_phone=contact_phone,
            contact_title=contact_title,
            company_name=company_name,
            **company_details,
            description=description,
        )
        self.session.add(lead)
        await self.session.flush()
        await self._apply_creation_qualification(
            lead,
            mql_approved=mql_approved,
            mql_score=mql_score,
            sql_approved=sql_approved,
        )
        await self.write_audit(
            action="lead.created",
            entity_type="leads",
            entity_id=lead.id,
            context={
                "subject": subject,
                "channel": source_channel,
                "estimated_value": str(estimated_value) if estimated_value is not None else None,
                "currency": currency,
            },
        )
        return lead

    async def update(
        self,
        lead_id: uuid.UUID,
        *,
        subject: str | None = None,
        source_channel: str | None = None,
        source_sub_channel: str | None = None,
        account_id: uuid.UUID | None = None,
        region_id: uuid.UUID | None = None,
        primary_contact_id: uuid.UUID | None = _UNSET,
        estimated_value: Decimal | None = None,
        currency: str | None = None,
        contact_first_name: str | None = None,
        contact_last_name: str | None = None,
        contact_email: str | None = None,
        contact_phone: str | None = None,
        contact_title: str | None = None,
        company_name: str | None = None,
        company_website: str | None = _UNSET,
        company_industry_type_id: uuid.UUID | None = _UNSET,
        company_employee_count: int | None = _UNSET,
        company_city: str | None = _UNSET,
        company_country: str | None = _UNSET,
        description: str | None = None,
    ) -> Lead:
        lead = await self.get(lead_id)
        self.require_role(*LEAD_WRITE_ROLES)
        if lead.owner_user_id != self.actor.user_id:
            self.require_role("sales_manager", "exec", "org_admin", "super_admin")

        company_details = {
            "company_website": company_website,
            "company_industry_type_id": company_industry_type_id,
            "company_employee_count": company_employee_count,
            "company_city": company_city,
            "company_country": company_country,
        }
        given_details = {k: v for k, v in company_details.items() if v is not _UNSET}
        if (
            any(v is not None for v in given_details.values())
            and (account_id or lead.account_id) is not None
        ):
            raise Validation(COMPANY_DETAILS_ON_ACCOUNT_LEAD)
        if company_industry_type_id not in (None, _UNSET):
            await self._assert_industry_exists(company_industry_type_id)
        if account_id is not None:
            await self.assert_account_visible(account_id)
        if source_channel is not None and source_channel != lead.source_channel:
            await self._validate_source_channel(source_channel)

        prior: dict[str, object | None] = {}
        changed: dict[str, object | None] = {}

        person_fields = {
            "contact_first_name": contact_first_name,
            "contact_last_name": contact_last_name,
            "contact_email": contact_email,
            "contact_phone": contact_phone,
            "contact_title": contact_title,
            "company_name": company_name,
            "description": description,
        }
        for field, value in person_fields.items():
            if value is not None and value != getattr(lead, field):
                prior[field] = getattr(lead, field)
                changed[field] = value
                setattr(lead, field, value)
        for field, value in given_details.items():
            if value != getattr(lead, field):
                prior[field] = _audit_value(getattr(lead, field))
                changed[field] = _audit_value(value)
                setattr(lead, field, value)

        if subject is not None and subject != lead.subject:
            await self._assert_subject_unique(subject, exclude_id=lead.id)
            prior["subject"] = lead.subject
            changed["subject"] = subject
            lead.subject = subject
        if source_channel is not None and source_channel != lead.source_channel:
            prior["source_channel"] = lead.source_channel
            changed["source_channel"] = source_channel
            lead.source_channel = source_channel
        if source_sub_channel is not None and source_sub_channel != lead.source_sub_channel:
            prior["source_sub_channel"] = lead.source_sub_channel
            changed["source_sub_channel"] = source_sub_channel
            lead.source_sub_channel = source_sub_channel
        if region_id is not None and region_id != lead.region_id:
            if not self.region_allows(region_id):
                raise PermissionDenied(
                    "Cannot move a lead outside your region.",
                    details={"actor_regions": sorted(str(r) for r in self.effective_region_ids),
                             "requested_region": str(region_id)},
                )
            await self.assert_region_in_org(region_id)
            prior["region_id"] = str(lead.region_id)
            changed["region_id"] = str(region_id)
            lead.region_id = region_id
        if account_id is not None and account_id != lead.account_id:
            prior["account_id"] = str(lead.account_id) if lead.account_id else None
            changed["account_id"] = str(account_id)
            lead.account_id = account_id
            if lead.company_name:
                prior["company_name"] = lead.company_name
                changed["company_name"] = None
                lead.company_name = None
            for field in COMPANY_DETAIL_FIELDS:
                if getattr(lead, field) is not None:
                    prior[field] = _audit_value(getattr(lead, field))
                    changed[field] = None
                    setattr(lead, field, None)
            if lead.primary_contact_id is not None and (
                primary_contact_id is _UNSET or primary_contact_id is None
            ):
                prior["primary_contact_id"] = str(lead.primary_contact_id)
                changed["primary_contact_id"] = None
                lead.primary_contact_id = None
        if primary_contact_id is None and lead.primary_contact_id is not None:
            prior["primary_contact_id"] = str(lead.primary_contact_id)
            changed["primary_contact_id"] = None
            lead.primary_contact_id = None
        if (
            primary_contact_id is not _UNSET
            and primary_contact_id is not None
            and primary_contact_id != lead.primary_contact_id
        ):
            if lead.account_id is None:
                raise Validation(
                    "A primary contact can only be set on a lead against an "
                    "existing account.",
                )
            await self.assert_contact_on_account(
                primary_contact_id, lead.account_id
            )
            prior["primary_contact_id"] = (
                str(lead.primary_contact_id) if lead.primary_contact_id else None
            )
            changed["primary_contact_id"] = str(primary_contact_id)
            lead.primary_contact_id = primary_contact_id
        if estimated_value is not None and estimated_value != lead.estimated_value:
            prior["estimated_value"] = (
                str(lead.estimated_value) if lead.estimated_value is not None else None
            )
            changed["estimated_value"] = str(estimated_value)
            lead.estimated_value = estimated_value
        if currency is not None:
            norm = currency.upper()
            if norm != lead.currency:
                prior["currency"] = lead.currency
                changed["currency"] = norm
                lead.currency = norm

        if changed:
            await self.write_audit(
                action="lead.updated",
                entity_type="leads",
                entity_id=lead.id,
                context={"changed": changed, "prior": prior},
            )
        return lead

    async def get(
        self,
        lead_id: uuid.UUID,
        *,
        include_terminal: bool = False,
        include_admin_removed: bool = False,
    ) -> Lead:
        stmt = (
            select(Lead)
            .where(Lead.org_id == self.org_id)
            .where(Lead.id == lead_id)
            .where(_visibility_clause(
                include_terminal=include_terminal,
                include_admin_removed=include_admin_removed,
            ))
        )
        stmt = self.apply_region_scope(stmt, Lead.region_id)
        stmt = self.apply_ownership_scope(stmt, Lead.owner_user_id)
        if self.actor.is_restricted_partner:
            allow = await self.get_allowed_account_ids()
            if not allow:
                raise NotFound("Lead not found.")
            stmt = stmt.where(Lead.account_id.in_(allow))
        lead = (await self.session.execute(stmt)).scalar_one_or_none()
        if lead is None:
            raise NotFound("Lead not found.")
        return lead

    async def _apply_creation_qualification(
        self,
        lead: Lead,
        *,
        mql_approved: bool,
        mql_score: Decimal | None,
        sql_approved: bool,
    ) -> None:
        role = self.actor.role

        if mql_approved:
            if role not in MQL_APPROVE_ROLES:
                raise PermissionDenied(
                    f"The {humanize_role(role)} role isn't permitted to approve "
                    "the MQL gate.",
                    details={"required_any_of": sorted(MQL_APPROVE_ROLES)},
                )
            await self.mql_approve(
                lead.id,
                score=float(mql_score) if mql_score is not None else None,
                rationale="Approved at lead creation",
            )
        elif mql_score is not None:
            await self.set_mql_score(lead.id, score=mql_score)

        if sql_approved:
            if role not in SQL_APPROVE_AT_CREATE_ROLES:
                raise PermissionDenied(
                    f"The {humanize_role(role)} role isn't permitted to approve "
                    "the SQL gate.",
                    details={"required_any_of": sorted(SQL_APPROVE_AT_CREATE_ROLES)},
                )
            if lead.mql_status == MqlStatus.PENDING:
                lead.mql_status = MqlStatus.NOT_APPLICABLE
                await self.write_audit(
                    action="lead.mql_not_applicable",
                    entity_type="leads",
                    entity_id=lead.id,
                    context={
                        "reason": "sales-created lead, SQL approved at creation",
                        "at_creation": True,
                    },
                )
            await self.sql_approve(
                lead.id,
                rationale="Approved at lead creation",
                at_creation=True,
            )

    async def _record_gate_activity(
        self, lead: Lead, *, subject: str, reason: str | None
    ) -> None:
        self.session.add(
            Activity(
                org_id=self.org_id,
                activity_type=ActivityType.NOTE,
                occurred_at=datetime.now(UTC),
                subject=subject,
                body=reason or None,
                lead_id=lead.id,
                owner_user_id=self.actor.user_id,
                owner_role=self.actor.role,
                extracted_by_agent=False,
            )
        )

    async def mql_approve(
        self,
        lead_id: uuid.UUID,
        score: float | None = None,
        rationale: str | None = None,
    ) -> Lead:
        self.require_role("marketing_lead", "sales_manager", "exec", "org_admin", "super_admin")
        lead = await self.get(lead_id)
        if lead.mql_status == MqlStatus.APPROVED:
            return lead
        lead.mql_status = MqlStatus.APPROVED
        lead.mql_score = score
        now = datetime.now(UTC)
        if score is not None:
            lead.mql_scored_at = now
        lead.mql_approved_at = now
        lead.mql_approved_by = self.actor.user_id
        ctx: dict[str, object] = {"score": score}
        if rationale:
            ctx["rationale"] = rationale
        await self.write_audit(
            action="lead.mql_approved",
            entity_type="leads",
            entity_id=lead.id,
            context=ctx,
        )
        await self._record_gate_activity(
            lead, subject="MQL approved", reason=rationale,
        )
        await self._advance_to_qualified_if_gates_cleared(lead)
        return lead

    async def mql_reject(self, lead_id: uuid.UUID, reason: str | None = None) -> Lead:
        self.require_role("marketing_lead", "sales_manager", "exec", "org_admin", "super_admin")
        lead = await self.get(lead_id)
        lead.mql_status = MqlStatus.REJECTED
        await self._close_on_gate_rejection(lead, gate="mql")
        await self.write_audit(
            action="lead.mql_rejected",
            entity_type="leads",
            entity_id=lead.id,
            context={"reason": reason},
        )
        await self._record_gate_activity(
            lead, subject="MQL rejected", reason=reason,
        )
        return lead

    async def set_mql_score(
        self, lead_id: uuid.UUID, *, score: Decimal, agent_recommended: bool = False,
    ) -> Lead:
        self.require_role(*LEAD_WRITE_ROLES)
        lead = await self.get(lead_id)
        if lead.owner_user_id != self.actor.user_id:
            self.require_role(
                "marketing_lead", "sales_manager", "exec", "org_admin", "super_admin",
            )
        lead.mql_score = score
        lead.mql_scored_at = datetime.now(UTC)
        if agent_recommended and lead.mql_status == MqlStatus.PENDING:
            lead.mql_status = MqlStatus.AGENT_RECOMMENDED
        await self.write_audit(
            action="lead.mql_scored",
            entity_type="leads",
            entity_id=lead.id,
            context={"score": str(score), "agent_recommended": agent_recommended},
        )
        return lead

    _REQUIRED_BANT: ClassVar[tuple[str, ...]] = ("budget", "authority", "need")
    _BANT_LABEL: ClassVar[dict[str, str]] = {
        "budget": "Budget Confirmed",
        "authority": "Decision Maker Identified",
        "need": "Business Need Validated",
    }

    async def sql_approve(
        self,
        lead_id: uuid.UUID,
        rationale: str | None = None,
        *,
        bant_override: bool = False,
        at_creation: bool = False,
    ) -> Lead:
        lead = await self.get(lead_id)
        if lead.owner_user_id != self.actor.user_id:
            self.require_role("sales_manager", "exec", "org_admin", "super_admin")
        if lead.status == LeadStatus.DISQUALIFIED:
            raise Conflict(
                "This lead is disqualified. Re-open it first (manager+, with a "
                "reason) — re-qualifying is not something an SQL approval does "
                "quietly on the way past.",
                details={"code": "reopen_before_requalifying"},
            )

        if not at_creation and lead.mql_status not in (
            MqlStatus.APPROVED, MqlStatus.NOT_APPLICABLE
        ):
            raise Conflict(
                "Lead must be MQL-approved (or marked not-applicable) before SQL approval.",
                details={
                    "current_mql_status": lead.mql_status.value,
                    "required_mql_status_any_of": [
                        MqlStatus.APPROVED.value,
                        MqlStatus.NOT_APPLICABLE.value,
                    ],
                },
            )

        bant = lead.bant_state or {}
        missing = [k for k in self._REQUIRED_BANT if not bant.get(k)]
        if missing and not bant_override and not at_creation:
            raise Conflict(
                "Lead isn't fully qualified: "
                + ", ".join(self._BANT_LABEL[k] for k in missing)
                + " not confirmed. Confirm them, or approve with a reason (override).",
                details={
                    "code": "bant_incomplete",
                    "missing": missing,
                    "missing_labels": [self._BANT_LABEL[k] for k in missing],
                },
            )
        if missing and bant_override and not at_creation and not (
            rationale and rationale.strip()
        ):
            raise Validation(
                "Approving with unconfirmed qualification requires a reason.",
                details={"code": "bant_override_needs_reason", "missing": missing},
            )

        lead.sql_status = SqlStatus.APPROVED
        lead.sql_approved_at = datetime.now(UTC)
        lead.sql_approved_by = self.actor.user_id
        override_ctx = (
            {"bant_override": True, "bant_missing": missing} if missing else {}
        )
        await self.write_audit(
            action="lead.sql_approved",
            entity_type="leads",
            entity_id=lead.id,
            context={
                **({"rationale": rationale} if rationale else {}),
                **override_ctx,
                **({"at_creation": True} if at_creation else {}),
                "lead_status_at_approval": lead.status.value,
            },
        )
        await self._record_gate_activity(
            lead, subject="SQL approved", reason=rationale,
        )
        await self._advance_to_qualified_if_gates_cleared(lead)
        return lead

    _PRE_QUALIFIED_STAGES: frozenset[LeadStatus] = frozenset({
        LeadStatus.NEW,
        LeadStatus.ATTEMPTING_CONTACT,
        LeadStatus.ENGAGED,
    })

    async def apply_imported_qualification(
        self,
        lead: Lead,
        *,
        status: str | None = None,
        mql_status: str | None = None,
        sql_status: str | None = None,
        source_ref: str | None = None,
    ) -> None:
        if not any((status, mql_status, sql_status)):
            return
        now = datetime.now(UTC)
        before = {
            "status": lead.status.value,
            "mql_status": lead.mql_status.value,
            "sql_status": lead.sql_status.value,
        }
        if status:
            lead.status = LeadStatus(status)
        if mql_status:
            lead.mql_status = MqlStatus(mql_status)
            if lead.mql_status == MqlStatus.APPROVED:
                lead.mql_approved_at = now
                lead.mql_approved_by = self.actor.user_id
        if sql_status:
            lead.sql_status = SqlStatus(sql_status)
            if lead.sql_status == SqlStatus.APPROVED:
                lead.sql_approved_at = now
                lead.sql_approved_by = self.actor.user_id
        await self.write_audit(
            action="lead.qualification_imported",
            entity_type="leads",
            entity_id=lead.id,
            context={
                "before": before,
                "after": {
                    "status": lead.status.value,
                    "mql_status": lead.mql_status.value,
                    "sql_status": lead.sql_status.value,
                },
                "decided_in_source_system_by": "unknown",
                "source": source_ref or "bulk_import",
            },
        )
        if lead.mql_status == MqlStatus.REJECTED:
            await self._close_on_gate_rejection(lead, gate="mql")
        elif lead.sql_status == SqlStatus.REJECTED:
            await self._close_on_gate_rejection(lead, gate="sql")
        else:
            await self._advance_to_qualified_if_gates_cleared(lead)

    async def _advance_to_qualified_if_gates_cleared(self, lead: Lead) -> None:
        if lead.sql_status != SqlStatus.APPROVED:
            return
        if lead.mql_status != MqlStatus.APPROVED:
            return
        if lead.status not in self._PRE_QUALIFIED_STAGES:
            return
        prior = lead.status
        lead.status = LeadStatus.QUALIFIED
        await self.write_audit(
            action="lead.status_auto_advanced",
            entity_type="leads",
            entity_id=lead.id,
            context={
                "from": prior.value,
                "to": LeadStatus.QUALIFIED.value,
                "trigger": "qualification_gates_cleared",
                "mql_status": lead.mql_status.value,
                "sql_status": lead.sql_status.value,
            },
        )

    async def _close_on_gate_rejection(self, lead: Lead, *, gate: str) -> None:
        if lead.status in (LeadStatus.CONVERTED, LeadStatus.DISQUALIFIED):
            return
        prior = lead.status
        lead.status = LeadStatus.DISQUALIFIED
        await self.write_audit(
            action="lead.status_auto_advanced",
            entity_type="leads",
            entity_id=lead.id,
            context={
                "from": prior.value,
                "to": LeadStatus.DISQUALIFIED.value,
                "trigger": "qualification_gate_rejected",
                "gate": gate,
            },
        )

    REOPEN_WINDOW_DAYS: ClassVar[int] = 90

    _DISQUALIFYING_ACTIONS: ClassVar[tuple[str, ...]] = (
        "lead.status_auto_advanced",
        "lead.closed_without_conversion",
    )

    async def _last_disqualification(self, lead: Lead):
        from src.models.audit_log import AuditLog

        rows = (await self.session.execute(
            select(AuditLog)
            .where(
                AuditLog.org_id == self.actor.org_id,
                AuditLog.entity_type == "leads",
                AuditLog.entity_id == lead.id,
                AuditLog.action.in_(self._DISQUALIFYING_ACTIONS),
            )
            .order_by(AuditLog.created_at.desc())
            .limit(10)
        )).scalars().all()
        for row in rows:
            if row.action == "lead.closed_without_conversion":
                return row
            if (row.context or {}).get("to") == LeadStatus.DISQUALIFIED.value:
                return row
        return None

    async def reopen_lead(self, lead_id: uuid.UUID, *, reason: str) -> Lead:
        self.require_role("sales_manager", "exec", "org_admin", "super_admin")
        reason_clean = (reason or "").strip()
        if not reason_clean:
            raise Validation(
                "A reason is required to re-open a lead.",
                details={"code": "reopen_reason_required"},
            )
        lead = await self.get(
            lead_id, include_terminal=True, include_admin_removed=True,
        )
        if lead.status != LeadStatus.DISQUALIFIED:
            raise Conflict(
                f"This lead is {lead.status.value}, not disqualified — there is "
                "nothing to re-open.",
                details={"current": lead.status.value},
            )
        if lead.admin_removed_at is not None:
            raise Conflict(
                "This lead was removed by an administrator. Restore it from the "
                "recycle bin first, then re-open it.",
                details={"code": "restore_from_recycle_bin_first"},
            )

        closure = await self._last_disqualification(lead)
        prior = None
        days_closed = None
        basis = "defaulted_no_audit_row"
        if closure is not None:
            age = datetime.now(UTC) - closure.created_at
            if age > timedelta(days=self.REOPEN_WINDOW_DAYS):
                raise Conflict(
                    f"Closed more than {self.REOPEN_WINDOW_DAYS} days ago — the "
                    "re-open window has expired. Create a new lead instead.",
                    details={"code": "reopen_window_expired", "days": age.days},
                )
            prior = (closure.context or {}).get("from")
            days_closed = age.days
            basis = "audit_row" if prior else "defaulted_no_prior_stage_recorded"
        else:
            basis = "defaulted_no_audit_row"

        try:
            target = LeadStatus(prior) if prior else LeadStatus.NEW
        except ValueError:
            target = LeadStatus.NEW
        if target in (LeadStatus.DISQUALIFIED, LeadStatus.CONVERTED):
            target = LeadStatus.NEW

        gates_reset = []
        if lead.mql_status == MqlStatus.REJECTED:
            lead.mql_status = MqlStatus.PENDING
            lead.mql_approved_at = None
            lead.mql_approved_by = None
            gates_reset.append("mql")
        if lead.sql_status == SqlStatus.REJECTED:
            lead.sql_status = SqlStatus.PENDING
            lead.sql_approved_at = None
            lead.sql_approved_by = None
            gates_reset.append("sql")

        lead.status = target
        lead.close_without_conversion_reason = None
        soft_delete_lifted = lead.is_deleted
        if soft_delete_lifted:
            lead.is_deleted = False
            lead.deleted_at = None
            lead.deleted_by = None
        await self.write_audit(
            action="lead.reopened",
            entity_type="leads",
            entity_id=lead.id,
            context={
                "from": LeadStatus.DISQUALIFIED.value,
                "to": target.value,
                "reason": reason_clean,
                "gates_reset": gates_reset,
                "prior_stage_basis": basis,
                "soft_delete_lifted": soft_delete_lifted,
                **({"days_closed": days_closed} if days_closed is not None else {}),
            },
        )
        await self._record_gate_activity(
            lead, subject="Lead re-opened", reason=reason_clean,
        )
        return lead

    async def record_first_contact_if_needed(self, lead_id: uuid.UUID) -> None:
        lead = await self.get(lead_id)
        if lead.first_contact_at is None:
            lead.first_contact_at = datetime.now(UTC)
            await self.write_audit(
                action="lead.first_contact_recorded",
                entity_type="leads",
                entity_id=lead.id,
            )

    _FORWARD_FLOW: tuple[LeadStatus, ...] = (
        LeadStatus.NEW,
        LeadStatus.ATTEMPTING_CONTACT,
        LeadStatus.ENGAGED,
    )

    async def auto_advance_status_on_activity(
        self,
        lead_id: uuid.UUID,
        *,
        activity_count: int,
    ) -> None:
        lead = await self.get(lead_id)
        target: LeadStatus | None = None
        if activity_count == 1 and lead.status == LeadStatus.NEW:
            target = LeadStatus.ATTEMPTING_CONTACT
        elif activity_count >= 3 and lead.status == LeadStatus.ATTEMPTING_CONTACT:
            target = LeadStatus.ENGAGED
        if target is None:
            return
        prior = lead.status
        lead.status = target
        await self.write_audit(
            action="lead.status_auto_advanced",
            entity_type="leads",
            entity_id=lead.id,
            context={
                "from": prior.value,
                "to": target.value,
                "trigger": "activity_logged",
                "activity_count": activity_count,
            },
        )

    async def change_status(
        self,
        lead_id: uuid.UUID,
        *,
        new_status: LeadStatus,
        reason: str | None = None,
    ) -> Lead:
        if new_status not in self._FORWARD_FLOW:
            raise Validation(
                "This endpoint only accepts in-flight statuses (new, "
                "attempting_contact, engaged). Use /sql/approve to mark "
                "qualified, /convert to mark converted, /sql/reject to "
                "mark disqualified.",
                details={
                    "requested": new_status.value,
                    "allowed": [s.value for s in self._FORWARD_FLOW],
                },
            )

        lead = await self.get(lead_id)
        prior = lead.status
        if prior == new_status:
            return lead

        if prior not in self._FORWARD_FLOW:
            raise Conflict(
                f"Lead is in a terminal state ({prior.value}); cannot "
                f"change status through this endpoint.",
                details={"current": prior.value, "requested": new_status.value},
            )

        prior_idx = self._FORWARD_FLOW.index(prior)
        new_idx = self._FORWARD_FLOW.index(new_status)
        is_backward = new_idx < prior_idx
        if is_backward:
            self.require_role("sales_manager", "exec", "org_admin", "super_admin")
        else:
            self.require_role(*LEAD_WRITE_ROLES)

        lead.status = new_status
        await self.write_audit(
            action="lead.status_changed",
            entity_type="leads",
            entity_id=lead.id,
            context={
                "from": prior.value,
                "to": new_status.value,
                "direction": "backward" if is_backward else "forward",
                "reason": reason,
            },
        )
        return lead

    async def sql_reject(self, lead_id: uuid.UUID, reason: str | None = None) -> Lead:
        lead = await self.get(lead_id)
        if lead.owner_user_id != self.actor.user_id:
            self.require_role("sales_manager", "exec", "org_admin", "super_admin")
        lead.sql_status = SqlStatus.REJECTED
        await self._close_on_gate_rejection(lead, gate="sql")
        await self.write_audit(
            action="lead.sql_rejected",
            entity_type="leads",
            entity_id=lead.id,
            context={"reason": reason},
        )
        await self._record_gate_activity(
            lead, subject="SQL rejected", reason=reason,
        )
        return lead

    async def set_bant(self, lead_id: uuid.UUID, changes: dict) -> Lead:
        lead = await self.get(lead_id)
        if lead.owner_user_id != self.actor.user_id:
            self.require_role("sales_manager", "exec", "org_admin", "super_admin")
        current = dict(lead.bant_state or {})
        prior_changed: dict[str, bool | None] = {}
        new_changed: dict[str, bool] = {}
        for key, value in changes.items():
            if value is None:
                continue
            if current.get(key) != value:
                prior_changed[key] = current.get(key)
                new_changed[key] = bool(value)
                current[key] = bool(value)
        if not new_changed:
            return lead
        lead.bant_state = current
        await self.write_audit(
            action="lead.bant_updated",
            entity_type="leads",
            entity_id=lead.id,
            context={"prior": prior_changed, "new": new_changed},
        )
        return lead

    async def set_promise(self, lead_id: uuid.UUID, has_promise: bool) -> Lead:
        lead = await self.get(lead_id)
        if lead.owner_user_id != self.actor.user_id:
            self.require_role("sales_manager", "exec", "org_admin", "super_admin")
        prior = lead.has_promise
        lead.has_promise = has_promise
        await self.write_audit(
            action="lead.promise_set" if has_promise else "lead.promise_unset",
            entity_type="leads",
            entity_id=lead.id,
            context={"prior": prior, "new": has_promise},
        )
        return lead

    async def save_captured_contact(self, lead_id: uuid.UUID) -> Lead:
        lead = await self.get(lead_id)
        if lead.owner_user_id != self.actor.user_id:
            self.require_role("sales_manager", "exec", "org_admin", "super_admin")
        if lead.account_id is None:
            raise Validation(
                "Link the lead to an account first — a contact must belong to one. "
                "A net-new (typed-company) lead becomes a contact when you convert it."
            )
        if lead.primary_contact_id is not None:
            raise Validation("This lead is already linked to a contact.")
        if not (lead.contact_first_name and lead.contact_last_name and lead.contact_email):
            raise Validation(
                "Captured contact needs a first name, last name, and email to save."
            )
        from src.services.contact_service import ContactService
        contact = await ContactService(self.session, self.actor).create(
            account_id=lead.account_id,
            first_name=lead.contact_first_name,
            last_name=lead.contact_last_name,
            email=lead.contact_email,
            phone=lead.contact_phone,
            title=lead.contact_title,
        )
        lead.primary_contact_id = contact.id
        await self.write_audit(
            action="lead.captured_contact_saved",
            entity_type="leads",
            entity_id=lead.id,
            context={"contact_id": str(contact.id), "email": lead.contact_email},
        )
        return lead

    async def remove_converted(
        self, lead_id: uuid.UUID, *, scope: str = "lead_and_opportunity"
    ) -> dict[str, Any]:
        self.require_role(*DELETE_ROLES)
        lead = await self.get(
            lead_id, include_terminal=True, include_admin_removed=True
        )
        if lead.admin_removed_at is not None:
            raise Conflict("This lead has already been removed.")

        if lead.status is LeadStatus.DISQUALIFIED:
            lead.is_deleted = True
            lead.admin_removed_at = datetime.now(UTC)
            lead.admin_removed_by = self.actor.user_id
            await self.write_audit(
                action="lead.admin_removed",
                entity_type="leads",
                entity_id=lead.id,
                context={"by_role": self.actor.role, "scope": "lead_only",
                         "status": "disqualified"},
            )
            return {"lead_id": str(lead.id), "opportunity_id": None,
                    "opportunity_name": None, "scope": "lead_only"}

        if lead.status is not LeadStatus.CONVERTED or not lead.converted_opportunity_id:
            raise Validation(
                "This lead was not converted — use the normal delete instead.",
                details={"lead_id": str(lead_id), "status": str(lead.status)},
            )

        if scope not in ("lead_only", "lead_and_opportunity"):
            raise Validation(
                "scope must be 'lead_only' or 'lead_and_opportunity'.",
                details={"got": scope},
            )

        if scope == "lead_only":
            lead.admin_removed_at = datetime.now(UTC)
            lead.admin_removed_by = self.actor.user_id
            await self.write_audit(
                action="lead.admin_removed",
                entity_type="leads",
                entity_id=lead.id,
                context={"by_role": self.actor.role, "scope": "lead_only",
                         "opportunity_kept": str(lead.converted_opportunity_id)},
            )
            return {"lead_id": str(lead.id), "opportunity_id": None,
                    "opportunity_name": None, "scope": "lead_only"}

        from src.services.opportunity_service import OpportunityService

        opp_svc = OpportunityService(self.session, self.actor)
        opp = await opp_svc.get(lead.converted_opportunity_id)

        from src.models.revenue_actual import RevenueActual

        has_actuals = (
            await self.session.execute(
                select(RevenueActual.id)
                .where(RevenueActual.org_id == self.org_id)
                .where(RevenueActual.opportunity_id == opp.id)
                .limit(1)
            )
        ).scalar_one_or_none() is not None
        contract_backed = bool(
            opp.contract_id or opp.contract_number or opp.contract_status == "executed"
        )
        if contract_backed:
            raise Conflict(
                "This lead's opportunity is backed by an executed contract synced "
                "from the CLM — the contract is the authority, so the deal cannot "
                "be removed from the CRM. Handle it in the CLM first.",
                details={"opportunity_id": str(opp.id)},
            )
        if has_actuals:
            raise Conflict(
                "Realized revenue (actuals) is recorded against this lead's "
                "opportunity — removing it would drop booked revenue out of the "
                "book. Resolve the actuals ledger first.",
                details={"opportunity_id": str(opp.id)},
            )

        opp_name = opp.name
        await opp_svc.delete(opp.id)

        lead.admin_removed_at = datetime.now(UTC)
        lead.admin_removed_by = self.actor.user_id
        await self.write_audit(
            action="lead.admin_removed",
            entity_type="leads",
            entity_id=lead.id,
            context={
                "by_role": self.actor.role,
                "scope": "lead_and_opportunity",
                "cascaded_opportunity_id": str(opp.id),
                "cascaded_opportunity_name": opp_name,
                "forecast_and_attainment": "recomputed without this deal",
            },
        )
        return {"lead_id": str(lead.id), "opportunity_id": str(opp.id),
                "opportunity_name": opp_name, "scope": "lead_and_opportunity"}

    async def preview_converted_removal(self, lead_id: uuid.UUID) -> dict[str, Any]:
        self.require_role(*DELETE_ROLES)
        lead = await self.get(lead_id, include_terminal=True)
        out: dict[str, Any] = {
            "lead_id": str(lead.id),
            "lead_subject": lead.subject,
            "opportunity": None,
            "blocked_reason": None,
            "lead_only_available": True,
            "cascade_effects": [
                "The opportunity is removed from the pipeline",
                "Forecast and Revenue Attainment recompute without it",
                "Its materialised forecast row is deleted",
            ],
            "not_removed": ["Account", "Contact", "audit history"],
        }
        if lead.status is not LeadStatus.CONVERTED or not lead.converted_opportunity_id:
            out["blocked_reason"] = "This lead was not converted."
            return out

        from src.models.revenue_actual import RevenueActual
        from src.services.opportunity_service import OpportunityService

        try:
            opp = await OpportunityService(self.session, self.actor).get(
                lead.converted_opportunity_id
            )
        except NotFound:
            out["blocked_reason"] = (
                "The opportunity this lead became is no longer available."
            )
            return out

        out["opportunity"] = {
            "id": str(opp.id),
            "name": opp.name,
            "stage": str(getattr(opp.stage, "value", opp.stage)),
            "close_outcome": (
                str(getattr(opp.close_outcome, "value", opp.close_outcome))
                if opp.close_outcome
                else None
            ),
        }
        if opp.contract_id or opp.contract_number or opp.contract_status == "executed":
            out["blocked_reason"] = (
                "Its opportunity is backed by an executed contract (CLM is the "
                "authority)."
            )
        elif (
            await self.session.execute(
                select(RevenueActual.id)
                .where(RevenueActual.org_id == self.org_id)
                .where(RevenueActual.opportunity_id == opp.id)
                .limit(1)
            )
        ).scalar_one_or_none() is not None:
            out["blocked_reason"] = (
                "Realized revenue (actuals) is recorded against its opportunity."
            )
        return out

    async def delete(self, lead_id: uuid.UUID) -> None:
        self.require_role(*DELETE_ROLES)
        lead = await self.get(lead_id)
        lead.is_deleted = True
        lead.deleted_at = datetime.now(UTC)
        lead.deleted_by = self.actor.user_id
        await self.write_audit(
            action="lead.deleted",
            entity_type="leads",
            entity_id=lead.id,
            context={"by_role": self.actor.role},
        )

    async def list_deleted(
        self, *, limit: int = 50, offset: int = 0
    ) -> tuple[list[Lead], int]:
        from sqlalchemy import func

        removable = or_(
            and_(Lead.is_deleted.is_(True), Lead.status.notin_(TERMINAL_STATUSES)),
            Lead.admin_removed_at.isnot(None),
        )
        items = (
            select(Lead)
            .where(Lead.org_id == self.org_id)
            .where(removable)
        )
        items = self.apply_region_scope(items, Lead.region_id)
        items = self.apply_ownership_scope(items, Lead.owner_user_id)
        items = await self.apply_restricted_partner_scope(items, Lead.id)
        total_stmt = (
            select(func.count(Lead.id))
            .where(Lead.org_id == self.org_id)
            .where(removable)
        )
        total_stmt = self.apply_region_scope(total_stmt, Lead.region_id)
        total_stmt = self.apply_ownership_scope(total_stmt, Lead.owner_user_id)
        total_stmt = await self.apply_restricted_partner_scope(total_stmt, Lead.id)
        total = int((await self.session.execute(total_stmt)).scalar() or 0)
        items = items.order_by(Lead.deleted_at.desc()).limit(limit).offset(offset)
        rows = list((await self.session.execute(items)).scalars().all())
        return rows, total

    async def _scoped_by_ids(
        self, ids: list[uuid.UUID], *, include_deleted: bool
    ) -> list[Lead]:
        stmt = select(Lead).where(Lead.org_id == self.org_id).where(Lead.id.in_(ids))
        if not include_deleted:
            stmt = stmt.where(Lead.is_deleted.is_(False))
        stmt = self.apply_region_scope(stmt, Lead.region_id)
        stmt = self.apply_ownership_scope(stmt, Lead.owner_user_id)
        if self.actor.is_restricted_partner:
            allow = await self.get_allowed_account_ids()
            stmt = stmt.where(Lead.account_id.in_(allow or []))
        return list((await self.session.execute(stmt)).scalars().all())

    async def bulk_soft_delete(self, ids: list[uuid.UUID]) -> int:
        self.require_role(*DELETE_ROLES)
        if not ids:
            return 0
        await self.assert_all_in_org(Lead, ids, label="leads")
        now = datetime.now(UTC)
        n = 0
        for lead in await self._scoped_by_ids(ids, include_deleted=False):
            lead.is_deleted = True
            lead.deleted_at = now
            lead.deleted_by = self.actor.user_id
            n += 1
            await self.write_audit(
                action="lead.deleted", entity_type="leads", entity_id=lead.id,
                context={"by_role": self.actor.role, "bulk": True},
            )
        return n

    async def bulk_restore(self, ids: list[uuid.UUID]) -> int:
        self.require_role(*DELETE_ROLES)
        if not ids:
            return 0
        await self.assert_all_in_org(Lead, ids, label="leads")
        n = 0
        for lead in await self._scoped_by_ids(ids, include_deleted=True):
            if lead.admin_removed_at is not None:
                lead.admin_removed_at = None
                lead.admin_removed_by = None
                if lead.status not in TERMINAL_STATUSES:
                    lead.is_deleted = False
                    lead.deleted_at = None
                    lead.deleted_by = None
                n += 1
                await self.write_audit(
                    action="lead.restored", entity_type="leads", entity_id=lead.id,
                    context={"by_role": self.actor.role, "admin_removal_undone": True},
                )
                continue
            if not lead.is_deleted:
                continue
            lead.is_deleted = False
            lead.deleted_at = None
            lead.deleted_by = None
            n += 1
            await self.write_audit(
                action="lead.restored", entity_type="leads", entity_id=lead.id,
                context={"by_role": self.actor.role, "bulk": True},
            )
        return n

    async def close_without_conversion(
        self, lead_id: uuid.UUID, reason: str
    ) -> Lead:
        lead = await self.get(lead_id)
        if lead.owner_user_id != self.actor.user_id:
            self.require_role("sales_manager", "exec", "org_admin", "super_admin")
        prior_status = lead.status
        lead.is_deleted = True
        lead.deleted_at = datetime.now(UTC)
        lead.deleted_by = self.actor.user_id
        lead.close_without_conversion_reason = reason
        lead.status = LeadStatus.DISQUALIFIED
        await self.write_audit(
            action="lead.closed_without_conversion",
            entity_type="leads",
            entity_id=lead.id,
            context={
                "reason": reason,
                "from": prior_status.value,
                "to": LeadStatus.DISQUALIFIED.value,
                "soft_deleted": True,
            },
        )
        await self._record_gate_activity(
            lead, subject="Lead closed without conversion", reason=reason,
        )
        return lead

    async def create_from_email(
        self,
        *,
        sender_address: str,
        sender_name: str | None,
        subject: str,
        body_text: str,
        region_id: uuid.UUID,
        source_channel: str = "inbound_marketing",
        received_at: datetime | None = None,
        message_id: str | None = None,
        default_owner_user_id: uuid.UUID,
    ) -> Lead:
        from sqlalchemy import func

        from src.models.account import Account
        from src.models.audit_log import AuditLog

        from src.models.lead_source import LeadSource

        known = (
            await self.session.execute(
                select(LeadSource)
                .where(LeadSource.org_id == self.org_id)
                .where(LeadSource.code == source_channel)
            )
        ).scalar_one_or_none()
        if known is None:
            self.session.add(LeadSource(
                org_id=self.org_id,
                code=source_channel,
                label=source_channel.replace("_", " ").title(),
            ))
            await self.session.flush()

        if message_id:
            prior = (await self.session.execute(
                select(AuditLog.entity_id)
                .where(AuditLog.org_id == self.org_id)
                .where(AuditLog.action == "lead.created_from_email")
                .where(AuditLog.context["message_id"].astext == message_id)
                .limit(1)
            )).scalar_one_or_none()
            if prior is not None:
                existing = (await self.session.execute(
                    select(Lead).where(Lead.id == prior)
                )).scalar_one_or_none()
                if existing is not None:
                    return existing

        account_id: uuid.UUID | None = None
        domain = sender_address.split("@", 1)[1].lower() if "@" in sender_address else None
        if domain:
            account_id = (await self.session.execute(
                select(Account.id)
                .where(Account.org_id == self.org_id)
                .where(func.lower(Account.domain) == domain)
                .where(Account.is_deleted.is_(False))
                .limit(1)
            )).scalar_one_or_none()

        full_subject = subject if subject else "(email lead, no subject)"
        snippet = body_text.strip()[:1000] if body_text else ""

        await self.assert_region_in_org(region_id)

        lead = Lead(
            org_id=self.org_id,
            subject=full_subject,
            source_channel=source_channel,
            source_sub_channel=f"email:{sender_address}",
            account_id=account_id,
            owner_user_id=default_owner_user_id,
            region_id=region_id,
        )
        self.session.add(lead)
        await self.session.flush()
        await self.write_audit(
            action="lead.created_from_email",
            entity_type="leads",
            entity_id=lead.id,
            context={
                "sender": sender_address,
                "subject": full_subject[:200],
                "message_id": message_id,
                "snippet_len": len(snippet),
                "matched_account": str(account_id) if account_id else None,
            },
        )
        return lead

    async def create_from_teams(
        self,
        *,
        subject: str,
        teams_user_id: str,
        teams_channel_id: str | None,
        notes: str | None,
        region_id: uuid.UUID,
        default_owner_user_id: uuid.UUID,
        source_channel: str = "salesperson_contacts",
        account_id: uuid.UUID | None = None,
        capture_duration_ms: int | None = None,
    ) -> Lead:
        if not self.region_allows(region_id):
            raise PermissionDenied(
                "Cannot create a Teams-captured lead outside your region.",
                details={"actor_regions": sorted(str(r) for r in self.effective_region_ids),
                         "requested_region": str(region_id)},
            )
        if account_id is not None:
            from src.models.account import Account as _Account

            await self.assert_in_org(_Account, account_id, label="Account")

        await self.assert_region_in_org(region_id)

        lead = Lead(
            org_id=self.org_id,
            subject=subject if subject else f"(teams lead from {teams_user_id})",
            source_channel=source_channel,
            source_sub_channel=f"teams:{teams_user_id}",
            account_id=account_id,
            owner_user_id=default_owner_user_id,
            region_id=region_id,
            capture_duration_ms=capture_duration_ms,
        )
        self.session.add(lead)
        await self.session.flush()
        await self.write_audit(
            action="lead.created_from_teams",
            entity_type="leads",
            entity_id=lead.id,
            context={
                "teams_user_id": teams_user_id,
                "teams_channel_id": teams_channel_id,
                "capture_duration_ms": capture_duration_ms,
                "notes_len": len(notes or ""),
            },
        )
        return lead

    async def reassign(self, lead_id: uuid.UUID, new_owner_user_id: uuid.UUID) -> Lead:
        from src.services.base import LEAD_OWNER_ROLES

        self.require_role("sales_manager", "exec", "org_admin", "super_admin")
        lead = await self.get(lead_id)
        if lead.status in TERMINAL_STATUSES:
            remedy = (
                "Reassign the opportunity it became instead."
                if lead.status is LeadStatus.CONVERTED
                else "Re-open it first if the owner is genuinely wrong."
            )
            raise Conflict(
                f"This lead is {lead.status.value}, so it keeps its owner — it "
                f"is closed history. {remedy}",
                details={"lead_id": str(lead.id), "status": lead.status.value},
            )
        await self.assert_assignable_owner(new_owner_user_id)
        await self.assert_owner_role_allowed(
            new_owner_user_id, LEAD_OWNER_ROLES, label="a lead"
        )
        prior = lead.owner_user_id
        lead.owner_user_id = new_owner_user_id
        await self.write_audit(
            action="lead.owner_changed",
            entity_type="leads",
            entity_id=lead.id,
            context={"prior": str(prior), "new": str(new_owner_user_id)},
        )
        return lead
