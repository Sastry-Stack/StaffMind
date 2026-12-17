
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


_IDENTITY_HOST = "login.microsoftonline.com"


class DynamicsWriteAttempted(RuntimeError):
    pass


def _assert_read_only(method: str, url: str) -> None:
    if method.upper() == "GET":
        return
    if (urlsplit(url).hostname or "").lower() == _IDENTITY_HOST:
        return
    raise DynamicsWriteAttempted(
        f"Dynamics 365 is READ-ONLY from this application: refused {method.upper()} "
        f"to {url.split('?', 1)[0]}. Import data into the CRM instead — nothing "
        "is ever written back to Dynamics."
    )


async def _dynamics_request(
    client: httpx.AsyncClient, method: str, url: str, **kwargs
) -> httpx.Response:
    _assert_read_only(method, url)
    return await client.request(method, url, **kwargs)


@dataclass(frozen=True, slots=True)
class DynamicsAccountRow:
    accountid: str
    name: str
    websiteurl: str | None
    address1_country: str | None
    industrycode: int | None
    revenue: float | None
    createdon: str | None = None


@dataclass(frozen=True, slots=True)
class DynamicsContactRow:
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

    delegated = (getattr(cfg, "DYNAMICS_ACCESS_TOKEN", "") or "").strip()
    if delegated:
        if not base_url:
            raise DegradedMode(
                "DYNAMICS_ACCESS_TOKEN is set but DYNAMICS_BASE_URL is empty — "
                "a token is useless without the environment it belongs to."
            )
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
            url = payload.get("@odata.nextLink")


async def iter_accounts(*, page_size: int = 500) -> AsyncIterator[DynamicsAccountRow]:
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
        await asyncio.sleep(0)
        yield row


async def _mock_iter_contacts() -> AsyncIterator[DynamicsContactRow]:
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
            account_name="Unknown Holdings",
        ),
    ]
    for row in sample:
        await asyncio.sleep(0)
        yield row


async def _mock_iter_leads() -> AsyncIterator[DynamicsLeadRow]:
    sample = [
        DynamicsLeadRow(
            createdon="2024-03-11T09:15:00Z",
            leadid="30000000-0000-0000-0000-000000000001",
            subject="Acme managed services expansion",
            firstname="Priya",
            lastname="Nair",
            companyname="Acme Pvt Ltd",
            emailaddress1="priya.nair@acme.example",
            telephone1="+1 555 0101",
            jobtitle="IT Director",
        ),
        DynamicsLeadRow(
            createdon="2024-03-11T09:15:00Z",
            leadid="30000000-0000-0000-0000-000000000002",
            subject=None,
            firstname="Tony",
            lastname="Stark",
            companyname="Stark Metals",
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
            companyname=None,
            emailaddress1=None,
            telephone1=None,
            jobtitle=None,
        ),
    ]
    for row in sample:
        await asyncio.sleep(0)
        yield row


async def _mock_iter_opportunities() -> AsyncIterator[DynamicsOpportunityRow]:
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
            statecode=0,
            salesstage=1,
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
            statecode=1,
            salesstage=3,
            currency="USD",
        ),
        DynamicsOpportunityRow(
            createdon="2023-11-02T14:40:00Z",
            opportunityid="20000000-0000-0000-0000-000000000003",
            name="Orphan Deal",
            account_name="Unknown Holdings",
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
