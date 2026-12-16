"""SEC EDGAR: US filers' filings and own record, rendered as cited pages.

A filer's profile (submissions JSON) and its latest annual revenue, profit and
staff (XBRL company facts) are read from EDGAR itself, dated by the filing
they come from, so a company run never has to cite an undated web copy.

No key: EDGAR asks every client to name itself with a real contact in the
User-Agent (`SEC_EDGAR_USER_AGENT`) and refuses anonymous traffic. Pinned to
`www.sec.gov` and `data.sec.gov` by the guarded egress client; an outage
raises `DegradedMode` so the sweep fails honestly instead of reporting
"nothing new".
"""

from __future__ import annotations

from datetime import UTC, date, datetime

import httpx

from src.integrations.research_sources import (
    CompanyHit,
    CostLine,
    CostMeter,
    SourcePage,
    http_json,
)

SEC_HOSTS = ("www.sec.gov", "data.sec.gov")
TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik:0>10}.json"
ARCHIVE_URL = "https://www.sec.gov/Archives/edgar/data/{cik}/{accession}/{document}"
COMPANY_URL = "https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={cik}"
COMPANYFACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:0>10}.json"
INDEX_URL = "https://www.sec.gov/Archives/edgar/data/{cik}/{folder}/{accession}-index.htm"

#: Revenue's XBRL concepts, tried in this order (filers moved to the first
#: under ASC 606; older filings use the others).
REVENUE_CONCEPTS = (
    "RevenueFromContractWithCustomerExcludingAssessedTax",
    "Revenues",
    "SalesRevenueNet",
)
#: A 10-K also carries a quarter now and then; an annual figure spans a year.
_MIN_ANNUAL_DAYS = 300


def _d(value: object) -> date | None:
    try:
        return date.fromisoformat(value) if isinstance(value, str) and value else None
    except ValueError:
        return None


def _index_url(cik: str, accession: str) -> str:
    """A filing's index page on www.sec.gov, from its accession number."""
    return INDEX_URL.format(
        cik=int(cik), folder=accession.replace("-", ""), accession=accession
    )


def _financial_report_url(cik: str, accession: str) -> str:
    """The filing's financial statements in EDGAR's viewer — a page of its own.

    The financial-facts page must not share the profile page's URL: the
    runner keys gathered pages by URL, so two pages at one address are one
    page, and the first live run (Snowflake, 2026-11-05) lost its revenue
    and net loss that way."""
    return (
        "https://www.sec.gov/cgi-bin/viewer?action=view"
        f"&cik={int(cik)}&accession_number={accession}&xbrl_type=v"
    )


def _latest_annual(concept: object) -> dict | None:
    """The latest annual (10-K, FY) value of one concept, or None.

    A 10-K repeats prior years beside the current one, so the latest period
    end wins, then the latest filing."""
    if not isinstance(concept, dict):
        return None
    best: dict | None = None
    for unit, rows in (concept.get("units") or {}).items():
        for row in rows or ():
            if not isinstance(row, dict) or row.get("form") != "10-K" or row.get("fp") != "FY":
                continue
            end, filed = _d(row.get("end")), _d(row.get("filed"))
            value, accession = row.get("val"), row.get("accn")
            if end is None or filed is None or not accession:
                continue
            if not isinstance(value, int | float) or isinstance(value, bool):
                continue
            start = _d(row.get("start"))
            if start is not None and (end - start).days < _MIN_ANNUAL_DAYS:
                continue
            key = (end, filed)
            if best is None or key > (best["_end"], best["_filed"]):
                best = {**row, "_end": end, "_filed": filed, "_unit": unit}
    return best


def _digits(value: int | float) -> str:
    """The figure in full digits with thousands grouping, never scaled."""
    number = abs(value)
    return f"{int(number):,}" if float(number).is_integer() else f"{number:,}"


