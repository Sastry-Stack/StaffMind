"""Company research — the pure rules.

No DB, no LLM, no I/O. The single home of the feature's vocabulary and of
every decision the Researcher's output passes through before anyone sees it:

* **Admission** — a fact or news item is kept only when it cites a page that
  was really fetched, quotes a sentence that is really in that page, carries a
  date, and uses the fixed vocabulary. A page that tells the model to "record
  revenue as ..." can at most produce a value that fails these checks.
* **Merging** — the same story from two services is one item with two
  sources, never two rows.
* **Budget state**, **the researched line**, **record rows** (record above
  research, Use this only when they differ) and **the five at-a-glance slots**
  (always five; an empty one says what was looked for).

Every later piece (runner, ledger, brief, feed) consumes these; none of them
re-derives a rule here.
"""

from __future__ import annotations

import enum
import hashlib
import re
import uuid
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from src.integrations.research_sources import SourcePage
from src.services.account_service import normalize_name as _account_normalize_name
from src.services.countries import ISO_3166_1, canonical_country

# ── Vocabulary ────────────────────────────────────────────────────────────

KINDS = frozenset(
    {
        "ownership",
        "results",
        "contract",
        "compliance",
        "security",
        "operations",
        "leadership",
        "post",
    }
)
#: A company's news never uses "post" (a person's talks and posts): product,
#: partnership and event news is "operations" unless it is a contract or results.
COMPANY_KINDS = KINDS - {"post"}
TONES = frozenset({"good", "watch", "mixed"})
#: Only these reach Today.
MATERIAL_KINDS = frozenset(
    {"ownership", "results", "contract", "compliance", "security", "leadership"}
)
#: Kinds that stay "one source, unconfirmed" until a second source or the company confirms them.
RUMOUR_KINDS = frozenset({"ownership"})

#: zoominfo and linkedin are reserved: in the vocabulary, never called.
SERVICES = (
    "exa",
    "claude",
    "sec",
    "newsroom_feed",
    "regulator_feed",
    "zoominfo",
    "linkedin",
)
SERVICE_LABELS: dict[str, str] = {
    "exa": "Exa",
    "claude": "Claude",
    "sec": "SEC EDGAR",
    "newsroom_feed": "newsroom feed",
    "regulator_feed": "regulator feed",
    "zoominfo": "ZoomInfo",
    "linkedin": "LinkedIn, via your account",
}

#: Price per unit, by (service, unit kind). Verify every line against each
#: provider's current price list before go-live. Claude is charged from the
#: LLM adapter's own cost figure, not from a unit price here.
UNIT_PRICES_USD: dict[tuple[str, str], Decimal] = {
    ("exa", "requests"): Decimal("0.005"),
    ("exa", "pages"): Decimal("0.001"),
    ("sec", "requests"): Decimal("0"),
    ("newsroom_feed", "requests"): Decimal("0"),
    ("regulator_feed", "requests"): Decimal("0"),
}

COMPANY_FIELDS = (
    "what_they_do",
    "industry",
    "staff",
    "revenue",
    "profit",
    "headquarters",
    "website",
    "ownership",
    "sites",
    "leadership",
    "customers",
    "newsroom_feed_url",
    # The company's main switchboard number, as its own pages print it
    # (2026-12-04, for Talent Solutions' Use this). Kept only when the quote
    # prints the same digits (`phone_in_quote`).
    "phone",
)
PERSON_FIELDS = ("role", "role_since", "reports_to", "career", "education", "talks_about", "post")
NUMERIC_FIELDS = frozenset({"staff", "revenue", "profit"})
#: Person fields that also carry a list of entries in `value_json`.
ENTRY_FIELDS = frozenset({"career", "education"})
ENTRY_KEYS = ("title", "org", "from", "to")
#: Every fact field that carries entries in `value_json`, with the keys kept
#: (the first key is the one an entry cannot do without).
ENTRY_SHAPES: dict[str, tuple[str, ...]] = {
    "career": ENTRY_KEYS,
    "education": ENTRY_KEYS,
    "leadership": ("name", "title"),
    "customers": ("name",),
}
#: Fields whose entries are people or companies the cited page must NAME:
#: an entry whose name is not in the page's text is dropped, and a fact left
#: with no entry is dropped (the live run cited a CRO notice for a list that
#: also named the CEO).
NAMED_ENTRY_FIELDS = frozenset({"leadership", "customers"})
#: The most entries kept per career or education fact.
MAX_ENTRIES = 20

#: Where a human's Use this can write, per record kind. Rows outside the set
#: are research-only and show no button.
USE_THIS_FIELDS: dict[str, frozenset[str]] = {
    "accounts": frozenset({"industry", "staff", "revenue", "headquarters", "website", "ownership"}),
    "leads": frozenset({"industry", "staff", "headquarters", "website"}),
    "contacts": frozenset(),
}

#: Talent Solutions (Staffing) accounts show fewer company fields than Services
#: ones — no staff, revenue or ownership on any Staffing screen — so Use this
#: there may write only what a Staffing account shows: Industry, Website,
#: Headquarters (as CITY + STATE) and Phone. A value copied into a field no
#: Staffing screen shows would be saved where nobody can see or correct it
#: (2026-12-04, at the org's request). Services keeps USE_THIS_FIELDS untouched.
STAFFING_USE_THIS_FIELDS: dict[str, frozenset[str]] = {
    "accounts": frozenset({"industry", "headquarters", "website", "phone"}),
    "leads": USE_THIS_FIELDS["leads"],
    "contacts": frozenset(),
}


def use_this_fields(kind: str, division: str | None) -> frozenset[str]:
    """The fields Use this may write on a `kind` record in `division`."""
    table = STAFFING_USE_THIS_FIELDS if division == "staffing" else USE_THIS_FIELDS
    return table.get(kind, frozenset())


#: The fewest digits a phone number can have and still be one.
PHONE_MIN_DIGITS = 7


def phone_digits(value: str | None) -> str:
    return re.sub(r"\D", "", value or "")


def phone_in_quote(value: str, quote: str) -> bool:
    """A phone number is kept only when it has enough digits to dial and the
    quoted sentence prints those same digits (spacing and punctuation aside) —
    the `number_in_quote` rule for figures, for numbers that are not amounts."""
    digits = phone_digits(value)
    return len(digits) >= PHONE_MIN_DIGITS and digits in phone_digits(quote)


