
from __future__ import annotations

import uuid
from collections.abc import MutableMapping, Sequence
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import exists, func, or_, select
from sqlalchemy.exc import SQLAlchemyError

from src.agents import skill_research
from src.core import division as division_rules
from src.core.exceptions import ResearchCapped, Validation
from src.db.division_scope import adopt_division
from src.integrations.llm.base import LLMClient, LLMResponse
from src.integrations.research_sources import CompanyHit, ResearchSources, SourcePage
from src.models.account import Account
from src.models.agent_decision import AgentDecision, HitlStatus
from src.models.lead import Lead
from src.models.opportunity import Opportunity
from src.models.requirement import Requirement
from src.models.research import (
    ResearchCompetitor,
    ResearchCost,
    ResearchItem,
    ResearchRun,
    ResearchSubject,
)
from src.models.user import User
from src.services import research_rules
from src.services.base import TenantScopedService
from src.services.lead_service import TERMINAL_STATUSES
from src.services.research_ledger_service import ResearchLedgerService
from src.services.research_rules import ItemCandidate
from src.services.research_runner import (
    UnreadableReplyError,
    _claude_lines,
    _unquoted,
    input_hash,
)
from src.services.research_service import (
    ITEMS_PAGE_MAX,
    ResearchService,
    _as_candidate,
    _record_of,
    item_dict,
    item_view,
)

FEED_FILTERS = ("all", "companies", "people", "competitors", "watch", "mine")
RECENT_DAYS = 30
ACCOUNT_STATUS_MAX = 200
PEOPLE_NEVER_SWEPT = "People are never swept."
_AGENT_ID = "researcher.items"


