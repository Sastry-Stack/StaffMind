"""Dynamics 365 OData connector. Closes Phase-0 carry-over P0-M-5.

Spec: §05.21 data-migration-dynamics365, FR-DM-04.

Two modes:
  * DYNAMICS_DEV_MOCK=True  — returns synthetic rows from an in-process
                              fixture so the import flow can be
                              exercised without a real Dynamics tenant.
  * DYNAMICS_DEV_MOCK=False — performs OAuth 2.0 client-credentials auth
                              against login.microsoftonline.com, then
                              issues OData GET against
                              `<base>/api/data/v9.2/<entity>?$select=...`.

Entities covered: accounts, contacts, leads, opportunities. This connector is a
FIRST-TIME SYNC tool only — the one-time guardrail lives in
`DynamicsMigrationService` (`migration_runs` ledger), which is the only
caller. Never wire it to a schedule or a webhook.

Iron Rule 8: every failure raises DegradedMode. Callers wrap in
circuit_breaker.guarded(...) and a Celery retry takes the next attempt.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx

from src.core.config import get_settings
from src.core.exceptions import DegradedMode
from src.core.logging import get_logger

log = get_logger(__name__)


#: The identity host. The ONE non-GET this connector may issue is the OAuth
#: client-credentials token request, and it goes here — never to the Dynamics
#: tenant. Kept as a constant so `_dynamics_request` can tell the two apart by
#: host rather than by trusting the caller.
_IDENTITY_HOST = "login.microsoftonline.com"


class DynamicsWriteAttempted(RuntimeError):
    """Raised when anything tries to modify data in Dynamics 365.

    STRICT READ-ONLY, at the org's explicit instruction (2026-08-20): "don't
    create or update or delete anything in D365 — you can do only read, and push
    the data to our local."

    The connector was already read-only in practice — one POST for the token,
    GETs for everything else — but that was a property of the current code, not
    a guarantee. Somebody adding a write later would have met no resistance. Now
    every request to the Dynamics host passes `_dynamics_request`, which refuses
    any method but GET before the socket is opened, so a write cannot leave this
    process even by mistake.

    This is our half of the guardrail. The other half is not ours to enforce and
    matters more: the app registration's Dataverse security role should grant
    READ only. Code can be edited; a server-side permission cannot be talked
    round by our code at all. Set both.
    """


def _assert_read_only(method: str, url: str) -> None:
    """Refuse any non-GET aimed at the Dynamics tenant.

    The identity host is matched on the PARSED HOSTNAME, never as a substring of
    the URL. A substring test looks equivalent and is not: it would wave through
    `https://…dynamics.com/api/data/v9.2/accounts?x=login.microsoftonline.com`,
    where the query string carries the trusted name and the request is a write
    to the tenant. Comparing `urlsplit(...).hostname` cannot be fooled that way.
    """
    if method.upper() == "GET":
        return
    if (urlsplit(url).hostname or "").lower() == _IDENTITY_HOST:
        # The OAuth token exchange. It reads a token; it changes no StaffMind data.
        return
    raise DynamicsWriteAttempted(
        f"Dynamics 365 is READ-ONLY from this application: refused {method.upper()} "
        # Path only — a URL can carry a token in its query, and a refusal
        # message ends up in logs and tickets.
        f"to {url.split('?', 1)[0]}. Import data into the StaffMind instead — nothing "
        "is ever written back to Dynamics."
    )


async def _dynamics_request(
    client: httpx.AsyncClient, method: str, url: str, **kwargs
) -> httpx.Response:
    """The ONLY door to the Dynamics host. Read-only, checked every call."""
    _assert_read_only(method, url)
    return await client.request(method, url, **kwargs)


@dataclass(frozen=True, slots=True)
class DynamicsAccountRow:
    """Subset of Dynamics 365 `accounts` entity used by the StaffMind ingester."""
    accountid: str
    name: str
    websiteurl: str | None
    address1_country: str | None
    industrycode: int | None
    revenue: float | None
    #: Dynamics' own creation stamp (ISO-8601 UTC). Carried so an imported
    #: record keeps the age it actually has — without it every row looked as
    #: though it arrived on import day, and anything reading age was wrong.
    createdon: str | None = None


@dataclass(frozen=True, slots=True)
class DynamicsContactRow:
    """Subset of Dynamics 365 `contacts`. `account_name` comes from the
    $expand on parentcustomerid_account — the ingester resolves it against
    already-imported StaffMind accounts by normalized name (miss = honest error)."""
    contactid: str
    firstname: str | None
    lastname: str | None
    emailaddress1: str | None
    telephone1: str | None
    jobtitle: str | None
    account_name: str | None
    createdon: str | None = None


@dataclass(frozen=True, slots=True)
class DynamicsLeadRow:
    """Subset of Dynamics 365 `leads`. Only OPEN leads (statecode 0) are
    pulled — qualified leads became opportunities (imported separately) and
    disqualified leads are dead history; importing either would duplicate
    or pollute the live funnel."""
    leadid: str
    createdon: str | None
    subject: str | None
    firstname: str | None
    lastname: str | None
    companyname: str | None
    emailaddress1: str | None
    telephone1: str | None
    jobtitle: str | None


@dataclass(frozen=True, slots=True)
class DynamicsOpportunityRow:
    """Subset of Dynamics 365 `opportunities`. statecode: 0 open / 1 won /
    2 lost. salesstage: 0 Qualify / 1 Develop / 2 Propose / 3 Close."""
    opportunityid: str
    createdon: str | None
    name: str
    account_name: str | None
    estimatedvalue: float | None
    closeprobability: int | None
    estimatedclosedate: str | None
    actualclosedate: str | None
    statecode: int | None
    salesstage: int | None
    currency: str | None


async def _access_token(client: httpx.AsyncClient, *, base_url: str) -> str:
    cfg = get_settings()

    # A pre-minted DELEGATED token wins, and skips the client-credentials flow
    # entirely. This is the escape hatch for the case that actually blocks a
    # migration: Dataverse refuses a service principal until an admin creates an
    # Application User for it (0x80072560), while a human with Dynamics access
    # needs no such record. Mint per run, pass to that process only — see
    # `Settings.DYNAMICS_ACCESS_TOKEN`.
    #
    # The read-only guard does NOT depend on which token is in play: it refuses
    # by METHOD, so a delegated token that happens to carry write privileges in
    # Dynamics still cannot be used to write from here.
    delegated = (getattr(cfg, "DYNAMICS_ACCESS_TOKEN", "") or "").strip()
    if delegated:
        if not base_url:
            raise DegradedMode(
                "DYNAMICS_ACCESS_TOKEN is set but DYNAMICS_BASE_URL is empty — "
                "a token is useless without the environment it belongs to."
            )
        # Length only. A bearer token is a credential and never belongs in a log.
        log.info("dynamics.delegated_token_in_use", token_chars=len(delegated))
        return delegated

    tenant = getattr(cfg, "DYNAMICS_TENANT_ID", "")
    client_id = getattr(cfg, "DYNAMICS_CLIENT_ID", "")
    secret = getattr(cfg, "DYNAMICS_CLIENT_SECRET", "")
    if not all((tenant, client_id, secret, base_url)):
        raise DegradedMode("Dynamics OData not configured (DYNAMICS_* env vars).")
    resp = await _dynamics_request(
        client,
        "POST",
        f"https://{_IDENTITY_HOST}/{tenant}/oauth2/v2.0/token",
        data={
            "client_id": client_id,
            "client_secret": secret,
            "scope": f"{base_url}/.default",
            "grant_type": "client_credentials",
        },
    )
    if resp.status_code != 200:
        raise DegradedMode(
            f"Dynamics token endpoint returned {resp.status_code}.",
            details={"body": resp.text[:300]},
        )
    return str(resp.json()["access_token"])


async def _iter_odata(entity_query: str, *, page_size: int) -> AsyncIterator[dict]:
    """Shared pager: auth once, follow @odata.nextLink until exhausted,
    yield raw entity dicts. DegradedMode on any transport/HTTP failure."""
    cfg = get_settings()
    base_url = getattr(cfg, "DYNAMICS_BASE_URL", "")
    async with httpx.AsyncClient(timeout=30.0) as client:
        token = await _access_token(client, base_url=base_url)
        url = f"{base_url}/api/data/v9.2/{entity_query}&$top={page_size}"
        while url:
            try:
                resp = await _dynamics_request(
                    client,
                    "GET",
                    url,
                    headers={
                        "Authorization": f"Bearer {token}",
                        "OData-MaxVersion": "4.0",
                        "OData-Version": "4.0",
                        "Accept": "application/json",
                        "Prefer": f"odata.maxpagesize={page_size}",
                    },
                )
            except httpx.HTTPError as exc:
                raise DegradedMode(f"Dynamics OData GET failed: {exc}") from exc
            if resp.status_code != 200:
                raise DegradedMode(
                    f"Dynamics OData returned {resp.status_code}.",
                    details={"body": resp.text[:300]},
                )
            payload = resp.json()
            for r in payload.get("value", []):
                yield r
            url = payload.get("@odata.nextLink")  # auto-paginate


async def iter_accounts(*, page_size: int = 500) -> AsyncIterator[DynamicsAccountRow]:
    """Page through every Dynamics `accounts` entity for the configured org.

    Yields `DynamicsAccountRow`. Caller routes each row through the existing
    `DynamicsMigrationService` dedup + create path so audit/tenancy
    invariants are preserved.

    Mock mode yields a small deterministic set so tests can exercise the
    full pipeline.
    """
    cfg = get_settings()
    if getattr(cfg, "DYNAMICS_DEV_MOCK", True):
        async for row in _mock_iter_accounts():
            yield row
        return

    query = (
        "accounts"
        "?$select=accountid,name,websiteurl,address1_country,"
        "industrycode,revenue,createdon"
    )
    async for r in _iter_odata(query, page_size=page_size):
        yield DynamicsAccountRow(
            accountid=r["accountid"],
            name=r.get("name", ""),
            websiteurl=r.get("websiteurl"),
            address1_country=r.get("address1_country"),
            industrycode=r.get("industrycode"),
            revenue=r.get("revenue"),
            createdon=r.get("createdon"),
        )


async def iter_contacts(*, page_size: int = 500) -> AsyncIterator[DynamicsContactRow]:
    """Page through Dynamics `contacts`, expanding the parent account's name
    so the ingester can link each contact to an already-imported account."""
    cfg = get_settings()
    if getattr(cfg, "DYNAMICS_DEV_MOCK", True):
        async for row in _mock_iter_contacts():
            yield row
        return

    query = (
        "contacts"
        "?$select=contactid,firstname,lastname,emailaddress1,"
        "telephone1,jobtitle,createdon"
        "&$expand=parentcustomerid_account($select=name)"
    )
    async for r in _iter_odata(query, page_size=page_size):
        parent = r.get("parentcustomerid_account") or {}
        yield DynamicsContactRow(
            contactid=r["contactid"],
            firstname=r.get("firstname"),
            lastname=r.get("lastname"),
            emailaddress1=r.get("emailaddress1"),
            telephone1=r.get("telephone1"),
            jobtitle=r.get("jobtitle"),
            account_name=parent.get("name"),
        )


async def iter_leads(*, page_size: int = 500) -> AsyncIterator[DynamicsLeadRow]:
    """Page through OPEN Dynamics `leads` (statecode eq 0 — see
    DynamicsLeadRow for why closed leads are excluded)."""
    cfg = get_settings()
    if getattr(cfg, "DYNAMICS_DEV_MOCK", True):
        async for row in _mock_iter_leads():
            yield row
        return

    query = (
        "leads"
        "?$select=leadid,createdon,subject,firstname,lastname,companyname,"
        "emailaddress1,telephone1,jobtitle"
        "&$filter=statecode eq 0"
    )
    async for r in _iter_odata(query, page_size=page_size):
        yield DynamicsLeadRow(
            leadid=r["leadid"],
            createdon=r.get("createdon"),
            subject=r.get("subject"),
            firstname=r.get("firstname"),
            lastname=r.get("lastname"),
            companyname=r.get("companyname"),
            emailaddress1=r.get("emailaddress1"),
            telephone1=r.get("telephone1"),
            jobtitle=r.get("jobtitle"),
        )


async def iter_opportunities(
    *, page_size: int = 500
) -> AsyncIterator[DynamicsOpportunityRow]:
    """Page through Dynamics `opportunities`, expanding the parent account
    name and the transaction currency's ISO code."""
    cfg = get_settings()
    if getattr(cfg, "DYNAMICS_DEV_MOCK", True):
        async for row in _mock_iter_opportunities():
            yield row
        return

    query = (
        "opportunities"
        "?$select=opportunityid,createdon,name,estimatedvalue,closeprobability,"
        "estimatedclosedate,actualclosedate,statecode,salesstage"
        "&$expand=parentaccountid($select=name),"
        "transactioncurrencyid($select=isocurrencycode)"
    )
    async for r in _iter_odata(query, page_size=page_size):
        parent = r.get("parentaccountid") or {}
        currency = r.get("transactioncurrencyid") or {}
        yield DynamicsOpportunityRow(
            opportunityid=r["opportunityid"],
            createdon=r.get("createdon"),
            name=r.get("name", ""),
            account_name=parent.get("name"),
            estimatedvalue=r.get("estimatedvalue"),
            closeprobability=r.get("closeprobability"),
            estimatedclosedate=r.get("estimatedclosedate"),
            actualclosedate=r.get("actualclosedate"),
            statecode=r.get("statecode"),
            salesstage=r.get("salesstage"),
            currency=currency.get("isocurrencycode"),
        )