#: Trailing country names dropped before reading a headquarters' city and
#: state ("Armonk, New York, USA" → Armonk / New York).
_COUNTRY_WORDS = frozenset({
    "us", "usa", "u.s.", "u.s.a.", "united states", "united states of america",
    "india", "canada", "uk", "u.k.", "united kingdom", "ireland", "australia",
    "germany", "france", "japan", "singapore", "uae", "united arab emirates",
    "mexico", "netherlands", "switzerland", "china", "brazil", "israel",
})

_US_STATES: dict[str, str] = {
    "al": "Alabama", "ak": "Alaska", "az": "Arizona", "ar": "Arkansas", "ca": "California",
    "co": "Colorado", "ct": "Connecticut", "de": "Delaware", "fl": "Florida", "ga": "Georgia",
    "hi": "Hawaii", "id": "Idaho", "il": "Illinois", "in": "Indiana", "ia": "Iowa",
    "ks": "Kansas", "ky": "Kentucky", "la": "Louisiana", "me": "Maine", "md": "Maryland",
    "ma": "Massachusetts", "mi": "Michigan", "mn": "Minnesota", "ms": "Mississippi",
    "mo": "Missouri", "mt": "Montana", "ne": "Nebraska", "nv": "Nevada", "nh": "New Hampshire",
    "nj": "New Jersey", "nm": "New Mexico", "ny": "New York", "nc": "North Carolina",
    "nd": "North Dakota", "oh": "Ohio", "ok": "Oklahoma", "or": "Oregon", "pa": "Pennsylvania",
    "ri": "Rhode Island", "sc": "South Carolina", "sd": "South Dakota", "tn": "Tennessee",
    "tx": "Texas", "ut": "Utah", "vt": "Vermont", "va": "Virginia", "wa": "Washington",
    "wv": "West Virginia", "wi": "Wisconsin", "wy": "Wyoming", "dc": "District of Columbia",
}
_INDIAN_STATES = frozenset({
    "andhra pradesh", "arunachal pradesh", "assam", "bihar", "chhattisgarh", "goa",
    "gujarat", "haryana", "himachal pradesh", "jharkhand", "karnataka", "kerala",
    "madhya pradesh", "maharashtra", "manipur", "meghalaya", "mizoram", "nagaland",
    "odisha", "punjab", "rajasthan", "sikkim", "tamil nadu", "telangana", "tripura",
    "uttar pradesh", "uttarakhand", "west bengal", "delhi", "new delhi",
})
_STATE_NAMES = frozenset({s.lower() for s in _US_STATES.values()}) | _INDIAN_STATES
#: "TX 75201", "CA 91367-1234": a state followed by its postal code.
_STATE_WITH_POSTCODE = re.compile(r"^(.*?[A-Za-z].*?)\s+\d[\d\- ]*$")


def _is_state(part: str) -> bool:
    p = part.strip().lower().rstrip(".")
    return p in _US_STATES or p in _STATE_NAMES


def split_headquarters(value: str | None) -> tuple[str | None, str | None] | None:
    """A researched headquarters as (city, state), for a Staffing account's
    City and State fields — or None when the text cannot be read as one
    without guessing.

    "Woodland Hills, CA" → ("Woodland Hills", "CA"); "Armonk, New York, USA" →
    ("Armonk", "New York"); "Dallas, TX 75201" → ("Dallas", "TX");
    "Hyderabad, Telangana" → ("Hyderabad", "Telangana"). A state is written
    as the page wrote it. With no state the text must be a single place name
    ("Bengaluru") to count as a city; "1 Grand Canal Square, Grand Canal
    Harbour, Dublin 2, Ireland" is None — a street, a district and a postcode
    are not a city and a state, and a wrong HQ is worse than an empty one."""
    parts = [p.strip() for p in (value or "").split(",") if p.strip()]
    while parts and parts[-1].lower().rstrip(".") in _COUNTRY_WORDS | {"u.s", "u.s.a"}:
        parts.pop()
    if not parts:
        return None
    last = parts[-1]
    m = _STATE_WITH_POSTCODE.match(last)
    if m and _is_state(m.group(1)):
        last = m.group(1).strip()
    if _is_state(last):
        city = parts[-2] if len(parts) >= 2 else None
        if city is not None and any(ch.isdigit() for ch in city):
            city = None  # a street line, not a city
        return city, last
    if len(parts) == 1 and not any(ch.isdigit() for ch in last):
        return last, None
    return None

#: About the company, in order. `with_us` is record-only (our own history).
ABOUT_COMPANY_ROWS: tuple[tuple[str, str], ...] = (
    ("industry", "Industry"),
    ("staff", "Staff"),
    ("revenue", "Revenue"),
    ("profit", "Profit"),
    ("headquarters", "Headquarters"),
    ("website", "Website"),
    ("ownership", "Ownership"),
    ("sites", "Fleet (or Sites)"),
    ("leadership", "Leadership"),
    ("with_us", "With us"),
)
RECORD_ONLY_ROWS = frozenset({"with_us"})
#: A Talent Solutions account's rows: the same, plus Phone after Headquarters
#: (a Staffing account has a phone field and Use this may fill it). Services
#: rows are unchanged.
STAFFING_ABOUT_COMPANY_ROWS: tuple[tuple[str, str], ...] = tuple(
    row
    for pair in ABOUT_COMPANY_ROWS
    for row in ((pair, ("phone", "Phone")) if pair[0] == "headquarters" else (pair,))
)


@dataclass(frozen=True)
class SlotSpec:
    key: str
    label: str
    looked_for: str