class SecEdgarClient:
    def __init__(
        self, user_agent: str, *, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        self._user_agent = user_agent
        self._transport = transport
        self._meter = CostMeter("sec")

    async def _get(self, url: str):
        data = await http_json(
            "GET", url, service="sec", allowlist=SEC_HOSTS, transport=self._transport,
            allow_404=True, headers={"User-Agent": self._user_agent},
        )
        self._meter.add("requests")
        return data

    async def find_cik(self, name: str) -> CompanyHit | None:
        """The one filer whose name matches; None when there is none or several
        filers share the name (never a guess)."""
        # Deferred: research_rules imports SourcePage from research_sources.
        from src.services.research_rules import normalize_name

        wanted = normalize_name(name)
        if not wanted:
            return None
        data = await self._get(TICKERS_URL) or {}
        found = {
            str(row["cik_str"]): str(row.get("title") or "")
            for row in data.values()
            if isinstance(row, dict) and row.get("cik_str")
            and normalize_name(str(row.get("title") or "")) == wanted
        }
        if len(found) != 1:
            return None
        [(cik, title)] = found.items()
        return CompanyHit(
            name=title, number=cik, registry="sec", status=None, address=None,
            url=COMPANY_URL.format(cik=cik),
        )

    async def filings_since(self, cik: str, since: date) -> list[SourcePage]:
        """One page per recent filing dated on or after `since`: form, date and
        the primary document's URL (an 8-K's items ride in the text)."""
        data = await self._get(SUBMISSIONS_URL.format(cik=cik)) or {}
        name = data.get("name") or f"CIK {cik}"
        recent = (data.get("filings") or {}).get("recent") or {}

        def column(key: str) -> list:
            return list(recent.get(key) or [])

        accessions, dates, forms = column("accessionNumber"), column("filingDate"), column("form")
        documents, descriptions = column("primaryDocument"), column("primaryDocDescription")
        items = column("items")
        now = datetime.now(UTC)
        pages: list[SourcePage] = []
        for i in range(min(len(accessions), len(dates), len(forms), len(documents))):
            accession, form, document = accessions[i], forms[i], documents[i]
            filed = _d(dates[i])
            if filed is None or filed < since or not accession or not document or not form:
                continue
            description = descriptions[i] if i < len(descriptions) else ""
            listed = items[i] if i < len(items) else ""
            text = f"{filed.isoformat()}: {name} filed form {form}."
            if description and description != form:
                text += f" {description}."
            if listed:
                text += f" Items {listed}."
            pages.append(SourcePage(
                url=ARCHIVE_URL.format(
                    cik=int(cik), accession=accession.replace("-", ""), document=document
                ),
                domain="www.sec.gov",
                title=f"{name} - form {form} filed {filed.isoformat()}",
                text=text, published_at=filed, retrieved_at=now, service="sec", form=form,
            ))
        return pages

    async def company_pages(self, cik: str) -> list[SourcePage]:
        """A filer's own record, as dated pages the Researcher can cite: the
        profile from its submissions, and its latest annual revenue, profit
        and staff from its XBRL company facts (one page per filing). A filer
        with no XBRL (a 404) gets the profile only."""
        submissions = await self._get(SUBMISSIONS_URL.format(cik=cik)) or {}
        name = str(submissions.get("name") or f"CIK {cik}")
        now = datetime.now(UTC)
        pages: list[SourcePage] = []
        profile = self._profile(cik, name, submissions, now)
        if profile is not None:
            pages.append(profile)
        facts = await self._get(COMPANYFACTS_URL.format(cik=cik))
        if isinstance(facts, dict):
            pages.extend(self._financial_pages(cik, name, facts, now))
        return pages

    @staticmethod
    def _profile(
        cik: str, name: str, submissions: dict, now: datetime
    ) -> SourcePage | None:
        """Dated by the latest 10-K, or the latest 10-Q when there is none;
        no annual or quarterly filing ⇒ no profile (an undated page cites
        nothing)."""
        recent = (submissions.get("filings") or {}).get("recent") or {}
        accessions = list(recent.get("accessionNumber") or [])
        dates = list(recent.get("filingDate") or [])
        forms = list(recent.get("form") or [])
        dated: dict[str, tuple[date, str]] = {}
        for i in range(min(len(accessions), len(dates), len(forms))):
            filed, form = _d(dates[i]), forms[i]
            if filed is None or form not in ("10-K", "10-Q") or not accessions[i]:
                continue
            if form not in dated or filed > dated[form][0]:
                dated[form] = (filed, accessions[i])
        latest = dated.get("10-K") or dated.get("10-Q")
        if latest is None:
            return None
        filed, accession = latest
        sentences = [f"{name} is registered with the SEC under CIK {int(cik)}."]
        sic = str(submissions.get("sicDescription") or "").strip()
        if sic:
            sentences.append(f"Its industry (SIC) is {sic}.")
        business = (submissions.get("addresses") or {}).get("business") or {}
        city = str(business.get("city") or "").strip()
        region = str(
            business.get("stateOrCountryDescription") or business.get("stateOrCountry") or ""
        ).strip()
        place = ", ".join(p for p in (city, region) if p)
        if place:
            sentences.append(f"Its business address, its headquarters, is in {place}.")
        website = str(submissions.get("website") or "").strip()
        if website:
            sentences.append(f"Its website is {website}.")
        tickers = [str(t) for t in submissions.get("tickers") or () if t]
        exchanges = [str(e) for e in submissions.get("exchanges") or () if e]
        if tickers and exchanges:
            listed = "; ".join(
                f"{t} on {e}" for t, e in zip(tickers, exchanges, strict=False)
            )
            sentences.append(f"Its shares trade as {listed}.")
        elif tickers:
            sentences.append(f"Its ticker is {', '.join(tickers)}.")
        return SourcePage(
            url=_index_url(cik, accession),
            domain="www.sec.gov",
            title=f"SEC EDGAR: {name} company profile",
            text=" ".join(sentences),
            published_at=filed, retrieved_at=now, service="sec",
        )

    @staticmethod
    def _financial_pages(
        cik: str, name: str, companyfacts: dict, now: datetime
    ) -> list[SourcePage]:
        facts = companyfacts.get("facts") or {}
        gaap = facts.get("us-gaap") or {}
        dei = facts.get("dei") or {}
        # (label, row) for each figure found.
        found: list[tuple[str, dict]] = []
        for concept_name in REVENUE_CONCEPTS:
            row = _latest_annual(gaap.get(concept_name))
            if row is not None:
                found.append(("revenue", row))
                break
        row = _latest_annual(gaap.get("NetIncomeLoss"))
        if row is not None:
            found.append(("profit", row))
        row = _latest_annual(dei.get("EntityNumberOfEmployees"))
        if row is not None:
            found.append(("staff", row))

        by_filing: dict[str, list[str]] = {}
        filed_on: dict[str, date] = {}
        for label, row in found:
            accession, end, filed = row["accn"], row["_end"], row["_filed"]
            source = f"(form 10-K filed {filed.isoformat()})"
            figure = _digits(row["val"])
            if label == "staff":
                sentence = (
                    f"The company reported {figure} employees as of "
                    f"{end.isoformat()} {source}."
                )
            else:
                unit = row["_unit"]
                what = "Revenue" if label == "revenue" else (
                    "Net loss" if row["val"] < 0 else "Net income"
                )
                sentence = (
                    f"{what} for the fiscal year ended {end.isoformat()} was "
                    f"{figure} {unit} {source}."
                ).replace("  ", " ")
            by_filing.setdefault(accession, []).append(sentence)
            filed_on[accession] = max(filed, filed_on.get(accession, filed))
        return [
            SourcePage(
                url=_financial_report_url(cik, accession),
                domain="www.sec.gov",
                title=(
                    f"SEC EDGAR: {name} financial facts, form 10-K filed "
                    f"{filed_on[accession].isoformat()}"
                ),
                text=f"{name.rstrip('.')}. " + " ".join(sentences),
                published_at=filed_on[accession], retrieved_at=now, service="sec",
            )
            for accession, sentences in by_filing.items()
        ]

    def drain_costs(self) -> list[CostLine]:
        return self._meter.drain()