async def _mock_iter_accounts() -> AsyncIterator[DynamicsAccountRow]:
    """Deterministic synthetic rows for DYNAMICS_DEV_MOCK=True."""
    sample = [
        DynamicsAccountRow(
            accountid="00000000-0000-0000-0000-000000000001",
            name="Acme Pvt Ltd",
            websiteurl="https://acme.example",
            address1_country="US",
            industrycode=33,
            revenue=12000000.0,
        ),
        DynamicsAccountRow(
            accountid="00000000-0000-0000-0000-000000000002",
            name="Globex Industries",
            websiteurl="https://globex.example",
            address1_country="AU",
            industrycode=33,
            revenue=5000000.0,
        ),
    ]
    for row in sample:
        await asyncio.sleep(0)  # cooperate with the event loop
        yield row


async def _mock_iter_contacts() -> AsyncIterator[DynamicsContactRow]:
    """Two contacts parented to the mock accounts + one orphan whose account
    is unknown to the StaffMind (exercises the honest-error path)."""
    sample = [
        DynamicsContactRow(
            contactid="10000000-0000-0000-0000-000000000001",
            firstname="Jane",
            lastname="Doe",
            emailaddress1="jane.doe@acme.example",
            telephone1="+1 555 0100",
            jobtitle="VP Engineering",
            account_name="Acme Pvt Ltd",
        ),
        DynamicsContactRow(
            contactid="10000000-0000-0000-0000-000000000002",
            firstname="John",
            lastname="Roe",
            emailaddress1="john.roe@globex.example",
            telephone1=None,
            jobtitle="Procurement Lead",
            account_name="Globex Industries",
        ),
        DynamicsContactRow(
            contactid="10000000-0000-0000-0000-000000000003",
            firstname="Ora",
            lastname="Phan",
            emailaddress1="ora.phan@unknown.example",
            telephone1=None,
            jobtitle=None,
            account_name="Unknown Holdings",  # not in StaffMind → honest error
        ),
    ]
    for row in sample:
        await asyncio.sleep(0)
        yield row


