"""One research run on one subject — a company or a person — end to end.

load subject → budget check → identify → gather → budget check → read
(Claude, pages fenced) → admit (`research_rules`, the only admission) →
competitor news → persist → decision row → costs → an honest ending.

A person is researched from public professional sources only: LinkedIn is
excluded on every search (it is a reserved source, never called), there is no
registry lookup, and the run is `skipped` with no cost when the org has person
research switched off. A person's run and costs carry their company's subject,
so what a person costs counts toward their company.

Every run ends in exactly one of: `skipped` (person research is off), `done`,
`failed` (a source or the model could not answer — the reason is in `note`),
`capped` (the budget or the company's cap is reached — costs already incurred
are recorded first), or
`ambiguous` (several registered companies share the name and no website tells
them apart — nothing is researched against a guess).

Nothing is written to facts, items or competitors until every read of the run
has succeeded, so a failure can never leave half a brief behind. Research never
writes to a business record and never goes through Approvals.
"""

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
#: Talent Solutions only: the page that prints the company's phone number.
CONTACT_QUERY = "{name} contact us phone number headquarters address"
#: The registers a company is identified in (SEC EDGAR).
REGISTRIES = frozenset({"sec"})
PERSON_QUERIES = (
    '"{name}" "{company}"',
    '"{name}" {company} interview OR speaker OR keynote OR podcast',
    'site:{domain} "{name}"',
)
#: Public professional sources only: LinkedIn is a reserved source (spec §8a).
PERSON_EXCLUDED_DOMAINS = ("linkedin.com",)
PERSON_RESEARCH_OFF = "person research is off"
#: Every person query needs the company or its website: with neither, nothing
#: is searched, and the run must not claim it looked and found nothing.
PERSON_NOT_LOOKED_FOR = "Not looked for: no company is known for this person."
_POST_KIND = "post"
NEWS_MONTHS = 20
COMPETITORS_WITH_NEWS = 3
_COMPETITOR_FIELD = "competitor"


def months_before(day: date, months: int) -> date:
    """The same day `months` earlier, clamped to the month's end."""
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
    """A name fit to sit inside a quoted search phrase."""
    return " ".join(name.replace('"', " ").split())


def _clean_name(value: Any) -> str:
    return " ".join(value.split())[:120] if isinstance(value, str) else ""


def _claude_lines(resp: LLMResponse) -> list[CostLine]:
    # The adapter prices the call as a whole; the amount rides the input line.
    return [
        CostLine("claude", resp.input_tokens, "tokens_in", resp.cost_usd),
        CostLine("claude", resp.output_tokens, "tokens_out", Decimal("0")),
    ]


class UnreadableReplyError(Exception):
    """The model answered, but not with something the run can admit."""


