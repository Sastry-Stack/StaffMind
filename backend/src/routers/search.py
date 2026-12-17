
from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel
from sqlalchemy import func, or_, select
from sqlalchemy.orm import aliased

from src.core.deps import CurrentActor, DbSession
from src.models.account import Account
from src.models.activity_transcript import Activity
from src.models.contact import Contact
from src.models.lead import Lead
from src.models.opportunity import Opportunity
from src.services.base import TenantScopedService
from src.services.name_search import person_name_predicate

router = APIRouter(prefix="/api/v1/search", tags=["search"])

ResultType = Literal["account", "contact", "lead", "opportunity", "activity"]


class SearchHit(BaseModel):
    type: ResultType
    id: str
    title: str
    subtitle: str | None = None
    snippet: str | None = None
    region: str | None = None


class SearchResponse(BaseModel):
    query: str
    hits: list[SearchHit]
    counts_by_type: dict[str, int]
    truncated: bool


class _ScopedSearch(TenantScopedService):
    pass


def _like(q: str) -> str:
    safe = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{safe}%"


@router.get("", response_model=SearchResponse)
async def global_search(
    actor: CurrentActor,
    session: DbSession,
    q: Annotated[str, Query(min_length=2, max_length=200)],
    limit_per_type: Annotated[int, Query(ge=1, le=25)] = 5,
    types: Annotated[
        str | None,
        Query(description="Comma list of: account,contact,lead,opportunity,activity. "
                          "Omit for all."),
    ] = None,
) -> SearchResponse:
    svc = _ScopedSearch(session, actor)
    wanted: set[str] = (
        {t.strip() for t in types.split(",") if t.strip()}
        if types else {"account", "contact", "lead", "opportunity", "activity"}
    )
    pat = _like(q.strip())
    hits: list[SearchHit] = []
    counts: dict[str, int] = {}

    if "account" in wanted:
        stmt = (
            select(Account)
            .where(Account.org_id == svc.org_id)
            .where(Account.is_deleted.is_(False))
            .where(or_(
                Account.name.ilike(pat),
                Account.normalized_name.ilike(pat),
                Account.domain.ilike(pat),
            ))
        )
        if svc.is_region_scoped:
            stmt = stmt.where(svc.region_predicate(Account.region_id))
        stmt = await svc.apply_restricted_partner_scope(stmt, Account.id)
        stmt = svc.apply_ownership_scope(stmt, Account.owner_user_id)
        stmt = stmt.limit(limit_per_type)
        rows = (await session.execute(stmt)).scalars().all()
        counts["account"] = len(rows)
        from src.services.industry_type_resolver import industry_names

        industry_name_map = await industry_names(session, (a.industry_type_id for a in rows))
        for a in rows:
            hits.append(SearchHit(
                type="account", id=str(a.id), title=a.name,
                subtitle=a.domain or industry_name_map.get(a.industry_type_id) or None,
            ))

    if "contact" in wanted:
        acct = aliased(Account)
        stmt = (
            select(Contact, acct.name.label("account_name"))
            .outerjoin(acct, acct.id == Contact.account_id)
            .where(Contact.org_id == svc.org_id)
            .where(Contact.is_deleted.is_(False))
            .where(or_(
                person_name_predicate(Contact.first_name, Contact.last_name, q),
                Contact.email.ilike(pat),
            ))
        )
        if svc.is_region_scoped:
            stmt = stmt.where(svc.region_predicate(acct.region_id))
        stmt = await svc.apply_restricted_partner_scope(stmt, Contact.account_id)
        stmt = svc.apply_ownership_scope(stmt, Contact.owner_user_id)
        stmt = stmt.limit(limit_per_type)
        rows = (await session.execute(stmt)).all()
        counts["contact"] = len(rows)
        for c, account_name in rows:
            hits.append(SearchHit(
                type="contact", id=str(c.id),
                title=f"{c.first_name or ''} {c.last_name or ''}".strip()
                      or c.email,
                subtitle=f"{c.title or 'Contact'} · {account_name or ''}".strip(" ·"),
                snippet=c.email,
            ))

    if "lead" in wanted:
        acct = aliased(Account)
        stmt = (
            select(Lead, acct.name.label("account_name"))
            .outerjoin(acct, acct.id == Lead.account_id)
            .where(Lead.org_id == svc.org_id)
            .where(Lead.is_deleted.is_(False))
            .where(or_(
                Lead.subject.ilike(pat),
                Lead.company_name.ilike(pat),
                Lead.contact_email.ilike(pat),
                person_name_predicate(
                    Lead.contact_first_name, Lead.contact_last_name, q
                ),
                acct.name.ilike(pat),
            ))
        )
        if svc.is_region_scoped:
            stmt = stmt.where(svc.region_predicate(Lead.region_id))
        stmt = await svc.apply_restricted_partner_scope(stmt, Lead.account_id)
        stmt = svc.apply_ownership_scope(stmt, Lead.owner_user_id)
        stmt = stmt.limit(limit_per_type)
        rows = (await session.execute(stmt)).all()
        counts["lead"] = len(rows)
        for ld, account_name in rows:
            hits.append(SearchHit(
                type="lead", id=str(ld.id), title=ld.subject,
                subtitle=f"{account_name or 'No account'} · {ld.status.value}",
            ))

    if "opportunity" in wanted:
        acct = aliased(Account)
        stmt = (
            select(Opportunity, acct.name.label("account_name"))
            .join(acct, acct.id == Opportunity.account_id)
            .where(Opportunity.org_id == svc.org_id)
            .where(Opportunity.is_deleted.is_(False))
            .where(or_(
                Opportunity.name.ilike(pat),
                Opportunity.short_id.ilike(pat),
            ))
        )
        if svc.is_region_scoped:
            stmt = stmt.where(svc.region_predicate(Opportunity.region_id))
        stmt = await svc.apply_restricted_partner_scope(stmt, Opportunity.account_id)
        stmt = svc.apply_ownership_scope(stmt, Opportunity.owner_user_id)
        stmt = stmt.limit(limit_per_type)
        rows = (await session.execute(stmt)).all()
        counts["opportunity"] = len(rows)
        for o, account_name in rows:
            hits.append(SearchHit(
                type="opportunity", id=str(o.id), title=o.name,
                subtitle=f"{account_name} · {o.stage.value}",
                snippet=f"{o.tcv_currency} {o.tcv_amount}" if o.tcv_amount else None,
            ))

    if "activity" in wanted:
        acct = aliased(Account)
        stmt = (
            select(Activity, acct.name.label("account_name"))
            .outerjoin(acct, acct.id == Activity.account_id)
            .where(Activity.org_id == svc.org_id)
            .where(or_(
                Activity.subject.ilike(pat),
                Activity.body.ilike(pat),
            ))
            .order_by(Activity.occurred_at.desc())
        )
        if svc.is_region_scoped:
            stmt = stmt.where(or_(
                Activity.account_id.is_(None),
                svc.region_predicate(acct.region_id),
            ))
        stmt = await svc.apply_restricted_partner_scope(stmt, Activity.account_id)
        stmt = stmt.limit(limit_per_type)
        rows = (await session.execute(stmt)).all()
        counts["activity"] = len(rows)
        for act, account_name in rows:
            hits.append(SearchHit(
                type="activity", id=str(act.id),
                title=act.subject or act.activity_type.value.title(),
                subtitle=f"{act.activity_type.value} · {account_name or '—'}",
                snippet=(act.body or "")[:160] if act.body else None,
            ))

    truncated = any(c >= limit_per_type for c in counts.values())
    return SearchResponse(
        query=q.strip(),
        hits=hits,
        counts_by_type=counts,
        truncated=truncated,
    )