async def _mock_iter_leads() -> AsyncIterator[DynamicsLeadRow]:
    """One lead whose company matches a mock account (existing-account
    branch), one net-new company, one with nothing derivable (honest error)."""
    sample = [
        DynamicsLeadRow(
            createdon="2024-03-11T09:15:00Z",
            leadid="30000000-0000-0000-0000-000000000001",
            subject="Acme managed services expansion",
            firstname="Priya",
            lastname="Nair",
            companyname="Acme Pvt Ltd",  # matches mock account → existing branch
            emailaddress1="priya.nair@acme.example",
            telephone1="+1 555 0101",
            jobtitle="IT Director",
        ),
        DynamicsLeadRow(
            createdon="2024-03-11T09:15:00Z",
            leadid="30000000-0000-0000-0000-000000000002",
            subject=None,  # subject derived from company
            firstname="Tony",
            lastname="Stark",
            companyname="Stark Metals",  # not in StaffMind → net-new branch
            emailaddress1="tony@starkmetals.example",
            telephone1=None,
            jobtitle="CEO",
        ),
        DynamicsLeadRow(
            createdon="2024-03-11T09:15:00Z",
            leadid="30000000-0000-0000-0000-000000000003",
            subject=None,
            firstname=None,
            lastname=None,
            companyname=None,  # nothing to anchor or derive → honest error
            emailaddress1=None,
            telephone1=None,
            jobtitle=None,
        ),
    ]
    for row in sample:
        await asyncio.sleep(0)
        yield row


