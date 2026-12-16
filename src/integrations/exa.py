"""Exa web search for company research.

Sends only the query text (company and person names). Every call goes through
the guarded egress client pinned to `api.exa.ai`; an Exa outage raises
`DegradedMode` so the run fails honestly rather than reporting nothing found.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, date, datetime

import httpx

from src.integrations.research_sources import CostLine, CostMeter, SourcePage, http_json
from src.services.research_rules import normalize_domain

EXA_HOST = "api.exa.ai"
MAX_CHARACTERS = 8000


def _parse_date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).date()
    except ValueError:
        return None


class ExaClient:
    def __init__(
        self, api_key: str, *, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        self._api_key = api_key
        self._transport = transport
        self._meter = CostMeter("exa")
        self.base_url = f"https://{EXA_HOST}/search"

    async def search(
        self,
        query: str,
        *,
        num_results: int = 10,
        start_published: date | None = None,
        category: str | None = None,
        exclude_domains: Sequence[str] = (),
    ) -> list[SourcePage]:
        body: dict = {
            "query": query,
            "type": "auto",
            "numResults": num_results,
            "contents": {"text": {"maxCharacters": MAX_CHARACTERS}},
        }
        if start_published:
            body["startPublishedDate"] = f"{start_published.isoformat()}T00:00:00.000Z"
        if category:
            body["category"] = category
        if exclude_domains:
            body["excludeDomains"] = list(exclude_domains)
        data = await http_json(
            "POST", self.base_url, service="exa", allowlist=(EXA_HOST,),
            transport=self._transport, headers={"x-api-key": self._api_key}, json=body,
        )
        self._meter.add("requests")
        retrieved = datetime.now(UTC)
        pages: list[SourcePage] = []
        for r in data.get("results") or []:
            text = (r.get("text") or "").strip()
            url = r.get("url") or ""
            if not text or not url:
                continue
            pages.append(
                SourcePage(
                    url=url,
                    domain=normalize_domain(url) or "",
                    title=r.get("title") or url,
                    text=text,
                    published_at=_parse_date(r.get("publishedDate")),
                    retrieved_at=retrieved,
                    service="exa",
                )
            )
        self._meter.add("pages", len(pages))
        return pages

    def drain_costs(self) -> list[CostLine]:
        return self._meter.drain()