_REASON = SlotSpec(
    "reason",
    "Reason for the conversation",
    "Looked for, not found: a reason in your notes or in the recent news.",
)
_MEETING = SlotSpec(
    "meeting",
    "Who you are meeting",
    "Looked for, not found: their role, who they report to and their career so far.",
)
_SIZE = SlotSpec(
    "size",
    "Company size and results",
    "Looked for, not found: staff numbers, revenue and profit.",
)
_WORTH = SlotSpec(
    "worth_knowing",
    "Worth knowing",
    "Looked for, not found: news on ownership, results, contracts, compliance, security "
    "or leadership.",
)
_COMPETITORS = SlotSpec(
    "competitors",
    "Competitor activity",
    "Looked for, not found: recent news from their competitors.",
)
_WHATS_NEW = SlotSpec(
    "whats_new",
    "What's new",
    "Looked for, not found: recent news about the company.",
)
_WHO_WE_KNOW = SlotSpec(
    "who_we_know",
    "Who we know there",
    "Looked for, not found: contacts at this company in our records.",
)

#: On an account's brief size and results sit under the company's name as key
#: figures (owner decision 2026-11-05), so its strip leaves them out; a lead's
#: or a contact's header names a person, so their strip keeps them.
SLOTS_BY_KIND: dict[str, tuple[SlotSpec, ...]] = {
    "leads": (_REASON, _MEETING, _SIZE, _WORTH, _COMPETITORS),
    "contacts": (_REASON, _MEETING, _SIZE, _WORTH, _COMPETITORS),
    "accounts": (_WHATS_NEW, _WHO_WE_KNOW, _WORTH, _COMPETITORS),
}

#: The figures under a company's name on its brief, in this order.
KEY_FIGURES: tuple[tuple[str, str], ...] = (
    ("industry", "Industry"),
    ("staff", "Staff"),
    ("revenue", "Revenue"),
)
#: The brief kinds whose header is a company, so it carries key figures.
KEY_FIGURE_KINDS = frozenset({"accounts"})

UNCONFIRMED_LABEL = "one source, unconfirmed"


# ── Views ─────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class FactCandidate:
    field: str
    value: str
    value_number: Decimal | None
    currency: str | None
    source_title: str
    source_url: str
    quote: str
    published_at: date
    retrieved_at: datetime
    service: str
    value_json: Any = None
    #: What `published_at` means: the page's publication date ("published"),
    #: or — the page stated none — the date it was read ("read", shown "as of").
    date_basis: str = "published"


@dataclass(frozen=True)
class ItemCandidate:
    fingerprint: str
    headline: str
    summary: str
    kind: str
    tone: str
    material: bool
    source_title: str
    source_url: str
    quote: str
    published_at: date
    retrieved_at: datetime
    service: str
    source_count: int = 1
    extra_sources: tuple[dict[str, Any], ...] = ()
    company_confirmed: bool = False


@dataclass(frozen=True)
class SourceView:
    title: str
    url: str
    quote: str
    published_at: date | None
    service: str
    #: "published" or "read" (a fact from an undated page; shown "as of").
    #: A news item is always "published": an undated item is never kept.
    date_basis: str = "published"


@dataclass(frozen=True)
class FactView:
    field: str
    value: str
    value_number: Decimal | None
    source: SourceView
    run_id: uuid.UUID | None
    #: The stored fact's id: what a person's Use this sends back.
    id: uuid.UUID | None = None
    #: Entries behind the value (career, education, leadership, customers).
    value_json: Any = None
    #: ISO currency of a money figure (revenue, profit), else None.
    currency: str | None = None


@dataclass(frozen=True)
class ItemView:
    id: uuid.UUID
    headline: str
    summary: str
    kind: str
    tone: str
    material: bool
    source: SourceView
    source_count: int
    company_confirmed: bool
    #: When this item first reached us — what "new since you last looked" compares.
    found_at: datetime
    #: The company the item is about, when it is not the brief's own (competitor items).
    subject_name: str | None = None


@dataclass(frozen=True)
class ReasonView:
    text: str
    rests_on: tuple[str, ...]
    #: The headlines of the items among `rests_on`, so the brief can name them.
    rests_on_headlines: tuple[str, ...] = ()


@dataclass(frozen=True)
class Slot:
    key: str
    label: str
    value: str | None
    source: SourceView | None
    likely: bool
    new: bool
    looked_for: str | None


@dataclass(frozen=True)
class Row:
    field: str
    label: str
    record_value: str | None
    record_by: str | None
    research: FactView | None
    same: bool
    use_this: bool


@dataclass(frozen=True)
class BudgetState:
    ok: bool
    scope: str | None
    message: str


# ── Normalisation ─────────────────────────────────────────────────────────

_SCHEME_RX = re.compile(r"^[a-z][a-z0-9+.-]*://", re.IGNORECASE)
_WS_RX = re.compile(r"\s+")
_PUNCT_RX = re.compile(r"[^\w\s]")


def normalize_domain(value: str | None) -> str | None:
    """A bare lower-case host: no scheme, `www.`, port, path or trailing dot."""
    if not value or not value.strip():
        return None
    v = _SCHEME_RX.sub("", value.strip().lower())
    v = re.split(r"[/?#]", v, maxsplit=1)[0]
    v = v.split("@")[-1].split(":")[0].rstrip(".")
    if v.startswith("www."):
        v = v[4:]
    return v or None


def own_feed_url(url: str | None, website_domain: str | None) -> str | None:
    """A newsroom feed the sweep may read: an http(s) URL on the company's own
    website (its domain or a subdomain of it). Anything else — another host, a
    model-chosen address, no website to compare with — is None: no host the
    model picked from a page is ever fetched."""
    domain = normalize_domain(website_domain)
    if not url or not domain or len(url.strip()) > 500:  # the column's width
        return None
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return None
    host = (parts.hostname or "").rstrip(".").lower()
    if parts.scheme not in ("http", "https") or not host or parts.username or parts.password:
        return None
    if host != domain and not host.endswith("." + domain):
        return None
    return url.strip()


def normalize_name(name: str) -> str:
    """The account dedup key, so a researched company matches an account by name."""
    return _account_normalize_name(name)


def fingerprint(headline: str) -> str:
    """sha1 of the lower-cased, punctuation-stripped first twelve words."""
    words = _PUNCT_RX.sub("", headline.lower()).split()[:12]
    return hashlib.sha1(" ".join(words).encode("utf-8"), usedforsecurity=False).hexdigest()


def _collapse(text: str) -> str:
    return _WS_RX.sub(" ", text).strip().casefold()


def canonical_url(url: str) -> str:
    """Strip the fragment and `utm_*` tracking parameters."""
    parts = urlsplit(url.strip())
    query = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=True)
        if not k.lower().startswith("utm_")
    ]
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), ""))