async def _mock_iter_opportunities() -> AsyncIterator[DynamicsOpportunityRow]:
    """One open deal, one historical won deal, one orphan (unknown account)."""
    sample = [
        DynamicsOpportunityRow(
            createdon="2023-11-02T14:40:00Z",
            opportunityid="20000000-0000-0000-0000-000000000001",
            name="Acme Cloud Migration",
            account_name="Acme Pvt Ltd",
            estimatedvalue=250000.0,
            closeprobability=40,
            estimatedclosedate="2026-09-30",
            actualclosedate=None,
            statecode=0,   # open
            salesstage=1,  # Develop
            currency="USD",
        ),
        DynamicsOpportunityRow(
            createdon="2023-11-02T14:40:00Z",
            opportunityid="20000000-0000-0000-0000-000000000002",
            name="Globex Platform Build",
            account_name="Globex Industries",
            estimatedvalue=500000.0,
            closeprobability=100,
            estimatedclosedate="2026-05-01",
            actualclosedate="2026-05-15",
            statecode=1,   # won
            salesstage=3,  # Close
            currency="USD",
        ),
        DynamicsOpportunityRow(
            createdon="2023-11-02T14:40:00Z",
            opportunityid="20000000-0000-0000-0000-000000000003",
            name="Orphan Deal",
            account_name="Unknown Holdings",  # not in StaffMind → honest error
            estimatedvalue=1000.0,
            closeprobability=10,
            estimatedclosedate=None,
            actualclosedate=None,
            statecode=0,
            salesstage=0,
            currency="USD",
        ),
    ]
    for row in sample:
        await asyncio.sleep(0)
        yield row
