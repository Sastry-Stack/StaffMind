"""Company research: the sources port.

A `SourcePage` is one page a research service fetched — a web page, a filing,
a feed entry. Every fact and item the Researcher admits must cite one of these
by URL and quote a sentence that is really in its text.

This module is also the ONLY door research uses to reach the outside world:
`LiveSources` is the single implementation of the `ResearchSources` port, every
call it makes runs inside the circuit breaker, and every adapter beneath it
goes out through the guarded egress client (`http_egress`). A source that
cannot be reached — a 5xx, a timeout, an open breaker — raises `DegradedMode`
(Iron Rule 8) so the runner can end the run `failed` with the reason instead of
reporting "looked for, not found" for something that was never looked at.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Protocol
from urllib.parse import urlsplit

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.exceptions import DegradedMode
from src.integrations import circuit_breaker
from src.integrations.http_egress import egress_client, validate_egress_url
from src.services import integration_config_service
from src.services.integration_config_service import IntegrationNotConfigured


@dataclass(frozen=True)
class SourcePage:
    url: str
    domain: str
    title: str
    text: str
    published_at: date | None
    retrieved_at: datetime
    service: str
    #: A filing's form type ("AA", "10-K"), so it is classified by the fixed
    #: table; None for anything that is not a filing.
    form: str | None = None


@dataclass(frozen=True)
class CompanyHit:
    name: str
    number: str
    registry: str
    status: str | None
    address: str | None
    url: str


@dataclass(frozen=True)
class CostLine:
    service: str
    units: int
    unit_kind: str
    amount_usd: Decimal


class ResearchSources(Protocol):
    async def search(
        self,
        query: str,
        *,
        num_results: int = 10,
        start_published: date | None = None,
        category: str | None = None,
        exclude_domains: Sequence[str] = (),
    ) -> list[SourcePage]: ...

    async def company_lookup(
        self, name: str, *, website_domain: str | None
    ) -> list[CompanyHit]: ...

    async def company_pages(self, hit: CompanyHit) -> list[SourcePage]: ...

    async def filings_since(self, hit: CompanyHit, since: date) -> list[SourcePage]: ...

    async def feed(self, url: str) -> list[SourcePage]: ...

    def drain_costs(self) -> list[CostLine]: ...

    def services_available(self) -> list[str]: ...


class CostMeter:
    """Counts the units a client used; prices come from the one table."""

    def __init__(self, service: str) -> None:
        self._service = service
        self._units: dict[str, int] = {}

    def add(self, unit_kind: str, units: int = 1) -> None:
        if units > 0:
            self._units[unit_kind] = self._units.get(unit_kind, 0) + units

    def drain(self) -> list[CostLine]:
        # Deferred: research_rules imports SourcePage from this module.
        from src.services.research_rules import UNIT_PRICES_USD

        lines = [
            CostLine(
                self._service, units, kind,
                UNIT_PRICES_USD[(self._service, kind)] * units,
            )
            for kind, units in self._units.items()
        ]
        self._units = {}
        return lines


async def http_json(
    method: str,
    url: str,
    *,
    service: str,
    allowlist: tuple[str, ...],
    transport: httpx.AsyncBaseTransport | None = None,
    allow_404: bool = False,
    **kwargs: Any,
) -> Any:
    """One outbound call through the guarded client; the JSON body, or None for
    an allowed 404. Anything that means "the source cannot answer right now"
    (timeout, network error, 5xx, 429, auth refusal) raises `DegradedMode`."""
    client, _ = egress_client(url, allowlist=allowlist)
    if transport is not None:
        # Tests only: same validation, same no-redirect rule, a fake wire.
        await client.aclose()
        validate_egress_url(url, allowlist=allowlist)
        client = httpx.AsyncClient(
            transport=transport, follow_redirects=False, timeout=15.0
        )
    try:
        async with client:
            resp = await client.request(method, url, **kwargs)
    except httpx.HTTPError as exc:
        raise DegradedMode(f"{service} could not be reached: {exc}") from exc
    if resp.status_code == 404 and allow_404:
        return None
    if resp.status_code != 200:
        raise DegradedMode(
            f"{service} returned {resp.status_code}.",
            details={"service": service, "status": resp.status_code},
        )
    try:
        return resp.json()
    except ValueError as exc:
        raise DegradedMode(f"{service} returned an unreadable response.") from exc


class LiveSources:
    """The single implementation of the port: each configured connector, each
    call inside the circuit breaker. A connector the org has not set up is
    simply absent from `services_available()`."""

    def __init__(
        self,
        session: AsyncSession,
        org_id: uuid.UUID,
        *,
        exa: Any | None = None,
        sec: Any | None = None,
    ) -> None:
        self._session = session
        self._org_id = org_id
        self._exa = exa
        self._sec = sec

    def services_available(self) -> list[str]:
        out = []
        if self._exa is not None:
            out.append("exa")
        if self._sec is not None:
            out.append("sec")
        return out

    @asynccontextmanager
    async def _guard(self, connector: str) -> AsyncIterator[None]:
        """The breaker around one call. `guarded` re-raises a `DegradedMode`
        without counting it, and an outage reaches us AS a `DegradedMode`
        (5xx, timeout), so the failure is recorded here — otherwise the streak
        never grows and the breaker never opens for Exa or SEC EDGAR."""
        async with circuit_breaker.guarded(
            self._session, org_id=self._org_id, integration_name=connector
        ):
            try:
                yield
            except DegradedMode as exc:
                await circuit_breaker.record_failure(
                    self._session, org_id=self._org_id,
                    integration_name=connector, message=str(exc),
                )
                raise

    async def search(
        self,
        query: str,
        *,
        num_results: int = 10,
        start_published: date | None = None,
        category: str | None = None,
        exclude_domains: Sequence[str] = (),
    ) -> list[SourcePage]:
        if self._exa is None:
            return []
        async with self._guard("exa"):
            return await self._exa.search(
                query, num_results=num_results, start_published=start_published,
                category=category, exclude_domains=exclude_domains,
            )

    async def company_lookup(
        self, name: str, *, website_domain: str | None
    ) -> list[CompanyHit]:
        """Every registered company of that name: SEC EDGAR's filer (Ruling
        R18). Telling hits apart is the runner's job — several hits and no
        website end the run ambiguous."""
        hits: list[CompanyHit] = []
        if self._sec is not None:
            async with self._guard("sec_edgar"):
                filer = await self._sec.find_cik(name)
            if filer is not None:
                hits.append(filer)
        return hits

    async def company_pages(self, hit: CompanyHit) -> list[SourcePage]:
        """The registered company's own record, from the hit's own registry
        (an SEC filer is read from EDGAR's JSON, never from a web copy);
        nothing when that registry is not connected."""
        if hit.registry == "sec" and self._sec is not None:
            async with self._guard("sec_edgar"):
                return await self._sec.company_pages(hit.number)
        return []

    async def filings_since(self, hit: CompanyHit, since: date) -> list[SourcePage]:
        """The register's filings since `since`, from the hit's own registry;
        nothing when that registry is not connected."""
        if hit.registry == "sec" and self._sec is not None:
            async with self._guard("sec_edgar"):
                return await self._sec.filings_since(hit.number, since)
        return []

    async def feed(self, url: str) -> list[SourcePage]:
        """A newsroom or regulator feed. No connector: a public feed needs no
        key, so it is always available; each feed host has its own breaker so
        one dead newsroom never blocks another."""
        from src.integrations.feeds import read_feed

        host = (urlsplit(url).hostname or "unknown").lower()
        async with self._guard(f"feed:{host}"[:50]):
            return await read_feed(url)

    def drain_costs(self) -> list[CostLine]:
        lines: list[CostLine] = []
        for client in (self._exa, self._sec):
            if client is not None:
                lines.extend(client.drain_costs())
        # A feed read is free; it leaves no cost line (the ledger records spend).
        return lines


async def live_sources_for_org(session: AsyncSession, org_id: uuid.UUID) -> LiveSources:
    from src.core.config import get_settings
    from src.integrations.exa import ExaClient
    from src.integrations.sec_edgar import SecEdgarClient

    async def _key(connector: str) -> str | None:
        try:
            resolved = await integration_config_service.resolve_for_org(
                session, org_id, connector
            )
        except IntegrationNotConfigured:
            return None
        return resolved.secret("api_key") or None

    async def _enabled(connector: str) -> bool:
        try:
            await integration_config_service.resolve_for_org(session, org_id, connector)
        except IntegrationNotConfigured:
            return False
        return True

    exa_key = await _key("exa")
    # SEC EDGAR has no key: the org switches the connector on, and the
    # platform names itself to EDGAR with its contact User-Agent.
    sec_on = await _enabled("sec_edgar")
    return LiveSources(
        session, org_id,
        exa=ExaClient(exa_key) if exa_key else None,
        sec=SecEdgarClient(get_settings().SEC_EDGAR_USER_AGENT) if sec_on else None,
    )