def _parse_date(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str) and value.strip():
        try:
            return date.fromisoformat(value.strip()[:10])
        except ValueError:
            return None
    return None


def _to_decimal(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        d = Decimal(str(value).replace(",", "").strip())
    except (InvalidOperation, ValueError):
        return None
    return d if d.is_finite() else None


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


# ── Admission ─────────────────────────────────────────────────────────────


def _cited_page(candidate: Mapping[str, Any], pages: Mapping[str, SourcePage]) -> SourcePage | None:
    """The fetched page the candidate cites, if its quote is really in it."""
    url = _text(candidate.get("source_url"))
    quote = _text(candidate.get("quote"))
    if not url or not quote:
        return None
    by_url = {canonical_url(u): p for u, p in pages.items()}
    page = by_url.get(canonical_url(url))
    if page is None or _collapse(quote) not in _collapse(page.text):
        return None
    return page


#: Scale words a quote may put after a figure ("186 million", "£1.2bn", "40k").
_SCALES: dict[str, Decimal] = {
    "thousand": Decimal("1e3"), "k": Decimal("1e3"),
    "million": Decimal("1e6"), "mn": Decimal("1e6"), "mm": Decimal("1e6"), "m": Decimal("1e6"),
    "billion": Decimal("1e9"), "bn": Decimal("1e9"), "b": Decimal("1e9"),
    "trillion": Decimal("1e12"), "tn": Decimal("1e12"),
}
_GROUP_SEPS = ",.\u00a0\u202f "
_FIGURE_RX = re.compile(
    r"(?<![\d.,])"
    r"(\d{1,3}(?:[" + re.escape(_GROUP_SEPS) + r"]\d{3})+|\d+(?:\.\d+)?)"
    r"(?:\s*(thousand|million|billion|trillion|mn|mm|bn|tn|k|m|b)\b)?",
    re.IGNORECASE,
)


def number_in_quote(number: Decimal, quote: str) -> bool:
    """Whether the quote states this figure. With a scale word after it
    ("£186.4 million", "$1.2bn", "500k") the only match is figure x scale, the
    figure keeping its decimal point. Without one, thousands grouping ("1,340",
    "1.340", "1 340" - every separator followed by exactly three digits) matches
    the whole number, and a plain decimal ("186.4") matches only itself. A sign
    is not compared - a loss is quoted without one."""
    target = abs(number)
    for m in _FIGURE_RX.finditer(quote):
        raw, scale = m.group(1), (m.group(2) or "").lower()
        try:
            if scale:
                parsed = Decimal(re.sub(r"[,\u00a0\u202f ]", "", raw))
                if parsed * _SCALES[scale] == target:
                    return True
                continue
            grouped = bool(re.fullmatch(r"\d{1,3}(?:[" + re.escape(_GROUP_SEPS) + r"]\d{3})+", raw))
            if grouped:
                if Decimal(re.sub(r"\D", "", raw)) == target:
                    return True
                if re.fullmatch(r"\d{1,3}\.\d{3}", raw) and Decimal(raw) == target:
                    return True
            elif Decimal(raw) == target:
                return True
        except InvalidOperation:
            continue
    return False


def _admitted_date(candidate: Mapping[str, Any], page: SourcePage) -> date | None:
    return _parse_date(candidate.get("published_at")) or page.published_at


#: What a stored date means. "read" exists for facts only (owner decision
#: 2026-11-05); a news item without a publication date is still dropped.
DATE_BASES = frozenset({"published", "read"})


def admit_fact(
    candidate: Mapping[str, Any],
    pages: Mapping[str, SourcePage],
    *,
    allowed_fields: Collection[str],
) -> FactCandidate | None:
    """Keep a fact only when it is in the vocabulary, cited, quoted and dated;
    a leadership or customers entry only when the cited page names it.

    The date is the model's, else the page's publication date. A page that
    states none (a homepage, an "about" page) dates the fact by when it was
    read, and the fact says so (`date_basis="read"`, owner decision 2026-11-05)."""
    field = _text(candidate.get("field"))
    value = _text(candidate.get("value"))
    if field not in allowed_fields or not value:
        return None
    page = _cited_page(candidate, pages)
    if page is None:
        return None
    published = _admitted_date(candidate, page)
    basis = "published"
    if published is None:
        published, basis = page.retrieved_at.date(), "read"
    number = _to_decimal(candidate.get("value_number"))
    if field in NUMERIC_FIELDS and (
        number is None or not number_in_quote(number, _text(candidate.get("quote")))
    ):
        # A figure is tied to its sentence: a number the quote does not state is dropped.
        return None
    if field == "phone" and not phone_in_quote(value, _text(candidate.get("quote"))):
        # So is a phone number: one the quote does not print is not kept.
        return None
    currency = _text(candidate.get("currency")).upper()[:3] or None
    entries = (
        _entries(candidate.get("value_json"), ENTRY_SHAPES[field])
        if field in ENTRY_SHAPES
        else None
    )
    if field in NAMED_ENTRY_FIELDS:
        # Same whitespace-collapsed, case-insensitive match the quote check uses.
        text = _collapse(page.text)
        entries = [e for e in entries or () if _collapse(e["name"] or "") in text] or None
        if entries is None:
            return None
    return FactCandidate(
        field=field,
        value=value,
        value_number=number,
        currency=currency,
        source_title=page.title,
        source_url=page.url,
        quote=_text(candidate.get("quote")),
        published_at=published,
        retrieved_at=page.retrieved_at,
        service=page.service,
        value_json=entries,
        date_basis=basis,
    )


def _entry_text(value: Any) -> str:
    """Text, or a year the model gave as a number (2018 → "2018")."""
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    return _text(value)


def _entries(
    raw: Any, keys: tuple[str, ...] = ENTRY_KEYS
) -> list[dict[str, str | None]] | None:
    """A fact's entries: only `keys`, text (or whole-number years), nothing
    empty. A career or education entry needs a title or an org; a leadership
    or customers entry needs a name."""
    if not isinstance(raw, Sequence) or isinstance(raw, str):
        return None
    required = ("title", "org") if keys == ENTRY_KEYS else keys[:1]
    out = []
    for entry in raw[:MAX_ENTRIES]:
        if not isinstance(entry, Mapping):
            continue
        kept = {k: (_entry_text(entry.get(k))[:200] or None) for k in keys}
        if any(kept[k] for k in required):
            out.append(kept)
    return out or None


def admit_item(
    candidate: Mapping[str, Any],
    pages: Mapping[str, SourcePage],
    *,
    subject_domain: str | None,
    kinds: Collection[str] = KINDS,
) -> ItemCandidate | None:
    """Keep a news item only when kind and tone are in the vocabulary and it is
    cited, quoted and dated. A company subject passes `COMPANY_KINDS`: an item
    of a kind outside `kinds` is dropped, never remapped by guessing."""
    headline = _text(candidate.get("headline"))
    kind = _text(candidate.get("kind"))
    tone = _text(candidate.get("tone"))
    if not headline or kind not in kinds or kind not in KINDS or tone not in TONES:
        return None
    page = _cited_page(candidate, pages)
    if page is None:
        return None
    published = _admitted_date(candidate, page)
    if published is None:
        return None
    own = normalize_domain(subject_domain)
    return ItemCandidate(
        fingerprint=fingerprint(headline),
        headline=headline,
        summary=_text(candidate.get("summary")),
        kind=kind,
        tone=tone,
        material=kind in MATERIAL_KINDS,
        source_title=page.title,
        source_url=page.url,
        quote=_text(candidate.get("quote")),
        published_at=published,
        retrieved_at=page.retrieved_at,
        service=page.service,
        company_confirmed=own is not None and normalize_domain(page.domain) == own,
    )


def _source_entry(item: ItemCandidate) -> dict[str, Any]:
    return {
        "title": item.source_title,
        "url": item.source_url,
        "quote": item.quote,
        "published_at": item.published_at.isoformat(),
        "service": item.service,
    }


def merge_item(existing: ItemCandidate, incoming: ItemCandidate) -> ItemCandidate:
    """One story, several sources: count the new source, keep the earliest date.

    The earliest-dated source becomes the primary, so the date shown always
    belongs to the source shown. A source is (service, URL): the same URL from
    two services (Exa and the newsroom feed) is two sources, while the same URL
    twice from one service is not a second source (it must never confirm a
    rumour by itself).
    """
    confirmed = existing.company_confirmed or incoming.company_confirmed
    known = {
        (existing.service, existing.source_url),
        *((s.get("service"), s.get("url")) for s in existing.extra_sources),
    }
    if (incoming.service, incoming.source_url) in known:
        return replace(existing, company_confirmed=confirmed)
    count = existing.source_count + 1
    if incoming.published_at < existing.published_at:
        return replace(
            incoming,
            source_count=count,
            company_confirmed=confirmed,
            extra_sources=(*existing.extra_sources, _source_entry(existing)),
        )
    return replace(
        existing,
        source_count=count,
        company_confirmed=confirmed,
        extra_sources=(*existing.extra_sources, _source_entry(incoming)),
    )


def route_same_as(
    item: ItemCandidate, raw: Mapping[str, Any], held: Collection[str]
) -> ItemCandidate:
    """The model said this page is about a story already held: carry that
    story's fingerprint so the write merges it in as another source. A
    `same_as` naming a fingerprint not held is ignored — a new item. Admission
    has already passed; this only routes the merge."""
    named = _text(raw.get("same_as"))
    if named and named in held and named != item.fingerprint:
        return replace(item, fingerprint=named)
    return item


def one_item_per_page(items: Sequence[ItemCandidate]) -> list[ItemCandidate]:
    """One page is one story: within one read, items citing the same page
    (by canonical URL) merge into the first, through `merge_item`. Never a
    fuzzy headline match — items from different pages are left apart."""
    by_page: dict[str, ItemCandidate] = {}
    for item in items:
        key = canonical_url(item.source_url)
        prior = by_page.get(key)
        # Compared at the page's canonical URL, so a tracking parameter never
        # makes the same page count as a second source.
        by_page[key] = (
            item if prior is None
            else merge_item(prior, replace(item, source_url=prior.source_url))
        )
    return list(by_page.values())


def route_held_page(item: ItemCandidate, held_pages: Mapping[str, str]) -> ItemCandidate:
    """One page is one story across reads too: an item citing a page a held
    story already cites (by canonical URL) carries that story's fingerprint,
    so the write merges it instead of adding a row under a reworded headline.
    `held_pages` maps canonical URL → the held story's fingerprint."""
    held = held_pages.get(canonical_url(item.source_url))
    if held and held != item.fingerprint:
        return replace(item, fingerprint=held)
    return item


def held_pages(rows: Iterable[tuple[str, str, Sequence[Mapping[str, Any]]]]) -> dict[str, str]:
    """canonical URL → fingerprint for held stories, from (fingerprint,
    primary URL, extra sources). The first story to cite a page keeps it."""
    out: dict[str, str] = {}
    for fp, url, extra in rows:
        for u in (url, *(s.get("url") for s in extra or ())):
            if isinstance(u, str) and u:
                out.setdefault(canonical_url(u), fp)
    return out


def confirmation_label(item: ItemCandidate | ItemView) -> str | None:
    if item.kind in RUMOUR_KINDS and item.source_count == 1 and not item.company_confirmed:
        return UNCONFIRMED_LABEL
    return None


# ── Filings and feeds (the watch) ─────────────────────────────────────────

#: A filing's form type → (kind, tone, headline), per registry. A fixed table,
#: never a model: a form not listed here is skipped, never guessed.
_FILING_FORMS: dict[tuple[str, str], tuple[str, str, str]] = {
    ("sec", "10-K"): ("results", "mixed", "Annual accounts filed"),
    ("sec", "10-Q"): ("results", "mixed", "Quarterly accounts filed"),
}
#: An 8-K is classified by the items it reports (2.01 is checked first).
_8K_ITEMS: tuple[tuple[str, tuple[str, str, str]], ...] = (
    ("2.01", ("ownership", "mixed", "Acquisition or disposal completed")),
    ("1.01", ("contract", "mixed", "Material agreement entered into")),
)

#: A regulator's news feed, by the subject's country (ISO alpha-2): the
#: service it is filed under and the feed. No feed for a country means nothing
#: is read for it — never a substitute.
REGULATOR_FEEDS: dict[str, tuple[str, str]] = {
    "GB": ("regulator_feed", "https://www.fca.org.uk/news/rss.xml"),
}


def classify_filing(
    registry: str, form_type: str, description: str
) -> tuple[str, str, str] | None:
    """(kind, tone, headline) for a filing, or None to skip it."""
    form = (form_type or "").strip().upper()
    if registry == "sec" and form == "8-K":
        for item, outcome in _8K_ITEMS:
            if re.search(rf"(?<![\d.]){re.escape(item)}(?![\d])", description or ""):
                return outcome
        return None
    return _FILING_FORMS.get((registry, form))


def filing_item(registry: str, page: SourcePage) -> ItemCandidate | None:
    """A filing as a news item, through the one admission (cited, quoted,
    dated). Keyed by the filing's own URL, not its headline: two directors
    appointed are two items, and the same filing read again is the same one."""
    outcome = classify_filing(registry, page.form or "", page.text)
    if outcome is None:
        return None
    kind, tone, headline = outcome
    item = admit_item(
        {"headline": headline, "summary": page.text, "kind": kind, "tone": tone,
         "source_url": page.url, "quote": page.text, "published_at": None},
        {page.url: page}, subject_domain=None,
    )
    if item is None:
        return None
    key = hashlib.sha1(f"filing {page.url}".encode(), usedforsecurity=False).hexdigest()
    return replace(item, fingerprint=key)


def country_code(value: str | None) -> str | None:
    """ISO alpha-2 for a stated country (a code, a name or a known alias)."""
    name = canonical_country(value)
    if name is None:
        return None
    return {n: code for code, n in ISO_3166_1.items()}.get(name)


def names_company(text: str, name: str) -> bool:
    """Whether `text` names the company: its normalised name as whole words."""
    wanted = normalize_name(name or "")
    if not wanted:
        return False
    said = " ".join(_PUNCT_RX.sub(" ", (text or "").lower()).split())
    wanted = " ".join(_PUNCT_RX.sub(" ", wanted).split())
    return re.search(rf"(?<!\w){re.escape(wanted)}(?!\w)", said) is not None


# ── Budget ────────────────────────────────────────────────────────────────


def budget_state(
    *, org_spent: Decimal, org_budget: Decimal, subject_spent: Decimal, subject_cap: Decimal
) -> BudgetState:
    """Whether research may spend; the org budget wins over the subject cap."""
    if org_spent >= org_budget:
        return BudgetState(
            ok=False,
            scope="org",
            message="This month's research budget is reached; research resumes next month "
            "or when an admin raises the budget.",
        )
    if subject_spent >= subject_cap:
        return BudgetState(
            ok=False,
            scope="subject",
            message="This month's research cap for this company is reached; "
            "it is researched again next month.",
        )
    return BudgetState(ok=True, scope=None, message="")


# ── The researched line ───────────────────────────────────────────────────


def researched_line(
    *,
    run_id: uuid.UUID,
    trigger: str,
    finished_at: datetime | None,
    services: Collection[str],
    sources_count: int,
    spend_by_service: Mapping[str, Decimal] | None,
    counts_toward: str,
) -> dict[str, Any]:
    """ "found by Researcher · via ... · when · n sources · spend". Money only when given
    (the caller passes None for anyone outside leadership)."""
    via: list[str] = []
    for s in services:
        label = SERVICE_LABELS.get(s)
        if label and label not in via:
            via.append(label)
    spend = None
    if spend_by_service is not None:
        by_service = {SERVICE_LABELS.get(s, s): Decimal(a) for s, a in spend_by_service.items()}
        spend = {
            "total": sum(by_service.values(), Decimal("0")),
            "by_service": by_service,
            "counts_toward": counts_toward,
        }
    return {
        "found_by": "Researcher",
        #: The done run whose results the line describes (not a newer queued one).
        "run_id": run_id,
        "via": via,
        "when": {"trigger": trigger, "at": finished_at.isoformat() if finished_at else None},
        "sources": sources_count,
        "spend": spend,
    }


def new_since(items: Sequence[ItemView], last_viewed_at: datetime | None) -> frozenset[uuid.UUID]:
    """Items found after this user last looked; never looked means all of them."""
    if last_viewed_at is None:
        return frozenset(i.id for i in items)
    return frozenset(i.id for i in items if i.found_at > last_viewed_at)


# ── About the company: record above research ──────────────────────────────


def _record_text(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, enum.Enum):
        value = value.value
    text = str(value).strip()
    return text or None


def _same(field: str, record_value: str | None, fact: FactView | None) -> bool:
    if record_value is None or fact is None:
        return False
    if field in NUMERIC_FIELDS and fact.value_number is not None:
        record_number = _to_decimal(record_value)
        if record_number is not None:
            return record_number == fact.value_number
    if field == "website":
        return normalize_domain(record_value) == normalize_domain(fact.value)
    if field == "phone":
        return bool(phone_digits(record_value)) and (
            phone_digits(record_value)[-10:] == phone_digits(fact.value)[-10:]
        )
    return _collapse(record_value) == _collapse(fact.value)


def record_rows(
    kind: str,
    record: Mapping[str, Any],
    typed_by: Mapping[str, str],
    facts: Mapping[str, FactView],
    *,
    writable: Collection[str] | None = None,
    rows_spec: Sequence[tuple[str, str]] = ABOUT_COMPANY_ROWS,
    hq_as_city_state: bool = False,
) -> list[Row]:
    """The About-the-company rows: the record's value and who typed it,
    then the research; Use this only where the record has a field and they differ.

    `writable` narrows the kind's Use this fields (a lead against an account
    shows the account's record, which is copied on the account's brief).
    `rows_spec` is the row list — STAFFING_ABOUT_COMPANY_ROWS adds Phone.
    `hq_as_city_state` (Staffing): Headquarters is copied as City + State, so
    it is offered only when `split_headquarters` can read the research that
    way — a button that could only refuse is not offered."""
    if writable is None:
        writable = USE_THIS_FIELDS.get(kind, frozenset())
    rows: list[Row] = []
    for field, label in rows_spec:
        record_value = _record_text(record.get(field))
        research = None if field in RECORD_ONLY_ROWS else facts.get(field)
        same = _same(field, record_value, research)
        rows.append(
            Row(
                field=field,
                label=label,
                record_value=record_value,
                record_by=typed_by.get(field) if record_value is not None else None,
                research=research,
                same=same,
                use_this=(
                    field in writable and research is not None and not same
                    and not (
                        hq_as_city_state and field == "headquarters"
                        and split_headquarters(research.value) is None
                    )
                ),
            )
        )
    return rows


# ── At a glance: always five ──────────────────────────────────────────────


def _newest(items: Sequence[ItemView], *, exclude: Collection[uuid.UUID] = ()) -> ItemView | None:
    pool = [i for i in items if i.id not in exclude]
    if not pool:
        return None
    return max(pool, key=lambda i: (i.source.published_at or date.min, i.found_at))


def _worth_knowing(items: Sequence[ItemView], exclude: Collection[uuid.UUID]) -> ItemView | None:
    return _newest([i for i in items if i.material], exclude=exclude) or _newest(
        items, exclude=exclude
    )


def _size(company_facts: Mapping[str, FactView]) -> tuple[str | None, SourceView | None]:
    parts = [
        (label, company_facts[field])
        for field, label in (("staff", "Staff"), ("revenue", "Revenue"), ("profit", "Profit"))
        if field in company_facts
    ]
    if not parts:
        return None, None
    # One source for the slot, so only the figures that page holds: never a
    # figure shown under a page that does not contain it.
    cited = company_facts.get("revenue") or parts[0][1]
    value = "; ".join(
        f"{label}: {fact.value}" for label, fact in parts if fact.source.url == cited.source.url
    )
    return value, cited.source


@dataclass(frozen=True)
class KeyFigure:
    field: str
    label: str
    #: The figure as its page words it ("ARR surpassed $500 million as of May 2026").
    value: str
    #: The number behind it, so the page can show it short ("$500M").
    value_number: Decimal | None
    currency: str | None
    source: SourceView


def key_figures(company_facts: Mapping[str, FactView]) -> list[KeyFigure]:
    """Industry, staff and revenue for the brief's header, each with its OWN
    source (so no figure ever sits under a page that does not hold it); a
    figure research has not found is left out, never shown empty."""
    return [
        KeyFigure(
            field, label, company_facts[field].value, company_facts[field].value_number,
            company_facts[field].currency, company_facts[field].source,
        )
        for field, label in KEY_FIGURES
        if field in company_facts
    ]


def _people(people_known: Sequence[Mapping[str, Any]]) -> str | None:
    names = []
    for p in people_known[:3]:
        name = _text(p.get("name"))
        if not name:
            continue
        title = _text(p.get("title"))
        names.append(f"{name}, {title}" if title else name)
    return "; ".join(names) or None


def at_a_glance(
    *,
    kind: str,
    record: Mapping[str, Any],
    company_facts: Mapping[str, FactView],
    person_facts: Mapping[str, FactView],
    items: Sequence[ItemView],
    competitor_items: Sequence[ItemView],
    people_known: Sequence[Mapping[str, Any]],
    reason: ReasonView | None,
    new_ids: frozenset[uuid.UUID],
) -> list[Slot]:
    """The fixed things for the brief's kind, each a fact with its source; an
    empty one names what was looked for."""
    whats_new = _newest(items) if kind == "accounts" else None
    used = {whats_new.id} if whats_new else set()

    def from_item(spec: SlotSpec, item: ItemView | None, *, prefix: bool = False) -> Slot:
        if item is None:
            return _empty(spec)
        value = (
            f"{item.subject_name}: {item.headline}"
            if prefix and item.subject_name
            else item.headline
        )
        return Slot(spec.key, spec.label, value, item.source, False, item.id in new_ids, None)

    slots: list[Slot] = []
    for spec in SLOTS_BY_KIND[kind]:
        if spec.key == "reason":
            slots.append(
                Slot(spec.key, spec.label, reason.text, None, True, False, None)
                if reason
                else _empty(spec)
            )
        elif spec.key == "meeting":
            role = person_facts.get("role")
            if role is not None:
                slots.append(
                    Slot(spec.key, spec.label, role.value, role.source, False, False, None)
                )
            elif title := _record_text(record.get("title")):
                slots.append(Slot(spec.key, spec.label, title, None, False, False, None))
            else:
                slots.append(_empty(spec))
        elif spec.key == "size":
            value, source = _size(company_facts)
            slots.append(
                Slot(spec.key, spec.label, value, source, False, False, None)
                if value
                else _empty(spec)
            )
        elif spec.key == "worth_knowing":
            slots.append(from_item(spec, _worth_knowing(items, used)))
        elif spec.key == "competitors":
            slots.append(from_item(spec, _newest(competitor_items), prefix=True))
        elif spec.key == "whats_new":
            slots.append(from_item(spec, whats_new))
        elif spec.key == "who_we_know":
            value = _people(people_known)
            slots.append(
                Slot(spec.key, spec.label, value, None, False, False, None)
                if value
                else _empty(spec)
            )
    return slots


def _empty(spec: SlotSpec) -> Slot:
    return Slot(spec.key, spec.label, None, None, False, False, spec.looked_for)


def reason_view(
    candidate: Mapping[str, Any] | None,
    *,
    note_refs: Collection[str],
    item_fingerprints: Collection[str],
    item_headlines: Mapping[str, str] | None = None,
) -> ReasonView | None:
    """The Likely reason, kept only with what it really rests on (the rep's notes, the news);
    `item_headlines` (fingerprint → headline) names the items it rests on."""
    if not candidate:
        return None
    text = _text(candidate.get("text"))
    known = set(note_refs) | set(item_fingerprints)
    refs = tuple(r for r in candidate.get("rests_on") or () if isinstance(r, str) and r in known)
    if not text or not refs:
        return None
    headlines = tuple((item_headlines or {})[r] for r in refs if r in (item_headlines or {}))
    return ReasonView(text=text, rests_on=refs, rests_on_headlines=headlines)


# ── About the prospect; people found; customers in common ─────────────────

#: Talk topics shown as chips.
MAX_CHIPS = 8
#: Posts listed on the prospect card besides the latest talk.
POSTS_ON_CARD = 5
#: Our activities named under "Contact with us so far".
CONTACT_SO_FAR_LAST = 3
_YEAR_RX = re.compile(r"\b(19|20)\d{2}\b")
_LIST_SPLIT_RX = re.compile(r"[;,\n]")


def _squash(text: str) -> str:
    """Spaces collapsed; case kept (it is shown)."""
    return _WS_RX.sub(" ", text).strip()


def _fact_part(fact: FactView) -> dict[str, Any]:
    return {"value": fact.value, "source": asdict(fact.source), "run_id": fact.run_id}


def _post(view: ItemView) -> dict[str, Any]:
    return {**asdict(view), "confirmation_label": confirmation_label(view)}


def _latest_year(entry: Mapping[str, Any]) -> int:
    years = [
        int(m.group(0))
        for k in ("to", "from")
        if (m := _YEAR_RX.search(str(entry.get(k) or "")))
    ]
    return max(years) if years else 0


def _timeline(person_facts: Mapping[str, FactView]) -> list[dict[str, Any]]:
    """Before this: past roles (the current one, with no end, is the Role row)
    and education, newest first, each with the fact's source."""
    rows: list[dict[str, Any]] = []
    for field in ("career", "education"):
        fact = person_facts.get(field)
        if fact is None or not isinstance(fact.value_json, Sequence):
            continue
        for entry in fact.value_json:
            if not isinstance(entry, Mapping):
                continue
            if field == "career" and not entry.get("to"):
                continue
            rows.append(
                {
                    "kind": field,
                    **{k: entry.get(k) for k in ENTRY_KEYS},
                    "source": asdict(fact.source),
                    "run_id": fact.run_id,
                }
            )
    return sorted(rows, key=_latest_year, reverse=True)


def _chips(value: str) -> list[str]:
    out: list[str] = []
    for part in _LIST_SPLIT_RX.split(value):
        chip = _squash(part)
        if chip and chip.lower() not in {c.lower() for c in out}:
            out.append(chip)
    return out[:MAX_CHIPS]


def prospect_card(
    *,
    person_facts: Mapping[str, FactView],
    items: Sequence[ItemView],
    reason: ReasonView | None,
    in_common: Sequence[Mapping[str, Any]],
    contact_so_far: Mapping[str, Any],
) -> dict[str, Any]:
    """About the prospect. A row with nothing in it is an absent key — never a
    placeholder, never a row for a source that is not wired (LinkedIn)."""
    card: dict[str, Any] = {}
    if (role := person_facts.get("role")) is not None:
        card["role"] = _fact_part(role)
        for field in ("role_since", "reports_to"):
            if (part := person_facts.get(field)) is not None:
                card["role"][field] = _fact_part(part)
    if before := _timeline(person_facts):
        card["before_this"] = before
    posts = sorted(
        (i for i in items if i.kind == "post"),
        key=lambda i: (i.source.published_at or date.min, i.found_at),
        reverse=True,
    )
    talks: dict[str, Any] = {}
    if (topics := person_facts.get("talks_about")) is not None and (
        chips := _chips(topics.value)
    ):
        talks["chips"] = chips
        talks["source"] = asdict(topics.source)
    if posts:
        talks["latest"] = _post(posts[0])
    if talks:
        card["talks_about"] = talks
    if rest := posts[1 : 1 + POSTS_ON_CARD]:
        card["posts"] = [_post(p) for p in rest]
    if reason is not None:
        card["reason"] = {
            "text": reason.text,
            "likely": True,
            "rests_on": list(reason.rests_on),
            "rests_on_headlines": list(reason.rests_on_headlines),
        }
    if in_common:
        card["in_common"] = {"customers": [dict(c) for c in in_common]}
    count = int(contact_so_far.get("count") or 0)
    if count > 0:
        card["contact_so_far"] = {
            "count": count,
            "last": list(contact_so_far.get("last") or ())[:CONTACT_SO_FAR_LAST],
        }
    return card


def person_key(name: str) -> str:
    """A person's name for matching: case, spacing and punctuation ignored."""
    return " ".join(_PUNCT_RX.sub(" ", name.lower()).split())


def people_found(
    leadership: FactView | None, known_names: Collection[str]
) -> list[dict[str, Any]]:
    """The leaders research names who are not among our contacts, each with
    the fact's source (Add as a contact)."""
    if leadership is None or not isinstance(leadership.value_json, Sequence):
        return []
    known = {person_key(n) for n in known_names if n}
    out: list[dict[str, Any]] = []
    for entry in leadership.value_json:
        if not isinstance(entry, Mapping):
            continue
        name = _squash(_text(entry.get("name")))
        key = person_key(name)
        if not key or key in known:
            continue
        known.add(key)
        out.append(
            {
                "name": name,
                "title": _squash(_text(entry.get("title"))) or None,
                "source": asdict(leadership.source),
                "run_id": leadership.run_id,
            }
        )
    return out


def customer_refs(value: str, value_json: Any) -> list[tuple[str, str | None]]:
    """The companies a `customers` fact names, as (account dedup name, domain):
    its entries when it carries them, else the names listed in its value."""
    refs: list[tuple[str, str | None]] = []
    if isinstance(value_json, Sequence) and not isinstance(value_json, str):
        for entry in value_json:
            if isinstance(entry, Mapping):
                name, site = _text(entry.get("name")), _text(entry.get("website"))
            else:
                name, site = _text(entry), ""
            if name or site:
                refs.append((normalize_name(name) if name else "", normalize_domain(site)))
    else:
        refs = [(normalize_name(p), None) for p in _LIST_SPLIT_RX.split(value or "") if p.strip()]
    return [(n, d) for n, d in refs if n or d]


# ── Revenue band ──────────────────────────────────────────────────────────

_M = Decimal("1000000")


def revenue_band_for(usd: Decimal) -> str:
    """The `RevenueBand` value for a USD revenue figure."""
    if usd is None or usd <= 0:
        return "unknown"
    if usd < 50 * _M:
        return "under_50m"
    if usd < 250 * _M:
        return "from_50m_to_250m"
    if usd < 1000 * _M:
        return "from_250m_to_1b"
    return "over_1b"