class ResearchWatchService(TenantScopedService):
    async def watchlist(self) -> list[ResearchSubject]:
        from src.services.org_settings_service import OrgSettingsService

        if not (await OrgSettingsService(self.session, self.actor).get_settings()).research_enabled:
            return []
        companies = (
            select(ResearchSubject)
            .where(ResearchSubject.org_id == self.org_id)
            .where(ResearchSubject.kind == "company")
            .where(ResearchSubject.division.in_(division_rules.RESEARCH_DIVISIONS))
            .order_by(ResearchSubject.created_at, ResearchSubject.id)
        )
        open_opportunity = exists().where(
            Opportunity.org_id == self.org_id,
            Opportunity.account_id == ResearchSubject.account_id,
            Opportunity.is_deleted.is_(False),
            Opportunity.close_outcome.is_(None),
        )
        open_requirement = exists().where(
            Requirement.org_id == self.org_id,
            Requirement.account_id == ResearchSubject.account_id,
            Requirement.is_deleted.is_(False),
            Requirement.status == "open",
        )
        open_lead_on_account = exists().where(
            Lead.org_id == self.org_id,
            Lead.account_id == ResearchSubject.account_id,
            Lead.is_deleted.is_(False),
            Lead.status.notin_(TERMINAL_STATUSES),
        )
        live_account = exists().where(
            Account.org_id == self.org_id,
            Account.id == ResearchSubject.account_id,
            Account.is_deleted.is_(False),
        )
        live_lead = exists().where(
            Lead.org_id == self.org_id,
            Lead.id == ResearchSubject.lead_id,
            Lead.is_deleted.is_(False),
        )
        open_lead_keyed = exists().where(
            Lead.org_id == self.org_id,
            Lead.id == ResearchSubject.lead_id,
            Lead.is_deleted.is_(False),
            Lead.status.notin_(TERMINAL_STATUSES),
        )
        clauses = [
            companies.where(ResearchSubject.account_id.is_not(None))
            .where(live_account)
            .where(open_opportunity | open_requirement | open_lead_on_account),
            companies.where(ResearchSubject.account_id.is_(None)).where(open_lead_keyed),
            companies.where(ResearchSubject.watch.is_(True))
            .where(ResearchSubject.account_id.is_(None) | live_account)
            .where(ResearchSubject.lead_id.is_(None) | live_lead),
        ]
        out: dict[uuid.UUID, ResearchSubject] = {}
        for stmt in clauses:
            for subject in (await self.session.execute(stmt)).scalars():
                out.setdefault(subject.id, subject)
        parents = [s.id for s in out.values() if s.follow_competitors]
        if parents:
            rivals = companies.join(
                ResearchCompetitor,
                ResearchCompetitor.competitor_subject_id == ResearchSubject.id,
            ).where(
                ResearchCompetitor.org_id == self.org_id,
                ResearchCompetitor.subject_id.in_(parents),
                ResearchCompetitor.removed_by_user.is_(False),
            )
            for subject in (await self.session.execute(rivals)).scalars().unique():
                out.setdefault(subject.id, subject)
        return list(out.values())


    def _paging(self, page: int, page_size: int) -> tuple[int, int]:
        return max(1, page), min(max(1, page_size), ITEMS_PAGE_MAX)

    async def _visible_subjects(self, *where: Any) -> list[ResearchSubject]:
        store = ResearchService(self.session, self.actor)
        await store._require_enabled()
        rows = (await self.session.execute(
            select(ResearchSubject)
            .where(ResearchSubject.org_id == self.org_id, *where)
            .order_by(ResearchSubject.created_at, ResearchSubject.id)
        )).scalars().all()
        return [s for s in rows if await store._visible(s)]

    async def _parents(self, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, str]:
        if not ids:
            return {}
        rows = (await self.session.execute(
            select(ResearchCompetitor.competitor_subject_id, ResearchSubject.display_name)
            .join(ResearchSubject, ResearchSubject.id == ResearchCompetitor.subject_id)
            .where(ResearchCompetitor.org_id == self.org_id)
            .where(ResearchCompetitor.competitor_subject_id.in_(ids))
            .where(ResearchCompetitor.removed_by_user.is_(False))
            .order_by(ResearchCompetitor.created_at)
        )).all()
        out: dict[uuid.UUID, str] = {}
        for rid, name in rows:
            out.setdefault(rid, name)
        return out

    @staticmethod
    def _where_in(subject: ResearchSubject) -> str:
        if subject.account_id is not None:
            return "accounts"
        if subject.lead_id is not None:
            return "leads"
        if subject.contact_id is not None:
            return "contacts"
        return "competitor" if subject.origin == "competitor" else "followed_only"

    def _subject_card(self, subject: ResearchSubject, parents: dict[uuid.UUID, str]) -> dict:
        record = _record_of(subject)
        return {
            "id": subject.id, "name": subject.display_name, "kind": subject.kind,
            "in_staffmind": self._where_in(subject),
            "competitor_of": parents.get(subject.id),
            "record_id": record,
        }

    async def feed(self, *, filter: str = "all", page: int = 1, page_size: int = 20) -> dict:
        if filter not in FEED_FILTERS:
            raise Validation(f"Unknown filter '{filter}'.", details={"allowed": list(FEED_FILTERS)})
        page, page_size = self._paging(page, page_size)
        has_items = exists().where(
            ResearchItem.org_id == self.org_id, ResearchItem.subject_id == ResearchSubject.id
        )
        where: list[Any] = [has_items]
        if filter == "companies":
            where += [ResearchSubject.kind == "company", ResearchSubject.origin != "competitor"]
        elif filter == "people":
            where.append(ResearchSubject.kind == "person")
        elif filter == "competitors":
            where.append(ResearchSubject.origin == "competitor")
        elif filter == "watch":
            where.append(ResearchSubject.watch.is_(True))
        elif filter == "mine":
            where += [
                ResearchSubject.kind == "company",
                ResearchSubject.account_id.in_(self._my_account_ids()),
            ]
        subjects = {s.id: s for s in await self._visible_subjects(*where)}
        parents = await self._parents(
            [i for i, s in subjects.items() if s.origin == "competitor"]
        )
        rows: list[ResearchItem] = []
        total = 0
        if subjects:
            base = select(ResearchItem).where(
                ResearchItem.org_id == self.org_id, ResearchItem.subject_id.in_(list(subjects))
            )
            if filter == "mine":
                base = base.where(ResearchItem.material.is_(True))
            total = int((await self.session.execute(
                select(func.count()).select_from(base.subquery())
            )).scalar_one())
            rows = list((await self.session.execute(
                base.order_by(
                    ResearchItem.published_at.desc(), ResearchItem.created_at.desc(),
                    ResearchItem.id,
                ).offset((page - 1) * page_size).limit(page_size)
            )).scalars().all())
        items = []
        for row in rows:
            subject = subjects[row.subject_id]
            items.append({
                **item_dict(item_view(row, subject.display_name)),
                "service": row.service,
                "subject": self._subject_card(subject, parents),
            })
        return {"items": items, "total": total, "page": page, "page_size": page_size}

    def _my_account_ids(self):
        me = self.actor.user_id
        owned = select(Account.id).where(
            Account.org_id == self.org_id, Account.owner_user_id == me,
            Account.is_deleted.is_(False),
        )
        on_lead = select(Lead.account_id).where(
            Lead.org_id == self.org_id, Lead.owner_user_id == me,
            Lead.is_deleted.is_(False), Lead.status.notin_(TERMINAL_STATUSES),
            Lead.account_id.is_not(None),
        )
        on_requirement = select(Requirement.account_id).where(
            Requirement.org_id == self.org_id, Requirement.owner_user_id == me,
            Requirement.is_deleted.is_(False), Requirement.status == "open",
        )
        return owned.union(on_lead, on_requirement)

    async def account_status(self, account_ids: Sequence[uuid.UUID]) -> dict[str, dict]:
        store = ResearchService(self.session, self.actor)
        await store._require_enabled()
        ids = list(dict.fromkeys(account_ids))[:ACCOUNT_STATUS_MAX]
        if not ids:
            return {}
        subjects = (await self.session.execute(
            select(ResearchSubject)
            .where(ResearchSubject.org_id == self.org_id)
            .where(ResearchSubject.kind == "company")
            .where(ResearchSubject.account_id.in_(ids))
            .where(ResearchSubject.division.in_(division_rules.RESEARCH_DIVISIONS))
        )).scalars().all()
        if not subjects:
            return {}

        async def open_on(query) -> set[uuid.UUID]:
            return set((await self.session.execute(query)).scalars())

        with_req = await open_on(select(Requirement.account_id).where(
            Requirement.org_id == self.org_id, Requirement.account_id.in_(ids),
            Requirement.is_deleted.is_(False), Requirement.status == "open",
        ))
        with_lead = await open_on(select(Lead.account_id).where(
            Lead.org_id == self.org_id, Lead.account_id.in_(ids),
            Lead.is_deleted.is_(False), Lead.status.notin_(TERMINAL_STATUSES),
        ))
        with_opp = await open_on(select(Opportunity.account_id).where(
            Opportunity.org_id == self.org_id, Opportunity.account_id.in_(ids),
            Opportunity.is_deleted.is_(False), Opportunity.close_outcome.is_(None),
        ))
        followers = {
            u.id: " ".join(x for x in (u.first_name, u.last_name) if x and x.strip() not in ("", "—"))
            for u in (await self.session.execute(
                select(User).where(User.org_id == self.org_id).where(User.id.in_(
                    {s.followed_by_user_id for s in subjects if s.followed_by_user_id}
                ))
            )).scalars()
        }
        out: dict[str, dict] = {}
        for s in subjects:
            if not await store._opens(s):
                continue
            acct = s.account_id
            if s.watch:
                out[str(acct)] = {
                    "state": "followed", "reason": "followed",
                    "followed_by": followers.get(s.followed_by_user_id),
                    "followed_at": s.followed_at,
                }
                continue
            reason = (
                "open_requirement" if acct in with_req
                else "open_lead" if acct in with_lead
                else "open_opportunity" if acct in with_opp
                else None
            )
            if reason:
                out[str(acct)] = {"state": "watched", "reason": reason,
                                  "followed_by": None, "followed_at": None}
        return out

    async def companies(self, *, page: int = 1, page_size: int = 20) -> dict:
        return await self._table("company", page, page_size)

    async def people(self, *, page: int = 1, page_size: int = 20) -> dict:
        return await self._table("person", page, page_size)

    async def _table(self, kind: str, page: int, page_size: int) -> dict:
        page, page_size = self._paging(page, page_size)
        subjects = await self._visible_subjects(ResearchSubject.kind == kind)
        total = len(subjects)
        shown = subjects[(page - 1) * page_size: page * page_size]
        ids = [s.id for s in shown]
        since = datetime.now(UTC) - timedelta(days=RECENT_DAYS)
        stats: dict[uuid.UUID, dict[str, Any]] = {
            i: {"last": None, "new": 0, "via": []} for i in ids
        }
        if ids:
            for sid, last, new in (await self.session.execute(
                select(
                    ResearchItem.subject_id, func.max(ResearchItem.published_at),
                    func.count().filter(ResearchItem.created_at >= since),
                )
                .where(ResearchItem.org_id == self.org_id, ResearchItem.subject_id.in_(ids))
                .group_by(ResearchItem.subject_id)
            )).all():
                stats[sid].update(last=last, new=int(new))
            for sid, service in (await self.session.execute(
                select(ResearchItem.subject_id, ResearchItem.service).distinct()
                .where(ResearchItem.org_id == self.org_id, ResearchItem.subject_id.in_(ids))
                .where(ResearchItem.created_at >= since)
            )).all():
                label = research_rules.SERVICE_LABELS.get(service, service)
                if label not in stats[sid]["via"]:
                    stats[sid]["via"].append(label)
        ledger = ResearchLedgerService(self.session, self.actor)
        spent: dict[uuid.UUID, Decimal] = {}
        if ids and ledger.can_see_money:
            owner = (
                ResearchCost.subject_id if kind == "person"
                else func.coalesce(ResearchCost.company_subject_id, ResearchCost.subject_id)
            )
            match = (
                ResearchCost.subject_id.in_(ids) if kind == "person"
                else or_(
                    ResearchCost.subject_id.in_(ids), ResearchCost.company_subject_id.in_(ids)
                )
            )
            for sid, amount in (await self.session.execute(
                select(owner, func.sum(ResearchCost.amount_usd))
                .where(ResearchCost.org_id == self.org_id)
                .where(ResearchCost.occurred_at >= since)
                .where(match)
                .group_by(owner)
            )).all():
                spent[sid] = Decimal(amount or 0)
        adders = {}
        by_ids = {s.followed_by_user_id for s in shown if s.followed_by_user_id}
        if by_ids:
            adders = {
                u.id: f"{u.first_name} {u.last_name}".strip()
                for u in (await self.session.execute(
                    select(User).where(User.org_id == self.org_id, User.id.in_(by_ids))
                )).scalars()
            }
        rows = []
        for s in shown:
            row: dict[str, Any] = {
                "subject_id": s.id, "name": s.display_name,
                "in_staffmind": self._where_in(s), "record_id": _record_of(s),
                "followed_through": stats[s.id]["via"],
                "last_item_at": stats[s.id]["last"], "new_30d": stats[s.id]["new"],
                "added_by": adders.get(s.followed_by_user_id),
                "followed_at": s.followed_at,
            }
            if kind == "company":
                row["follow_competitors"] = s.follow_competitors
            if ledger.can_see_money:
                row["spent_30d"] = spent.get(s.id, Decimal("0"))
            rows.append(row)
        return {"rows": rows, "total": total, "page": page, "page_size": page_size}


    async def sweep_subject(
        self,
        subject: ResearchSubject,
        *,
        sources: ResearchSources,
        llm: LLMClient,
        since: datetime,
        feed_cache: MutableMapping[str, list[SourcePage]] | None = None,
    ) -> int:
        if subject.kind != "company":
            raise Validation(PEOPLE_NEVER_SWEPT)
        adopt_division(self.session, subject.division)
        ledger = ResearchLedgerService(self.session, self.actor)
        store = ResearchService(self.session, self.actor)
        run = ResearchRun(
            org_id=self.org_id, subject_id=subject.id,
            company_subject_id=subject.company_subject_id, subject_kind=subject.kind,
            subject_label=subject.display_name, trigger="watch", status="running",
            started_at=datetime.now(UTC),
            prompt_version=skill_research.PROMPT_VERSION_ITEMS,
            model_name=getattr(llm, "model", None) or llm.provider_name,
        )
        self.session.add(run)
        await self.session.flush()
        day = since.date()
        reads: list[LLMResponse] = []
        filings: list[ItemCandidate] = []

        async def record() -> None:
            lines = list(sources.drain_costs())
            for resp in reads:
                lines.extend(_claude_lines(resp))
            reads.clear()
            if lines:
                await ledger.record_costs(run, lines)

        try:
            if subject.company_number and subject.registry:
                hit = CompanyHit(
                    name=subject.display_name, number=subject.company_number,
                    registry=subject.registry, status=None, address=None, url="",
                )
                for page in await sources.filings_since(hit, day):
                    item = research_rules.filing_item(subject.registry, page)
                    if item is not None:
                        filings.append(item)
            pages: list[SourcePage] = []
            if subject.newsroom_feed_url:
                pages.extend(await sources.feed(subject.newsroom_feed_url))
            pages.extend(await self._regulator_entries(subject, sources, feed_cache))
            await ledger.assert_can_spend(subject.id)
            pages.extend(await sources.search(
                f'"{_unquoted(subject.display_name)}"', start_published=day, category="news",
            ))
            await record()
            pages = [p for p in pages if p.published_at is None or p.published_at >= day]
            kept, known, fresh, also = await self._sort_pages(subject.id, pages, filings)
            classified: list[ItemCandidate] = []
            resp: LLMResponse | None = None
            if fresh:
                await ledger.assert_can_spend(subject.id)
                stories = await store.known_stories(subject.id)
                payload, resp = await skill_research.classify_items(
                    llm, subject_name=subject.display_name, candidates=list(fresh.values()),
                    known_stories=stories,
                )
                held = {fp for fp, _ in stories}
                reads.append(resp)
                if resp.truncated:
                    raise UnreadableReplyError("The model's reply was cut off before it finished.")
                if not payload:
                    raise UnreadableReplyError("The model's reply could not be read as JSON.")
                admitted: list[ItemCandidate] = []
                for raw in payload.get("items") or ():
                    if not isinstance(raw, dict):
                        continue
                    item = research_rules.admit_item(
                        raw, fresh, subject_domain=subject.website_domain,
                        kinds=research_rules.COMPANY_KINDS,
                    )
                    if item is not None:
                        admitted.append(research_rules.route_same_as(item, raw, held))
                for item in research_rules.one_item_per_page(admitted):
                    classified.append(item)
                    classified.extend(
                        replace(item, service=service)
                        for service in also.get(research_rules.canonical_url(item.source_url), ())
                    )
                run.model_name = resp.model
            written = [*kept, *known, *classified]
            async with self.session.begin_nested():
                new = await self._write(store, subject.id, run, written)
                run.sources_count = len({i.source_url for i in written})
                run.input_hash = input_hash(subject.id, [p.url for p in pages])
                if resp is not None:
                    await self._decide(subject, run, resp, new=new, filings=len(filings))
            await record()
            subject.last_sweep_at = datetime.now(UTC)
            await self._finish(run, "done", None)
            return new
        except ResearchCapped as exc:
            kept, known, _, _ = await self._sort_pages(subject.id, (), filings)
            async with self.session.begin_nested():
                new = await self._write(store, subject.id, run, [*kept, *known])
            await record()
            await self._finish(run, "capped", exc.message)
            return new
        except SQLAlchemyError:
            raise
        except Exception as exc:
            await self.session.refresh(run)
            await record()
            await self._finish(run, "failed", f"{type(exc).__name__}: {exc}")
            return 0

    async def _regulator_entries(
        self,
        subject: ResearchSubject,
        sources: ResearchSources,
        cache: MutableMapping[str, list[SourcePage]] | None,
    ) -> list[SourcePage]:
        regulator = research_rules.REGULATOR_FEEDS.get(
            research_rules.country_code(await self._country(subject)) or ""
        )
        if regulator is None:
            return []
        service, url = regulator
        cache = {} if cache is None else cache
        if url not in cache:
            cache[url] = await sources.feed(url)
        return [
            replace(p, service=service)
            for p in cache[url]
            if research_rules.names_company(f"{p.title} {p.text}", subject.display_name)
        ]

    async def _country(self, subject: ResearchSubject) -> str | None:
        if subject.account_id is not None:
            return (await self.session.execute(
                select(Account.country)
                .where(Account.org_id == self.org_id)
                .where(Account.id == subject.account_id)
            )).scalar_one_or_none()
        if subject.lead_id is not None:
            return (await self.session.execute(
                select(Lead.company_country)
                .where(Lead.org_id == self.org_id)
                .where(Lead.id == subject.lead_id)
            )).scalar_one_or_none()
        return None

    async def _sort_pages(
        self,
        subject_id: uuid.UUID,
        pages: Sequence[SourcePage],
        filings: Sequence[ItemCandidate] = (),
    ) -> tuple[
        list[ItemCandidate], list[ItemCandidate], dict[str, SourcePage], dict[str, list[str]]
    ]:
        canon = research_rules.canonical_url
        rows = (await self.session.execute(
            select(ResearchItem)
            .where(ResearchItem.org_id == self.org_id)
            .where(ResearchItem.subject_id == subject_id)
        )).scalars().all()
        held: dict[str, tuple[ItemCandidate, str]] = {}
        seen: set[tuple[str, str]] = set()
        for row in rows:
            candidate = _as_candidate(row)
            held.setdefault(canon(row.source_url), (candidate, row.quote))
            seen.add((row.service, canon(row.source_url)))
            for extra in row.extra_sources or ():
                url = canon(str(extra.get("url")))
                held.setdefault(url, (candidate, str(extra.get("quote") or "")))
                seen.add((str(extra.get("service")), url))

        def as_source(held_item: ItemCandidate, quote: str, *, service: str, url: str,
                      title: str, retrieved_at: datetime, published: date | None,
                      ) -> ItemCandidate:
            return replace(
                held_item, service=service, source_url=url, source_title=title, quote=quote,
                retrieved_at=retrieved_at, published_at=published or held_item.published_at,
                source_count=1, extra_sources=(),
            )

        kept: list[ItemCandidate] = []
        known: list[ItemCandidate] = []
        for filing in filings:
            key = canon(filing.source_url)
            if (filing.service, key) in seen:
                continue
            seen.add((filing.service, key))
            if key in held:
                item, quote = held[key]
                known.append(as_source(
                    item, quote, service=filing.service, url=filing.source_url,
                    title=filing.source_title, retrieved_at=filing.retrieved_at,
                    published=filing.published_at,
                ))
            else:
                kept.append(filing)
                held[key] = (filing, filing.quote)

        fresh: dict[str, SourcePage] = {}
        also: dict[str, list[str]] = {}
        for page in pages:
            key = canon(page.url)
            if (page.service, key) in seen:
                continue
            seen.add((page.service, key))
            if key in held:
                item, quote = held[key]
                known.append(as_source(
                    item, quote, service=page.service, url=page.url, title=page.title,
                    retrieved_at=page.retrieved_at, published=page.published_at,
                ))
            elif key in fresh:
                also.setdefault(key, []).append(page.service)
            else:
                fresh[key] = page
        return kept, known, fresh, also

    async def _write(
        self,
        store: ResearchService,
        subject_id: uuid.UUID,
        run: ResearchRun,
        items: Sequence[ItemCandidate],
    ) -> int:
        if not items:
            return 0
        prints = {i.fingerprint for i in items}
        held = set((await self.session.execute(
            select(ResearchItem.fingerprint)
            .where(ResearchItem.org_id == self.org_id)
            .where(ResearchItem.subject_id == subject_id)
            .where(ResearchItem.fingerprint.in_(prints))
        )).scalars())
        await store.write_items(subject_id, run.id, items)
        return len(prints - held)

    async def _decide(
        self,
        subject: ResearchSubject,
        run: ResearchRun,
        resp: LLMResponse,
        *,
        new: int,
        filings: int,
    ) -> None:
        decision = AgentDecision(
            org_id=self.org_id,
            agent_id=_AGENT_ID,
            agent_version="1",
            triggered_by=run.trigger,
            input_summary=(
                f"news watch of person {subject.id}"
                if subject.kind == "person"
                else f"news watch of {subject.display_name}"
            ),
            output={"new_items": new, "filings": filings},
            confidence=resp.confidence,
            rationale=resp.rationale,
            latency_ms=resp.latency_ms,
            llm_provider=resp.provider,
            llm_cost_usd=None,
            hitl_status=HitlStatus.NOT_REQUIRED,
            linked_entity_type="research_subjects",
            linked_entity_id=subject.id,
            prompt_version=skill_research.PROMPT_VERSION_ITEMS,
            model_name=run.model_name,
            input_hash=run.input_hash,
        )
        self.session.add(decision)
        await self.session.flush()
        run.agent_decision_id = decision.id

    async def _finish(self, run: ResearchRun, status: str, note: str | None) -> None:
        run.status = status
        run.note = note
        run.finished_at = datetime.now(UTC)
        await self.session.flush()

