"""The research ledger: what research cost, the budget, and who may see money.

One home for cost lines (per run), the month's spend, the org budget and
per-subject cap check, and the leadership-only spend cuts. A person's cost counts
toward their company (`company_subject_id`). Every query filters `org_id` and
aggregates in SQL.

# SCOPE-EXEMPT: research_costs is not region-scoped by design — spend is an
# org-wide, leadership-only (MONEY_ROLES) aggregate so totals stay true; a spend
# row carries a subject's name only when ResearchService says this actor can see
# that subject, otherwise "Not visible to you" with its numbers kept.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import func, or_, select

from src.core.exceptions import NotFound, ResearchCapped, Validation
from src.integrations.research_sources import CostLine
from src.models.research import ResearchCost, ResearchRun, ResearchSubject
from src.services import research_rules
from src.services.base import LEADERSHIP_ROLES, TenantScopedService
from src.services.org_settings_service import OrgSettingsService

#: Money is gated here, in the service.
#: Who sees what research cost: leadership, a Services sales manager, and the
#: Staffing Head (the Staffing division's leadership). Never an account manager
#: or a recruiter.
MONEY_ROLES: frozenset[str] = LEADERSHIP_ROLES | {"sales_manager", "staffing_head"}

CUTS = ("company", "agent", "service")
SPEND_PAGE_MAX = 50


def _month_start(now: datetime) -> datetime:
    now = now.astimezone(timezone.utc)
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def _next_month_start(start: datetime) -> datetime:
    if start.month == 12:
        return start.replace(year=start.year + 1, month=1)
    return start.replace(month=start.month + 1)


def _dec(value: object) -> Decimal:
    return Decimal(value) if value is not None else Decimal("0")


#: Spend rows that may not carry a name keep their numbers under these labels.
REMOVED_LABEL = "Removed subject"
PERSON_LABEL = "Person (followed)"
NOT_VISIBLE_LABEL = "Not visible to you"


def _spend_label(subject: ResearchSubject | None, *, visible: bool) -> str:
    if subject is None:
        return REMOVED_LABEL
    if not visible:
        return NOT_VISIBLE_LABEL
    if subject.kind == "person":  # a followed-only person's own spend row
        return PERSON_LABEL
    return subject.display_name


class ResearchLedgerService(TenantScopedService):
    @property
    def can_see_money(self) -> bool:
        return self.actor.role in MONEY_ROLES

    async def record_costs(self, run: ResearchRun, lines: Sequence[CostLine]) -> list[ResearchCost]:
        now = datetime.now(timezone.utc)
        rows = [
            ResearchCost(
                org_id=self.org_id,
                run_id=run.id,
                subject_id=run.subject_id,
                company_subject_id=run.company_subject_id,
                agent=run.agent,
                service=line.service,
                units=line.units,
                unit_kind=line.unit_kind,
                amount_usd=line.amount_usd,
                occurred_at=now,
            )
            for line in lines
        ]
        self.session.add_all(rows)
        await self.session.flush()
        return rows

    async def month_spend(
        self, *, subject_id: uuid.UUID | None = None, now: datetime | None = None
    ) -> dict[str, Decimal]:
        """Spend by service this calendar month (UTC); org-wide, or one subject's
        own lines plus those of people at that company."""
        start = _month_start(now or datetime.now(timezone.utc))
        stmt = (
            select(ResearchCost.service, func.sum(ResearchCost.amount_usd))
            .where(ResearchCost.org_id == self.org_id)
            .where(ResearchCost.occurred_at >= start)
            .where(ResearchCost.occurred_at < _next_month_start(start))
            .group_by(ResearchCost.service)
        )
        if subject_id is not None:
            stmt = stmt.where(
                or_(
                    ResearchCost.subject_id == subject_id,
                    ResearchCost.company_subject_id == subject_id,
                )
            )
        rows = (await self.session.execute(stmt)).all()
        return {service: _dec(total) for service, total in rows}

    async def assert_can_spend(self, subject_id: uuid.UUID) -> None:
        subject = (
            await self.session.execute(
                select(ResearchSubject)
                .where(ResearchSubject.org_id == self.org_id)
                .where(ResearchSubject.id == subject_id)
            )
        ).scalar_one_or_none()
        if subject is None:
            raise NotFound("Research subject not found.")
        settings = await OrgSettingsService(self.session, self.actor).get_settings()
        # A person's cost counts toward their company, so the cap is the company's.
        counted_for = subject.company_subject_id or subject.id
        state = research_rules.budget_state(
            org_spent=sum((await self.month_spend()).values(), Decimal("0")),
            org_budget=Decimal(str(settings.research_budget_usd_month)),
            subject_spent=sum(
                (await self.month_spend(subject_id=counted_for)).values(), Decimal("0")
            ),
            subject_cap=Decimal(str(settings.research_subject_cap_usd_month)),
        )
        if not state.ok:
            raise ResearchCapped(state.scope, state.message)

    async def spend_line_for(
        self, subject_id: uuid.UUID, *, now: datetime | None = None
    ) -> dict[str, Decimal] | None:
        """The subject's month spend by service, or None when this actor may not see money."""
        if not self.can_see_money:
            return None
        return await self.month_spend(subject_id=subject_id, now=now)

    async def spend(self, *, cut: str, days: int = 30) -> list[dict]:
        self.require_role(*MONEY_ROLES)
        if cut not in CUTS:
            raise Validation(f"Unknown spend cut '{cut}'.", details={"allowed": list(CUTS)})
        since = datetime.now(timezone.utc) - timedelta(days=days)
        total = func.sum(ResearchCost.amount_usd)

        if cut == "agent":
            stmt = (
                select(ResearchCost.agent, total)
                .where(ResearchCost.org_id == self.org_id)
                .where(ResearchCost.occurred_at >= since)
                .group_by(ResearchCost.agent)
                .order_by(total.desc())
            )
            return [
                {"agent": a, "total": _dec(t)} for a, t in (await self.session.execute(stmt)).all()
            ]
        if cut == "service":
            stmt = (
                select(ResearchCost.service, total)
                .where(ResearchCost.org_id == self.org_id)
                .where(ResearchCost.occurred_at >= since)
                .group_by(ResearchCost.service)
                .order_by(total.desc())
            )
            return [
                {"service": s, "total": _dec(t)}
                for s, t in (await self.session.execute(stmt)).all()
            ]

        # company: a person's lines roll up to their company
        owner = func.coalesce(ResearchCost.company_subject_id, ResearchCost.subject_id)
        stmt = (
            select(owner.label("owner"), ResearchCost.service, total)
            .where(ResearchCost.org_id == self.org_id)
            .where(ResearchCost.occurred_at >= since)
            .group_by(owner, ResearchCost.service)
        )
        by_owner: dict[uuid.UUID | None, dict[str, Decimal]] = {}
        for owner_id, service, amount in (await self.session.execute(stmt)).all():
            by_owner.setdefault(owner_id, {})[service] = _dec(amount)
        names: dict[uuid.UUID, ResearchSubject] = {}
        ids = [i for i in by_owner if i is not None]
        if ids:
            subjects = (
                (
                    await self.session.execute(
                        select(ResearchSubject)
                        .where(ResearchSubject.org_id == self.org_id)
                        .where(ResearchSubject.id.in_(ids))
                    )
                )
                .scalars()
                .all()
            )
            names = {s.id: s for s in subjects}
        from src.services.research_service import ResearchService

        store = ResearchService(self.session, self.actor)
        rows = []
        for owner_id, by_service in by_owner.items():
            subj = names.get(owner_id) if owner_id is not None else None
            # The numbers always count (totals stay true); the name only when
            # this actor could open the subject, and never a person's name.
            visible = subj is not None and await store._visible(subj)
            rows.append(
                {
                    "subject_id": owner_id if visible else None,
                    "name": _spend_label(subj, visible=visible),
                    "in_staffmind": bool(subj and (subj.account_id or subj.lead_id)),
                    "by_service": by_service,
                    "total": sum(by_service.values(), Decimal("0")),
                }
            )
        rows.sort(key=lambda r: r["total"], reverse=True)
        return rows

    async def spend_page(
        self, *, cut: str, days: int = 30, page: int = 1, page_size: int = 20
    ) -> dict:
        """One page of a cut, for the Spend tab (`page_size` capped at 50). The
        export takes the whole cut from `spend` instead."""
        rows = await self.spend(cut=cut, days=days)
        page, page_size = max(1, page), min(max(1, page_size), SPEND_PAGE_MAX)
        return {
            "rows": rows[(page - 1) * page_size: page * page_size],
            "total": len(rows), "page": page, "page_size": page_size,
        }