class _EndedEarlyError(Exception):
    """A run that stops early on purpose (ambiguous, or a person not looked for)."""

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
        self._reads: list[LLMResponse] = []  # read but not yet on the ledger
        self._latency_ms = 0  # every read of the run, for the decision row

    # ── the run ─────────────────────────────────────────────────────────

    async def run(
        self, subject_id: uuid.UUID, *, trigger: str, run_id: uuid.UUID | None = None
    ) -> ResearchRun:
        subject = await self._subject(subject_id)
        # The Celery session has no division; everything this run writes
        # belongs to the subject's (0111).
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
            # The brief reads "not connected" from the run it shows, not today's config.
            run.missing_services = missing
            company: ResearchSubject | None = None
            if person:
                company = await self._company_of(subject)
                pages = await self._gather_person(subject, company, missing)
            else:
                hit = await self._identify(subject, missing)
                pages = await self._gather(subject, hit, missing)
            await self._record(run)
            # Review Focus 3: the searches may have tipped the month over.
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
        except Exception as exc:  # an adapter or the model could not answer
            await self._record(run)
            return await self._finish(run, "failed", f"{type(exc).__name__}: {exc}")

    # ── steps ───────────────────────────────────────────────────────────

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
        """The registered company, when it can be told apart; ends the run
        `ambiguous` when several share the name and no website separates them."""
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
        # Several hits but a website: the web search is anchored on the site,
        # and the registry is not read against a guess.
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
                # A Staffing account's Phone is filled from research (Use this),
                # and a switchboard number is on a contact page, which none of
                # the queries above reliably finds. Staffing only: one more
                # search costs money, and Services has no Use this for phone.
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
        """Public pages about the person: never LinkedIn, never a registry.
        A query whose company or website is unknown is not run at all; when
        none can run, the run ends saying so (facts and last run untouched)."""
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

        # Every read succeeded: now, and only now, persist.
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
        # One page is one story (the live run got one notes offering twice).
        items = research_rules.one_item_per_page(self._admit_items(
            payload.get("items"), pages, subject.website_domain, research_rules.COMPANY_KINDS,
            held={fp for fp, _ in known},
        ))
        competitors = await self._admit_competitors(subject, payload.get("competitors"), pages)

        # Competitor news, in the same run: a smaller second read.
        competitor_pages: dict[str, list[SourcePage]] = {}
        if "exa" in self.sources.services_available() and competitors:
            # The first read may have tipped the month over: never search past the cap.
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

        # Every read succeeded: now, and only now, persist.
        await self.store.write_facts(subject.id, run.id, facts)
        await self.store.write_items(subject.id, run.id, items)
        # The sweep reads a newsroom feed only on the company's own website.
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
        """The run's AgentDecision v2 row (L0: research writes no record)."""
        run.model_name = resp.model
        decision = AgentDecision(
            org_id=self.org_id,
            agent_id=agent_id,
            agent_version="1",
            triggered_by=run.trigger,
            # A person's name is never kept on a decision; a company's may be.
            input_summary=(
                f"person research {subject.id}"
                if subject.kind == "person"
                else f"company research of {subject.display_name}"
            ),
            output=output,
            confidence=resp.confidence,  # stored for the schema; never displayed
            rationale=resp.rationale,
            latency_ms=self._latency_ms,
            llm_provider=resp.provider,
            # The research ledger is the one home for research cost (money is
            # leadership only there); the decision row carries none.
            llm_cost_usd=None,
            hitl_status=HitlStatus.NOT_REQUIRED,  # L0: research writes no record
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
        """One Claude read. A reply that was cut off or is not JSON fails the
        run; it is never an empty "found nothing"."""
        payload, resp = await reader(self.llm, **kwargs)
        self._reads.append(resp)
        self._latency_ms += resp.latency_ms or 0
        if resp.truncated:
            raise UnreadableReplyError("The model's reply was cut off before it finished.")
        if not payload:
            raise UnreadableReplyError("The model's reply could not be read as JSON.")
        return payload, resp

    # ── admission (all of it is research_rules')────────────────────────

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
        """A company passes `COMPANY_KINDS` (its "post" is dropped); a person
        keeps the whole vocabulary for their talks and posts."""
        out = []
        for c in raw or ():
            if isinstance(c, Mapping):
                item = research_rules.admit_item(c, pages, subject_domain=domain, kinds=kinds)
                if item is not None:
                    # Admission passed; `same_as` only routes the merge.
                    out.append(research_rules.route_same_as(item, c, held))
        return out

    async def _admit_competitors(
        self, subject: ResearchSubject, raw: Any, pages: Mapping[str, SourcePage]
    ) -> list[CompetitorCandidate]:
        """Competitors cited like a fact (same admission), minus the subject
        itself, duplicates and any the user removed."""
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
        """The Likely reason, with what it rests on translated from item URLs
        to item fingerprints (what `research_rules.reason_view` checks)."""
        if not isinstance(raw, Mapping):
            return None
        by_url = {i.source_url: i.fingerprint for i in items}
        refs = [by_url[r] for r in raw.get("rests_on") or () if isinstance(r, str) and r in by_url]
        text = raw.get("text")
        if not isinstance(text, str) or not text.strip() or not refs:
            return None
        return {"text": text.strip(), "rests_on": refs}

    # ── bookkeeping ─────────────────────────────────────────────────────

    async def _record(self, run: ResearchRun) -> None:
        """Record what was spent so far: adapter lines, then any reads."""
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
