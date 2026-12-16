"""Test doubles for research: a fake sources port, a stub LLM, and Northwind.

Shared by every research test (runner, triggers, brief, people, watch). No test
ever reaches Exa or SEC EDGAR: `FakeSources` stands in for the port,
and `StubLLM` returns a fixed JSON payload while recording every prompt.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from src.integrations.llm.base import LLMClient, LLMResponse
from src.integrations.research_sources import CompanyHit, CostLine, SourcePage
from src.services.research_rules import UNIT_PRICES_USD

_ONE_PHRASE = re.compile(r'^"([^"]+)"$')


class FakeSources:
    """The `ResearchSources` port, in memory.

    * `search` returns `pages` for any query, except a query that is exactly one
      quoted name (`'"Carrow Logistics"'`, the competitor-news shape), which
      returns `competitor_pages[name]` (or nothing);
    * `company_lookup` returns every one of the `hits` whose registry is in
      `services` — several same-name filers come back together, so the runner's
      ambiguity rule can be exercised; `company_pages(hit)` returns
      `hit_pages[hit.number]` when the hit's registry is connected;
    * `filings_since(hit, since)` returns `filings[hit.number]` dated on or
      after `since` (metered as one free request to the hit's registry), and
      `feed(url)` returns `feeds[url]` (free, no cost line — as live);
    * every call is recorded in `.calls` and metered at the real Exa unit prices;
    * `fail_with` is raised by every call (an outage);
    * `services` is what `services_available()` reports.
    """

    def __init__(
        self,
        pages: Mapping[str, SourcePage],
        hits: Sequence[CompanyHit] = (),
        *,
        fail_with: Exception | None = None,
        competitor_pages: Mapping[str, Sequence[SourcePage]] | None = None,
        hit_pages: Mapping[str, Sequence[SourcePage]] | None = None,
        services: Sequence[str] = ("exa", "sec"),
        filings: Mapping[str, Sequence[SourcePage]] | None = None,
        feeds: Mapping[str, Sequence[SourcePage]] | None = None,
    ) -> None:
        self.pages = dict(pages)
        self.hits = list(hits)
        self.fail_with = fail_with
        self.competitor_pages = dict(competitor_pages or {})
        self.hit_pages = dict(hit_pages or {})
        self.services = list(services)
        self.filings = dict(filings or {})
        self.feeds = dict(feeds or {})
        self.calls: list[tuple[str, Any, dict[str, Any]]] = []
        self._units: dict[tuple[str, str], int] = {}

    def _meter(self, service: str, kind: str, units: int) -> None:
        if units > 0:
            self._units[(service, kind)] = self._units.get((service, kind), 0) + units

    def _call(self, name: str, arg: Any, **kwargs: Any) -> None:
        self.calls.append((name, arg, kwargs))
        if self.fail_with is not None:
            raise self.fail_with

    async def search(
        self,
        query: str,
        *,
        num_results: int = 10,
        start_published: date | None = None,
        category: str | None = None,
        exclude_domains: Sequence[str] = (),
    ) -> list[SourcePage]:
        self._call(
            "search", query, num_results=num_results, start_published=start_published,
            category=category, exclude_domains=tuple(exclude_domains),
        )
        if "exa" not in self.services:
            return []
        m = _ONE_PHRASE.match(query)
        found = (
            list(self.competitor_pages.get(m.group(1), ()))
            if m
            else list(self.pages.values())
        )[:num_results]
        self._meter("exa", "requests", 1)
        self._meter("exa", "pages", len(found))
        return found

    async def company_lookup(self, name: str, *, website_domain: str | None) -> list[CompanyHit]:
        self._call("company_lookup", name, website_domain=website_domain)
        found = [h for h in self.hits if h.registry in self.services]
        if "sec" in self.services:
            self._meter("sec", "requests", 1)
        return found

    async def company_pages(self, hit: CompanyHit) -> list[SourcePage]:
        self._call("company_pages", hit.number)
        if hit.registry not in self.services:
            return []
        self._meter(hit.registry, "requests", 1)
        return list(self.hit_pages.get(hit.number, ()))

    async def filings_since(self, hit: CompanyHit, since: date) -> list[SourcePage]:
        self._call("filings_since", hit.number, since=since)
        self._meter(hit.registry, "requests", 1)
        return [
            p for p in self.filings.get(hit.number, ())
            if p.published_at is not None and p.published_at >= since
        ]

    async def feed(self, url: str) -> list[SourcePage]:
        self._call("feed", url)
        return list(self.feeds.get(url, ()))

    def drain_costs(self) -> list[CostLine]:
        lines = [
            CostLine(service, units, kind, UNIT_PRICES_USD[(service, kind)] * units)
            for (service, kind), units in self._units.items()
        ]
        self._units = {}
        return lines

    def services_available(self) -> list[str]:
        return list(self.services)

    def searches(self) -> list[str]:
        return [arg for name, arg, _ in self.calls if name == "search"]


class StubLLM(LLMClient):
    """Returns `payload` as JSON on every call; records each prompt."""

    provider_name = "stub"
    model = "stub-claude-1"

    def __init__(
        self,
        payload: Mapping[str, Any],
        *,
        cost_usd: Decimal = Decimal("0.32"),
        fail_with: Exception | None = None,
    ) -> None:
        self.payload = payload
        self.cost_usd = cost_usd
        self.fail_with = fail_with
        self.prompts: list[str] = []
        self.systems: list[str] = []
        self.kwargs: list[dict[str, Any]] = []

    async def complete(self, *, system, messages, max_tokens=1024, temperature=0.2, tools=None):
        last = messages[-1]
        content = last["content"] if isinstance(last, dict) else last.content
        self.systems.append(system)
        self.prompts.append(content)
        self.kwargs.append({"max_tokens": max_tokens, "temperature": temperature})
        if self.fail_with is not None:
            raise self.fail_with
        return LLMResponse(
            content=json.dumps(self.payload),
            confidence=0.85,
            rationale=None,
            model=self.model,
            provider=self.provider_name,
            input_tokens=1200,
            output_tokens=400,
            cost_usd=self.cost_usd,
            latency_ms=5,
            stop_reason="end_turn",
        )

    async def embed(self, *, text: str) -> list[float]:
        raise NotImplementedError


# ── Northwind: the comp's company ──────────────────────────────────────────

_NOW = datetime(2026, 11, 2, 9, 0, tzinfo=UTC)


def page(
    url: str, title: str, text: str, published: date | None,
    *, service: str = "exa", retrieved_at: datetime = _NOW, form: str | None = None,
) -> SourcePage:
    domain = url.split("://", 1)[-1].split("/", 1)[0]
    return SourcePage(url, domain, title, text, published, retrieved_at, service, form)


@dataclass(frozen=True)
class Fixture:
    name: str
    website: str
    pages: dict[str, SourcePage]
    payload: dict[str, Any]
    competitor_pages: dict[str, list[SourcePage]] = field(default_factory=dict)


HOME = "https://northwind-freight.example/"
ANNUAL = "https://northwind-freight.example/annual-report-2026.pdf"
TALKS = "https://logisticsweekly.example/northwind-pallet-network-talks"
DIRECTORY = "https://directory.example/northwind"
CARROW_DEPOT = "https://carrow.example/news/new-midlands-depot"
CARROW_CEO = "https://freightnews.example/carrow-names-new-chief-executive"

_PAGES = [
    page(HOME, "Northwind Freight — pallet distribution",
         "Northwind Freight runs pallet distribution across the UK and Ireland. "
         "Our network serves 2,400 customers every week.", date(2026, 11, 1)),
    page(ANNUAL, "Annual report 2026",
         "Northwind Freight Group plc. Annual report 2026. "
         "At year end the group employed 1,340 staff. "
         "Group revenue was £412 million, up 6% on the year. "
         "Our main competitors are Carrow Logistics and Fenmoor Transport. "
         "The board is led by Tom Hale, chief executive, and Priya Shah, finance director.",
         date(2026, 4, 30)),
    page(TALKS, "Northwind in talks to sell its pallet network",
         "Northwind Freight is in talks to sell its pallet network to a private "
         "equity buyer, people familiar with the matter said.",
         date(2026, 10, 12)),
    page(DIRECTORY, "Northwind Freight — business directory",
         "Northwind Freight, Leeds. Logistics.", None),
]

_CARROW_PAGES = [
    page(CARROW_DEPOT, "Carrow opens a Midlands depot",
         "Carrow Logistics has opened a 200,000 square foot depot near Coventry.",
         date(2026, 9, 3)),
    page(CARROW_CEO, "Carrow names a new chief executive",
         "Carrow Logistics has appointed Dana Reyes as chief executive from January.",
         date(2026, 10, 20)),
]

_PAYLOAD: dict[str, Any] = {
    "facts": [
        {"field": "what_they_do", "value": "Pallet distribution across the UK and Ireland",
         "value_number": None, "currency": None, "source_url": HOME,
         "quote": "Northwind Freight runs pallet distribution across the UK and Ireland.",
         "published_at": None},
        {"field": "staff", "value": "1,340", "value_number": 1340, "currency": None,
         "source_url": ANNUAL, "quote": "At year end the group employed 1,340 staff.",
         "published_at": "2026-04-30"},
        {"field": "revenue", "value": "£412 million", "value_number": 412000000,
         "currency": "GBP", "source_url": ANNUAL,
         "quote": "Group revenue was £412 million, up 6% on the year.",
         "published_at": "2026-04-30"},
        {"field": "leadership",
         "value": "Tom Hale, chief executive; Priya Shah, finance director",
         "value_json": [
             {"name": "Tom Hale", "title": "Chief executive", "email": "never kept"},
             {"name": "Priya Shah", "title": "Finance director"},
         ],
         "source_url": ANNUAL,
         "quote": "The board is led by Tom Hale, chief executive, and Priya Shah, "
                  "finance director.",
         "published_at": "2026-04-30"},
    ],
    "competitors": [
        {"name": "Carrow Logistics", "website": "https://carrow.example",
         "snapshot": "Pallet network operator in the UK",
         "source_url": ANNUAL,
         "quote": "Our main competitors are Carrow Logistics and Fenmoor Transport.",
         "published_at": "2026-04-30"},
    ],
    "items": [
        {"headline": "Northwind in talks to sell its pallet network",
         "summary": "A private equity buyer is in talks for the pallet network.",
         "kind": "ownership", "tone": "watch", "source_url": TALKS,
         "quote": "Northwind Freight is in talks to sell its pallet network to a private "
                  "equity buyer, people familiar with the matter said.",
         "published_at": "2026-10-12"},
    ],
    "reason_for_conversation": {
        "text": "A sale of the pallet network may change who they buy from.",
        "rests_on": [TALKS],
    },
    "competitor_items": [
        {"competitor": "Carrow Logistics", "headline": "Carrow opens a Midlands depot",
         "summary": "A new 200,000 sq ft depot near Coventry.", "kind": "operations",
         "tone": "watch", "source_url": CARROW_DEPOT,
         "quote": "Carrow Logistics has opened a 200,000 square foot depot near Coventry.",
         "published_at": "2026-09-03"},
        {"competitor": "Carrow Logistics", "headline": "Carrow names a new chief executive",
         "summary": "Dana Reyes becomes chief executive in January.", "kind": "leadership",
         "tone": "mixed", "source_url": CARROW_CEO,
         "quote": "Carrow Logistics has appointed Dana Reyes as chief executive from January.",
         "published_at": "2026-10-20"},
    ],
}

NORTHWIND = Fixture(
    name="Northwind Freight",
    website="https://www.northwind-freight.example",
    pages={p.url: p for p in _PAGES},
    payload=_PAYLOAD,
    competitor_pages={"Carrow Logistics": _CARROW_PAGES},
)


def hit(name: str, number: str, address: str | None = None) -> CompanyHit:
    """An SEC EDGAR filer (the one register company research reads)."""
    return CompanyHit(
        name=name, number=number, registry="sec", status=None, address=address,
        url=f"https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={number}",
    )
