
from __future__ import annotations

import hashlib
import json
import string
import uuid
from collections.abc import Collection, Mapping, Sequence
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from src.agents import skill_research
from src.core.exceptions import NotFound, ResearchCapped, Validation
from src.db.division_scope import adopt_division
from src.integrations.llm.base import LLMClient, LLMResponse
from src.integrations.research_sources import CompanyHit, CostLine, ResearchSources, SourcePage
from src.models.agent_decision import AgentDecision, HitlStatus
from src.models.research import ResearchCompetitor, ResearchRun, ResearchSubject
from src.services import research_rules
from src.services.base import ActorContext, TenantScopedService
from src.services.research_ledger_service import ResearchLedgerService
from src.services.research_rules import FactCandidate, ItemCandidate
from src.services.research_service import CompetitorCandidate, ResearchService

COMPANY_QUERIES = (
    "{name} what the company does",
    "{name} annual report revenue employees",
    "{name} news",
    "{name} competitors",
)
_NEWS_QUERY = 2
CONTACT_QUERY = "{name} contact us phone number headquarters address"
REGISTRIES = frozenset({"sec"})
PERSON_QUERIES = (
    '"{name}" "{company}"',
    '"{name}" {company} interview OR speaker OR keynote OR podcast',
    'site:{domain} "{name}"',
)
PERSON_EXCLUDED_DOMAINS = ("linkedin.com",)
PERSON_RESEARCH_OFF = "person research is off"
PERSON_NOT_LOOKED_FOR = "Not looked for: no company is known for this person."
_POST_KIND = "post"
NEWS_MONTHS = 20
COMPETITORS_WITH_NEWS = 3
_COMPETITOR_FIELD = "competitor"


def months_before(day: date, months: int) -> date:
    total = day.year * 12 + (day.month - 1) - months
    year, month = divmod(total, 12)
    month += 1
    for d in (day.day, 30, 29, 28):
        try:
            return date(year, month, d)
        except ValueError:
            continue
    raise AssertionError("unreachable")


def input_hash(subject_id: uuid.UUID, urls: Sequence[str]) -> str:
    return hashlib.sha256(
        json.dumps({"subject_id": str(subject_id), "pages": sorted(set(urls))}).encode()
    ).hexdigest()


def _prompt_version(subject: ResearchSubject) -> str:
    if subject.kind == "person":
        return skill_research.PROMPT_VERSION_PERSON
    return skill_research.PROMPT_VERSION_COMPANY


def _unquoted(name: str) -> str:
    return " ".join(name.replace('"', " ").split())


def _clean_name(value: Any) -> str:
    return " ".join(value.split())[:120] if isinstance(value, str) else ""


def _claude_lines(resp: LLMResponse) -> list[CostLine]:
    return [
        CostLine("claude", resp.input_tokens, "tokens_in", resp.cost_usd),
        CostLine("claude", resp.output_tokens, "tokens_out", Decimal("0")),
    ]


class UnreadableReplyError(Exception):
    pass


class _EndedEarlyError(Exception):

    def __init__(self, status: str, note: str) -> None:
        super().__init__(note)
        self.status = status
        self.note = note


