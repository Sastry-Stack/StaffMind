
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

    def __init__(self, service: str) -> None:
        self._service = service
        self._units: dict[str, int] = {}

    def add(self, unit_kind: str, units: int = 1) -> None:
        if units > 0:
            self._units[unit_kind] = self._units.get(unit_kind, 0) + units

    def drain(self) -> list[CostLine]:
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
    client, _ = egress_client(url, allowlist=allowlist)
    if transport is not None:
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
        hits: list[CompanyHit] = []
        if self._sec is not None:
            async with self._guard("sec_edgar"):
                filer = await self._sec.find_cik(name)
            if filer is not None:
                hits.append(filer)
        return hits

    async def company_pages(self, hit: CompanyHit) -> list[SourcePage]:
        if hit.registry == "sec" and self._sec is not None:
            async with self._guard("sec_edgar"):
                return await self._sec.company_pages(hit.number)
        return []

    async def filings_since(self, hit: CompanyHit, since: date) -> list[SourcePage]:
        if hit.registry == "sec" and self._sec is not None:
            async with self._guard("sec_edgar"):
                return await self._sec.filings_since(hit.number, since)
        return []

    async def feed(self, url: str) -> list[SourcePage]:
        from src.integrations.feeds import read_feed

        host = (urlsplit(url).hostname or "unknown").lower()
        async with self._guard(f"feed:{host}"[:50]):
            return await read_feed(url)

    def drain_costs(self) -> list[CostLine]:
        lines: list[CostLine] = []
        for client in (self._exa, self._sec):
            if client is not None:
                lines.extend(client.drain_costs())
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
    sec_on = await _enabled("sec_edgar")
    return LiveSources(
        session, org_id,
        exa=ExaClient(exa_key) if exa_key else None,
        sec=SecEdgarClient(get_settings().SEC_EDGAR_USER_AGENT) if sec_on else None,
    )