class ResearchRunner(TenantScopedService):
    def __init__(
        self,
        session,
        actor: ActorContext,
        *,
        sources: ResearchSources,
        llm: LLMClient,
    ) -> None:
        super().__init__(session, actor)
        self.sources = sources
        self.llm = llm
        self.ledger = ResearchLedgerService(session, actor)
        self.store = ResearchService(session, actor)
        self._reads: list[LLMResponse] = []
        self._latency_ms = 0


    async def run(
        self, subject_id: uuid.UUID, *, trigger: str, run_id: uuid.UUID | None = None
    ) -> ResearchRun:
        subject = await self._subject(subject_id)
        adopt_division(self.session, subject.division)
        if subject.kind not in ("company", "person"):
            raise Validation("Only company and person research are available.")
        person = subject.kind == "person"
        run = await self._start(subject, trigger, run_id)
        if person and not await self._person_research_on():
            return await self._finish(run, "skipped", PERSON_RESEARCH_OFF)
        try:
            await self.ledger.assert_can_spend(subject.id)
            wanted = ("exa",)
            missing = [s for s in wanted if s not in self.sources.services_available()]
            run.missing_services = missing
            company: ResearchSubject | None = None
            if person:
                company = await self._company_of(subject)
                pages = await self._gather_person(subject, company, missing)
            else:
                hit = await self._identify(subject, missing)
                pages = await self._gather(subject, hit, missing)
            await self._record(run)
            await self.ledger.assert_can_spend(subject.id)
            note = (
                "Not connected, so not looked at: "
                + ", ".join(research_rules.SERVICE_LABELS[s] for s in missing)
                + "."
                if missing
                else None
            )
            if not pages:
                return await self._finish(run, "done", note or "No pages were found.")
            if person:
                await self._research_person(subject, company, run, pages)
            else:
                await self._research(subject, run, pages)
            await self._record(run)
            subject.last_run_id = run.id
            return await self._finish(run, "done", note)
        except ResearchCapped as exc:
            await self._record(run)
            return await self._finish(run, "capped", exc.message)
        except _EndedEarlyError as exc:
            await self._record(run)
            return await self._finish(run, exc.status, exc.note)
        except SQLAlchemyError:
            raise
        except Exception as exc:
            await self._record(run)
            return await self._finish(run, "failed", f"{type(exc).__name__}: {exc}")


    async def _subject(self, subject_id: uuid.UUID) -> ResearchSubject:
        subject = (
            await self.session.execute(
                select(ResearchSubject)
                .where(ResearchSubject.org_id == self.org_id)
                .where(ResearchSubject.id == subject_id)
            )
        ).scalar_one_or_none()
        if subject is None:
            raise NotFound("Research subject not found.")
        return subject

    async def _start(
        self, subject: ResearchSubject, trigger: str, run_id: uuid.UUID | None
    ) -> ResearchRun:
        if run_id is not None:
            run = (
                await self.session.execute(
                    select(ResearchRun)
                    .where(ResearchRun.org_id == self.org_id)
                    .where(ResearchRun.id == run_id)
                )
            ).scalar_one_or_none()
            if run is None:
                raise NotFound("Research run not found.")
        else:
            run = ResearchRun(
                org_id=self.org_id, subject_id=subject.id,
                company_subject_id=subject.company_subject_id,
                subject_kind=subject.kind,
                subject_label=subject.display_name if subject.kind == "company" else None,
                trigger=trigger,
            )
            self.session.add(run)
        run.status = "running"
        run.started_at = datetime.now(UTC)
        run.prompt_version = _prompt_version(subject)
        run.model_name = getattr(self.llm, "model", None) or self.llm.provider_name
        await self.session.flush()
        return run

    async def _identify(self, subject: ResearchSubject, missing: list[str]) -> CompanyHit | None:
        if subject.company_number and subject.registry:
            return CompanyHit(
                name=subject.display_name, number=subject.company_number,
                registry=subject.registry, status=None, address=None, url="",
            )
        if not REGISTRIES & set(self.sources.services_available()):
            return None
        hits = await self.sources.company_lookup(
            subject.display_name, website_domain=subject.website_domain
        )
        if len(hits) == 1:
            subject.company_number = hits[0].number
            subject.registry = hits[0].registry
            return hits[0]
        if len(hits) > 1 and not subject.website_domain:
            candidates = "; ".join(
                ", ".join(p for p in (h.name, h.number, h.address) if p) for h in hits
            )
            raise _EndedEarlyError(
                "ambiguous",
                f"Several registered companies are called {subject.display_name}: "
                f"{candidates}. Add the company's website to tell them apart.",
            )
        return None

    async def _gather(
        self, subject: ResearchSubject, hit: CompanyHit | None, missing: list[str]
    ) -> dict[str, SourcePage]:
        pages: dict[str, SourcePage] = {}

        def keep(found: Sequence[SourcePage]) -> None:
            for p in found:
                pages.setdefault(p.url, p)

        if "exa" not in missing:
            for i, template in enumerate(COMPANY_QUERIES):
                query = template.format(name=subject.display_name)
                if i == 0 and subject.website_domain:
                    query = f"site:{subject.website_domain} {query}"
                if i == _NEWS_QUERY:
                    keep(await self.sources.search(
                        query, category="news",
                        start_published=months_before(date.today(), NEWS_MONTHS),
                    ))
                else:
                    keep(await self.sources.search(query))
            if subject.division == "staffing":
                query = CONTACT_QUERY.format(name=subject.display_name)
                if subject.website_domain:
                    query = f"site:{subject.website_domain} {query}"
                keep(await self.sources.search(query))
        if hit is not None:
            keep(await self.sources.company_pages(hit))
        return pages

    async def _person_research_on(self) -> bool:
        from src.services.org_settings_service import OrgSettingsService

        return (
            await OrgSettingsService(self.session, self.actor).get_settings()
        ).person_research_enabled

    async def _company_of(self, subject: ResearchSubject) -> ResearchSubject | None:
        if subject.company_subject_id is None:
            return None
        return (
            await self.session.execute(
                select(ResearchSubject)
                .where(ResearchSubject.org_id == self.org_id)
                .where(ResearchSubject.id == subject.company_subject_id)
            )
        ).scalar_one_or_none()

    async def _gather_person(
        self, subject: ResearchSubject, company: ResearchSubject | None, missing: list[str]
    ) -> dict[str, SourcePage]:
        pages: dict[str, SourcePage] = {}
        if "exa" in missing:
            return pages
        values = {
            "name": _unquoted(subject.display_name),
            "company": _unquoted(company.display_name) if company else "",
            "domain": (company.website_domain or "") if company else "",
        }
        queries = [
            t.format(**values)
            for t in PERSON_QUERIES
            if all(values[f] for _, f, _, _ in string.Formatter().parse(t) if f)
        ]
        if not queries:
            raise _EndedEarlyError("done", PERSON_NOT_LOOKED_FOR)
        for query in queries:
            for p in await self.sources.search(
                query, exclude_domains=PERSON_EXCLUDED_DOMAINS
            ):
                pages.setdefault(p.url, p)
        return pages

    async def _research_person(
        self,
        subject: ResearchSubject,
        company: ResearchSubject | None,
        run: ResearchRun,
        pages: dict[str, SourcePage],
    ) -> None:
        domain = company.website_domain if company else None
        payload, resp = await self._read(
            skill_research.read_person_pages,
            person_name=subject.display_name,
            company_name=company.display_name if company else None,
            website_domain=domain, pages=list(pages.values()),
        )
        facts = self._admit_facts(payload.get("facts"), pages, research_rules.PERSON_FIELDS)
        posts = [
            c for c in payload.get("items") or ()
            if isinstance(c, Mapping) and c.get("kind") == _POST_KIND
        ]
        items = self._admit_items(posts, pages, domain, research_rules.KINDS)

        await self.store.write_facts(subject.id, run.id, facts)
        await self.store.write_items(subject.id, run.id, items)
        run.sources_count = len({f.source_url for f in facts} | {i.source_url for i in items})
        run.input_hash = input_hash(subject.id, list(pages))
        await self._decide(
            subject, run, resp,
            agent_id="researcher.person",
            output={
                "reason_for_conversation": self._reason(
                    payload.get("reason_for_conversation"), items
                ),
                "facts": len(facts),
                "items": len(items),
            },
        )

    async def _research(
        self, subject: ResearchSubject, run: ResearchRun, pages: dict[str, SourcePage]
    ) -> None:
        known = await self.store.known_stories(subject.id)
        payload, resp = await self._read(
            skill_research.read_company_pages,
            subject_name=subject.display_name,
            website_domain=subject.website_domain, pages=list(pages.values()),
            known_stories=known,
        )

        facts = self._admit_facts(payload.get("facts"), pages)
        items = research_rules.one_item_per_page(self._admit_items(
            payload.get("items"), pages, subject.website_domain, research_rules.COMPANY_KINDS,
            held={fp for fp, _ in known},
        ))
        competitors = await self._admit_competitors(subject, payload.get("competitors"), pages)

        competitor_pages: dict[str, list[SourcePage]] = {}
        if "exa" in self.sources.services_available() and competitors:
            await self._record(run)
            await self.ledger.assert_can_spend(subject.id)
            for c in competitors[:COMPETITORS_WITH_NEWS]:
                found = await self.sources.search(f'"{c.name}"', category="news", num_results=3)
                if found:
                    competitor_pages[c.name] = list(found)
        competitor_items: dict[str, list[ItemCandidate]] = {}
        if competitor_pages:
            await self._record(run)
            await self.ledger.assert_can_spend(subject.id)
            payload2, _ = await self._read(
                skill_research.read_company_pages,
                subject_name=subject.display_name,
                website_domain=subject.website_domain, pages=(),
                competitor_pages=competitor_pages,
            )
            domains = {c.name: c.website_domain for c in competitors}
            by_name = {research_rules.normalize_name(n): n for n in competitor_pages}
            for raw in payload2.get("competitor_items") or ():
                if not isinstance(raw, Mapping):
                    continue
                said = research_rules.normalize_name(_clean_name(raw.get("competitor")))
                name = by_name.get(said)
                if name is None:
                    continue
                own = {p.url: p for p in competitor_pages[name]}
                item = research_rules.admit_item(
                    raw, own, subject_domain=domains.get(name),
                    kinds=research_rules.COMPANY_KINDS,
                )
                if item is not None:
                    competitor_items.setdefault(name, []).append(item)
            competitor_items = {
                name: research_rules.one_item_per_page(group)
                for name, group in competitor_items.items()
            }

        await self.store.write_facts(subject.id, run.id, facts)
        await self.store.write_items(subject.id, run.id, items)
        feed = next((f.value for f in facts if f.field == "newsroom_feed_url"), None)
        if feed is not None:
            subject.newsroom_feed_url = research_rules.own_feed_url(
                feed, subject.website_domain
            )
        for c, other in await self.store.write_competitors(subject.id, competitors):
            await self.store.write_items(other.id, run.id, competitor_items.get(c.name, ()))

        cited = (
            {f.source_url for f in facts}
            | {i.source_url for i in items}
            | {c.cited.source_url for c in competitors}
            | {i.source_url for group in competitor_items.values() for i in group}
        )
        fed = list(pages) + [p.url for group in competitor_pages.values() for p in group]
        run.sources_count = len(cited)
        run.input_hash = input_hash(subject.id, fed)
        await self._decide(
            subject, run, resp,
            agent_id="researcher.company",
            output={
                "reason_for_conversation": self._reason(
                    payload.get("reason_for_conversation"), items
                ),
                "facts": len(facts),
                "items": len(items),
                "competitors": [c.name for c in competitors],
                "competitor_items": sum(len(g) for g in competitor_items.values()),
            },
        )

    async def _decide(
        self,
        subject: ResearchSubject,
        run: ResearchRun,
        resp: LLMResponse,
        *,
        agent_id: str,
        output: dict[str, Any],
    ) -> None:
        run.model_name = resp.model
        decision = AgentDecision(
            org_id=self.org_id,
            agent_id=agent_id,
            agent_version="1",
            triggered_by=run.trigger,
            input_summary=(
                f"person research {subject.id}"
                if subject.kind == "person"
                else f"company research of {subject.display_name}"
            ),
            output=output,
            confidence=resp.confidence,
            rationale=resp.rationale,
            latency_ms=self._latency_ms,
            llm_provider=resp.provider,
            llm_cost_usd=None,
            hitl_status=HitlStatus.NOT_REQUIRED,
            linked_entity_type="research_subjects",
            linked_entity_id=subject.id,
            prompt_version=_prompt_version(subject),
            model_name=resp.model,
            input_hash=run.input_hash,
        )
        self.session.add(decision)
        await self.session.flush()
        run.agent_decision_id = decision.id

    async def _read(self, reader: Any, **kwargs: Any) -> tuple[dict[str, Any], LLMResponse]:
        payload, resp = await reader(self.llm, **kwargs)
        self._reads.append(resp)
        self._latency_ms += resp.latency_ms or 0
        if resp.truncated:
            raise UnreadableReplyError("The model's reply was cut off before it finished.")
        if not payload:
            raise UnreadableReplyError("The model's reply could not be read as JSON.")
        return payload, resp


    @staticmethod
    def _admit_facts(
        raw: Any,
        pages: Mapping[str, SourcePage],
        allowed: Sequence[str] = research_rules.COMPANY_FIELDS,
    ) -> list[FactCandidate]:
        out = []
        for c in raw or ():
            if isinstance(c, Mapping):
                fact = research_rules.admit_fact(c, pages, allowed_fields=allowed)
                if fact is not None:
                    out.append(fact)
        return out

    @staticmethod
    def _admit_items(
        raw: Any,
        pages: Mapping[str, SourcePage],
        domain: str | None,
        kinds: Collection[str],
        held: Collection[str] = (),
    ) -> list[ItemCandidate]:
        out = []
        for c in raw or ():
            if isinstance(c, Mapping):
                item = research_rules.admit_item(c, pages, subject_domain=domain, kinds=kinds)
                if item is not None:
                    out.append(research_rules.route_same_as(item, c, held))
        return out

    async def _admit_competitors(
        self, subject: ResearchSubject, raw: Any, pages: Mapping[str, SourcePage]
    ) -> list[CompetitorCandidate]:
        removed = (
            await self.session.execute(
                select(ResearchSubject.normalized_name, ResearchSubject.website_domain)
                .join(
                    ResearchCompetitor,
                    ResearchCompetitor.competitor_subject_id == ResearchSubject.id,
                )
                .where(ResearchCompetitor.org_id == self.org_id)
                .where(ResearchSubject.org_id == self.org_id)
                .where(ResearchCompetitor.subject_id == subject.id)
                .where(ResearchCompetitor.removed_by_user.is_(True))
            )
        ).all()
        seen = {subject.normalized_name} | {name for name, _ in removed}
        skip_domains = {d for _, d in removed if d} | (
            {subject.website_domain} if subject.website_domain else set()
        )
        out: list[CompetitorCandidate] = []
        for c in raw or ():
            if not isinstance(c, Mapping):
                continue
            name = _clean_name(c.get("name"))
            key = research_rules.normalize_name(name) if name else ""
            if not key or key in seen:
                continue
            cited = research_rules.admit_fact(
                {**c, "field": _COMPETITOR_FIELD, "value": name, "value_number": None},
                pages, allowed_fields=(_COMPETITOR_FIELD,),
            )
            domain = research_rules.normalize_domain(c.get("website") or None)
            if cited is None or (domain and domain in skip_domains):
                continue
            seen.add(key)
            snapshot = c.get("snapshot")
            out.append(
                CompetitorCandidate(
                    name=name,
                    website_domain=domain,
                    snapshot=(snapshot.strip() or None) if isinstance(snapshot, str) else None,
                    cited=cited,
                )
            )
        return out

    @staticmethod
    def _reason(raw: Any, items: Sequence[ItemCandidate]) -> dict[str, Any] | None:
        if not isinstance(raw, Mapping):
            return None
        by_url = {i.source_url: i.fingerprint for i in items}
        refs = [by_url[r] for r in raw.get("rests_on") or () if isinstance(r, str) and r in by_url]
        text = raw.get("text")
        if not isinstance(text, str) or not text.strip() or not refs:
            return None
        return {"text": text.strip(), "rests_on": refs}


    async def _record(self, run: ResearchRun) -> None:
        lines = list(self.sources.drain_costs())
        for resp in self._reads:
            lines.extend(_claude_lines(resp))
        if lines:
            await self.ledger.record_costs(run, lines)
        self._reads = []

    async def _finish(self, run: ResearchRun, status: str, note: str | None) -> ResearchRun:
        run.status = status
        run.note = note
        run.finished_at = datetime.now(UTC)
        await self.session.flush()
        return run
