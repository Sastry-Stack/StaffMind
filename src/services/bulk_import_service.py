"""FR-B-05 — Bulk import service.

Handles CSV upload → parse → dedup → review → commit for Accounts,
Contacts, and Leads. Iron Rule 4 enforced via the underlying entity
services on commit (so a CSV can't sneak in cross-region rows).

Workflow:
  1. `upload_csv(entity_type, file_bytes, file_name)`
     - parses CSV
     - validates required columns per entity_type
     - per row: dedup check + validation
     - stores rows with status=pending_review (or rejected/duplicate)
     - returns the new job + summary counts

  2. UI fetches `get_job(job_id)` + `list_rows(job_id, status?)`,
     calls `review_row(row_id, accept | reject)` to triage,
     then `commit_job(job_id)` to materialise accepted rows.

  3. `commit_job` walks accepted rows in row_number order; per-row
     failure is captured on the row itself and does not abort the
     job — partial commits are explicit so the user can retry.

Role: org_admin / super_admin only (CSV bulk-write is a privileged
operation; misconfigured imports can corrupt tenancy if scoped wrong).
"""

from __future__ import annotations

import csv
import io
import re
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from collections import Counter
from collections.abc import Callable
from typing import Any

from sqlalchemy import func, select

from src.core.exceptions import NotFound, PermissionDenied, Validation
from src.db.division_scope import session_division
from src.models.account import Account
from src.models.bulk_import import (
    JOB_ENTITY_TYPES,
    BulkImportJob,
    BulkImportRow,
)
from src.models.contact import Contact
from src.models.lead import Lead
from src.models.opportunity import Opportunity
from src.services.booked_amount import SOURCE_D365_IMPORT, set_won_amount
from src.services.account_service import AccountService
from src.services.import_provenance import (
    apply_source_created,
    parse_source_created,
)
from src.services.countries import canonical_country
from src.services.base import (
    CONTACT_WRITE_ROLES,
    LEAD_WRITE_ROLES,
    PIPELINE_WRITE_ROLES,
    TenantScopedService,
    humanize_role,
)
from src.services.contact_service import ContactService
from src.services.import_mapping_rules import (
    SOURCE_IS_SET_PER_IMPORT,
    SUBJECT_MAX,
    ComposedSubject,
    compose_lead_subject,
    missing_required,
    not_importable_reason,
    required_fields,
    suggest_mapping,
    unmapped_headers,
)

_WRITE_ROLES = frozenset({"org_admin", "super_admin"})

#: Roles that may see and triage EVERY import in the org, not just their own.
#: Deliberately the admin pair and no wider: an import job carries the raw
#: file contents, so "who can read someone else's upload" is a real question
#: and not one to answer generously by default. Everyone else is scoped to
#: what they uploaded (org decision 2026-08-20: "the user who uploaded, they
#: can view and take actions on the go").
_JOB_OVERSIGHT_ROLES = frozenset({"org_admin", "super_admin"})

#: An EXTERNAL actor does not get a bulk-write path into the org's own records.
#: The same carve-out `CATALOG_CREATE_ROLES` makes for catalogue entries, for
#: the same reason: `restricted_partner` can write pipeline on the accounts it
#: is allow-listed to, which is not the same thing as loading a file of records
#: the org will then key everything else to (org decision 2026-11-17).
#:
#: Leads are NOT narrowed by it. `restricted_partner` has been able to import
#: leads since 2026-08-19, and taking a live permission away is a different
#: decision from declining to grant three new ones - it was not asked for, so
#: it is not done here.
_IMPORT_EXTERNAL_ROLES = frozenset({"restricted_partner"})

#: Who may import, PER ENTITY.
#:
#: 2026-08-19 - "people who can create leads can import them". Leads only.
#: 2026-11-17 - the org extended that principle to the rest: whoever may create
#: one record may create many, for every entity. Opportunities included, at the
#: org's explicit instruction ("give opps also to everyone, thats no problem"),
#: which is the consequential one - an imported opportunity carries TCV into
#: weighted pipeline and forecast the moment it commits. It stays behind the
#: duplicate-review gate for exactly that reason (`AUTO_COMMIT_ENTITIES`), so
#: widening WHO may upload never widened WHAT lands unreviewed.
#:
#: Each entry REUSES its create gate rather than restating it, so an import
#: gate cannot drift from the create gate it mirrors. `_WRITE_ROLES` stays as
#: the fallback for any entity type not named here.
_IMPORT_ROLES: dict[str, frozenset[str]] = {
    "lead": frozenset(LEAD_WRITE_ROLES),
    "account": frozenset(PIPELINE_WRITE_ROLES) - _IMPORT_EXTERNAL_ROLES,
    "contact": frozenset(CONTACT_WRITE_ROLES) - _IMPORT_EXTERNAL_ROLES,
    "opportunity": frozenset(PIPELINE_WRITE_ROLES) - _IMPORT_EXTERNAL_ROLES,
}


def _roles_for(entity_type: str) -> frozenset[str]:
    return _IMPORT_ROLES.get(entity_type, _WRITE_ROLES)

#: Extensions the parser accepts. .xls (the pre-2007 binary format) is NOT
#: accepted: openpyxl cannot read it, and silently failing on a file the user
#: believes is Excel is worse than saying so up front.
_EXCEL_SUFFIXES = (".xlsx", ".xlsm")


def _remap_row(raw: dict[str, Any], mapping: dict[str, str]) -> dict[str, Any]:
    """Rename a row's keys from the sender's headers to canonical fields.

    Unmapped columns are DROPPED rather than carried through: the UI has already
    shown the user which columns it is ignoring, and keeping them would let a
    stray "Status" column collide with a real field name downstream. When two
    headers map to one field the first non-empty value wins, which cannot happen
    through the UI (the mapper refuses duplicate claims) but can through a
    hand-written API call.
    """
    out: dict[str, Any] = {}
    for header, value in raw.items():
        field = mapping.get(header)
        if not field:
            continue
        if out.get(field):
            continue
        out[field] = value
    return out


# Required CSV headers per entity. Extra headers are ignored. Missing
# headers fail the whole upload (rather than silently dropping data).
#
# `lead` deliberately does NOT require account_name. Rule 11 (whole-scenario
# completeness): a lead is EITHER against an existing account OR a net-new
# company, and requiring account_name made the net-new branch — the common case
# when importing from an outside source — impossible to express. The per-row
# branch check lives in `_validate_lead_branch`; the header check only demands
# what BOTH branches need.
#: Requirements that are NOT a column: the per-file Source. It is satisfied
#: either by a `source_channel` column or by the picker on the upload screen
#: (`upload_csv(source_channel=...)`, which appends it to the headers before
#: this gate runs), so it cannot be derived from the field catalogue - the
#: catalogue deliberately does not offer Source as a mappable column, because a
#: mapped Source landed in `source_record_id` on character similarity alone.
#: Columns a file must carry that are NOT in the field catalogue.
#:
#: Empty since 0073. `lead: ("source_channel",)` lived here because the column
#: was NOT NULL, so a lead genuinely could not be stored without one. Now that
#: it is nullable, a lead with no Source is a legal record and demanding the
#: column would refuse a file the database would happily accept.
_PER_IMPORT_REQUIRED: dict[str, tuple[str, ...]] = {}


def _required_headers(entity_type: str) -> tuple[str, ...]:
    """The columns a file must carry, DERIVED from the field catalogue.

    This used to be a second hand-maintained table, and the two drifted in the
    way that costs a user their upload: migration 0066 made a contact's email
    nullable and the catalogue stopped requiring it, while this gate still
    refused every contact file that had no email column - naming a requirement
    the product no longer has. One source of truth (rule 12): what the mapping
    screen marks required is exactly what the upload demands.
    """
    return required_fields(entity_type) + _PER_IMPORT_REQUIRED.get(entity_type, ())

# Columns every entity may carry to make an import re-runnable. Optional: rows
# without them still import, they just aren't idempotent (and the UI says so).
_SOURCE_HEADERS = ("source_system", "source_record_id")

# Composite-key separator for the source-key dedup PROBE (not stored anywhere).
# Built from a code point rather than typed: a plain space can legitimately
# occur inside a source_system value, which would make two different keys
# compare equal.  (ASCII unit separator) exists for exactly this job and
# cannot survive a `.strip()`ed spreadsheet cell.
_SOURCE_KEY_SEP = chr(31)


def _source_key(system: str, record_id: str) -> str:
    """The one composer for that probe key, so the build and the split in
    `_dup_preview_source_key` cannot drift apart."""
    return f"{system}{_SOURCE_KEY_SEP}{record_id}"


# D365/Salesforce-style stage labels → our governed stage machine. Lower-cased
# on lookup. Unknown values leave the deal at its created stage rather than
# guessing a position in the pipeline.
_STAGE_ALIASES: dict[str, str] = {
    "qualify": "qualifying", "qualifying": "qualifying", "qualification": "qualifying",
    "prospecting": "qualifying", "discovery": "qualifying",
    "develop": "developing", "developing": "developing", "development": "developing",
    "propose": "proposing", "proposing": "proposing", "proposal": "proposing",
    "quote": "proposing", "value proposition": "proposing",
    "close": "closing", "closing": "closing", "negotiation": "closing",
    "negotiate": "closing", "bafo": "closing", "final": "closing",
}

# Date columns per entity, normalised to ISO at upload time (see
# `_detect_date_format`). Only opportunities carry dates today; the map exists so
# adding one to another entity is a one-line change rather than a new code path.
_DATE_COLUMNS: dict[str, tuple[str, ...]] = {
    "opportunity": ("close_date", "expected_close_date", "actual_close_date"),
}

#: What happens to a row naming a company we do NOT hold. Three entities,
#: three genuinely different answers — which is why this replaced a boolean
#: `creates_supported`: two states could not tell "refused" apart from
#: "imported without one", and the UI promised the wrong thing for contacts.
#:
#:   lead        — the account is CREATED. A lead is allowed to introduce a
#:                 company; that is what a lead is.
#:   contact     — the contact is IMPORTED UNLINKED. A person you have on file
#:                 is worth more than the company label attached to them, and
#:                 58% of a real Dynamics export has no company at all, so an
#:                 unparented contact is an ordinary record here rather than a
#:                 broken one. The dropped name is AUDITED, because a typo of a
#:                 company you DO hold looks identical to a company you do not.
#:   opportunity — REFUSED, and not by choice: `opportunities.account_id` is
#:                 NOT NULL. A deal with no customer cannot be stored, let
#:                 alone forecast.
#: What happens to a row naming an account this org does not hold. Three
#: entities, three different answers, and the mapping screen says WHICH — "not
#: found" alone leaves the operator unable to tell whether the rows arrive.
_UNMATCHED_ACCOUNT_EFFECT: dict[str, str] = {
    "lead": "created",
    "contact": "imported_unlinked",
    # WAS "refused" until 0076. A deal that already exists in Dynamics, whose
    # account has not been migrated yet, is real and has a value — it imports
    # unlinked with the company named on the record, rather than being dropped.
    "opportunity": "imported_unlinked",
}

#: An already-ISO date needs no format inference.
_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}")

# Historical outcome labels → CloseOutcome, plus the ones that explicitly mean
# STILL OPEN. "open" is listed rather than left to fall through: an unreadable
# value used to be silently treated as open, so a D365 "Status" of anything
# unexpected imported a closed deal as live pipeline and nothing said so. Now
# open is a value the file can STATE, and anything else is refused with the
# cell quoted — the same way an unknown `stage` already is.
_OUTCOME_ALIASES: dict[str, str] = {
    "won": "won", "win": "won", "closed won": "won", "closedwon": "won",
    "closed-won": "won", "1": "won",
    "lost": "lost", "loss": "lost", "closed lost": "lost", "closedlost": "lost",
    "closed-lost": "lost", "2": "lost",
    "open": "open", "in progress": "open", "active": "open", "0": "open",
    "3": "open", "not closed": "open", "ongoing": "open",
}



# Revenue-band labels -> the RevenueBand enum. A band is a BUCKET, and a real
# export writes it either as a label ("50M-250M", "Mid-market") or as a plain
# annual-revenue number, so both are read. An unrecognised label imports as no
# band rather than as `unknown`: `unknown` is a stated fact ("we looked, we do
# not know"), and a parser failure is not that.
_REVENUE_BAND_ALIASES: dict[str, str] = {
    "unknown": "unknown", "n/a": "unknown", "na": "unknown",
    "under 50m": "under_50m", "under_50m": "under_50m", "<50m": "under_50m",
    "under $50m": "under_50m", "0-50m": "under_50m", "smb": "under_50m",
    "small": "under_50m", "small business": "under_50m",
    "50m-250m": "from_50m_to_250m", "from_50m_to_250m": "from_50m_to_250m",
    "50m - 250m": "from_50m_to_250m", "50-250m": "from_50m_to_250m",
    "$50m-$250m": "from_50m_to_250m", "mid market": "from_50m_to_250m",
    "mid-market": "from_50m_to_250m", "midmarket": "from_50m_to_250m",
    "250m-1b": "from_250m_to_1b", "from_250m_to_1b": "from_250m_to_1b",
    "250m - 1b": "from_250m_to_1b", "250m-1000m": "from_250m_to_1b",
    "$250m-$1b": "from_250m_to_1b", "large": "from_250m_to_1b",
    "over 1b": "over_1b", "over_1b": "over_1b", ">1b": "over_1b",
    "over $1b": "over_1b", "1b+": "over_1b", "enterprise": "over_1b",
}

#: The band boundaries, in USD. Same three numbers the enum names.
_REVENUE_BAND_CUTS: tuple[tuple[Decimal, str], ...] = (
    (Decimal("50000000"), "under_50m"),
    (Decimal("250000000"), "from_50m_to_250m"),
    (Decimal("1000000000"), "from_250m_to_1b"),
)

# Commercial-model labels -> EngagementType. The enum's own words are terse
# (`t_and_m`, `fixed_bid`), and nobody exports those, so the phrases people do
# export are mapped here rather than in each caller.
_ENGAGEMENT_ALIASES: dict[str, str] = {
    "t_and_m": "t_and_m", "t&m": "t_and_m", "t and m": "t_and_m",
    "tm": "t_and_m", "time and materials": "t_and_m",
    "time & materials": "t_and_m", "time and material": "t_and_m",
    "hourly": "t_and_m", "staff augmentation": "t_and_m",
    "staffing": "t_and_m", "resource based": "t_and_m",
    "fixed_bid": "fixed_bid", "fixed bid": "fixed_bid",
    "fixed price": "fixed_bid", "fixed-price": "fixed_bid",
    "fixed fee": "fixed_bid", "firm fixed price": "fixed_bid",
    "ffp": "fixed_bid", "project": "fixed_bid", "milestone": "fixed_bid",
    "managed_services": "managed_services", "managed services": "managed_services",
    "managed service": "managed_services", "ms": "managed_services",
    "amc": "managed_services", "support": "managed_services",
    "retainer": "managed_services", "subscription": "managed_services",
    "mixed": "mixed", "hybrid": "mixed", "blended": "mixed",
    "t&m + fixed": "mixed",
}


def _opt(raw: Any) -> str | None:
    """A trimmed value, or None for blank. NOT truncated: an over-long value
    fails its row with the length named, because a silently shortened address
    or description is data loss that nobody is told about."""
    txt = str(raw).strip() if raw is not None else ""
    return txt or None


def _currency(raw: Any) -> str | None:
    """A currency column as an ISO 4217 CODE, or None when blank.

    Dynamics exports the NAME ("US Dollar"), every currency column here is 3
    characters, and the two paths failed differently: leads raised
    `StringDataRightTruncationError` 486 rows in, opportunities did
    `[:3].upper()` and stored "US " without complaint. An unrecognised value is
    REFUSED (as `Validation`, so it reads as a row error rather than a crash) —
    a unit that cannot be read must not be truncated, and must not be dropped
    while its amount survives.
    """
    from src.services.currencies import UnknownCurrency, canonical_currency

    try:
        return canonical_currency(raw)
    except UnknownCurrency as exc:
        raise Validation(str(exc)) from exc


def _bare_domain(raw: Any) -> str | None:
    """The host part of a web address, ready to match an email domain.

    "https://www.ridgeline.com/en" -> "ridgeline.com". This is what makes the
    column useful: `LeadService` finds an account by comparing an inbound
    sender's domain against `Account.domain`, so a stored URL matches nothing.

    A value that is not plausibly a host (no dot, or spaces in it) returns None
    - "call reception" is not a domain, and storing it would break the match
    for the whole org rather than for one row.
    """
    txt = _opt(raw)
    if txt is None:
        return None
    host = txt.strip().lower()
    if "//" in host:
        host = host.split("//", 1)[1]
    host = host.split("/", 1)[0].split("?", 1)[0].split("@")[-1]
    host = host.split(":", 1)[0].strip().strip(".")
    if host.startswith("www."):
        host = host[4:]
    if not host or " " in host or "." not in host:
        return None
    return host[:255]


def _coerce_enum(raw: Any, table: dict[str, str], label: str) -> str | None:
    """Map a label onto an enum value, or refuse the row saying so.

    Deliberately NOT silent: an unrecognised commercial model quietly imported
    as no value is the kind of gap someone finds a quarter later. The message
    lists what IS accepted so the fix is one edit to the file.
    """
    txt = (_opt(raw) or "").lower()
    if not txt:
        return None
    mapped = table.get(txt)
    if mapped is None:
        raise Validation(
            f"Unrecognised {label} {txt!r}. Accepted values include: "
            f"{sorted(set(table.values()))}."
        )
    return mapped


def _revenue_band(raw: Any) -> str | None:
    """A band label, or the band a plain annual-revenue number falls in."""
    txt = _opt(raw)
    if not txt:
        return None
    lowered = txt.lower()
    if lowered in _REVENUE_BAND_ALIASES:
        return _REVENUE_BAND_ALIASES[lowered]
    amount = _money(txt)
    if amount is not None:
        for cut, band in _REVENUE_BAND_CUTS:
            if amount < cut:
                return band
        return "over_1b"
    return _coerce_enum(txt, _REVENUE_BAND_ALIASES, "revenue band")


def _money(raw: Any) -> Decimal | None:
    """Module-level twin of `BulkImportService._decimal`, for the coercers
    above. Shares its one rule: unparseable reads as no value, never as 0."""
    txt = _opt(raw)
    if txt is None:
        return None
    cleaned = (txt.replace(",", "").replace("$", "").replace("€", "")
                  .replace("£", "").replace("(", "-").replace(")", "")
                  .rstrip("+").strip())
    for suffix, mult in (("b", 1_000_000_000), ("m", 1_000_000), ("k", 1_000)):
        if cleaned.lower().endswith(suffix):
            try:
                return Decimal(cleaned[:-1].strip()) * mult
            except (InvalidOperation, ValueError):
                return None
    try:
        return Decimal(cleaned)
    except (InvalidOperation, ValueError):
        return None


def _engagement_type(raw: Any) -> str | None:
    """Named wrapper so the preview and the committer share one call shape."""
    return _coerce_enum(raw, _ENGAGEMENT_ALIASES, "engagement type")


def _stage_value(raw: Any) -> str | None:
    """The governed stage a label maps to, or a refusal naming the choices."""
    txt = (_opt(raw) or "").lower()
    if not txt:
        return None
    mapped = _STAGE_ALIASES.get(txt)
    if mapped is None:
        raise Validation(
            f"Unknown stage {txt!r}. Expected one of: "
            f"{sorted(set(_STAGE_ALIASES.values()))}."
        )
    return mapped


def _close_date(raw: Any) -> str | None:
    """An ISO close date, or a refusal.

    Deliberately not tolerant: 03/04/2026 is April 3rd to half the world and
    March 4th to the other half, and a close date guessed wrong lands the deal
    in the wrong forecast period. A refused row is cheaper than a silent one.
    """
    txt = _opt(raw)
    if txt is None:
        return None
    try:
        date.fromisoformat(txt[:10])
    except ValueError:
        raise Validation(
            f"Unreadable close date {txt!r} - use ISO format (YYYY-MM-DD). "
            "A d/m/yyyy date is refused rather than guessed, because guessing "
            "it wrong puts the deal in the wrong forecast period."
        ) from None
    return txt[:10]


#: The Staffing agreement (0098), by the labels the Staffing screens show AND by
#: the stored codes — the Staffing accounts export writes the codes, so an
#: exported file imports back unchanged. Values must stay inside
#: `AccountCreate.agreement_status`'s Literal (tombstone in
#: tests/test_import_staffing_agreement.py).
_AGREEMENT_ALIASES: dict[str, str] = {
    "msa_active": "msa_active", "msa in place": "msa_active",
    "msa active": "msa_active", "msa · active": "msa_active",
    "msa - active": "msa_active", "active msa": "msa_active",
    "signed msa": "msa_active", "msa signed": "msa_active", "msa": "msa_active",
    "previously_pursued": "previously_pursued",
    "previously pursued": "previously_pursued",
    "pursued before": "previously_pursued",
    "personal_connect": "personal_connect", "personal connect": "personal_connect",
    "personal connection": "personal_connect",
    "none": "none", "no agreement": "none", "no agreement yet": "none",
}


def _agreement_date(raw: Any, label: str) -> date | None:
    """An ISO date, or a refusal — the `_close_date` rule, for the same reason:
    03/04/2026 guessed wrong moves an MSA's expiry by eleven months."""
    txt = _opt(raw)
    if txt is None:
        return None
    try:
        return date.fromisoformat(txt[:10])
    except ValueError:
        raise Validation(
            f"Unreadable {label} {txt!r} - use ISO format (YYYY-MM-DD). A "
            "d/m/yyyy date is refused rather than guessed."
        ) from None


def _agreement(
    status_raw: Any, signed_raw: Any, ends_raw: Any, *, division: str | None,
) -> tuple[str | None, date | None, date | None]:
    """(agreement_status, agreement_date, agreement_end_date) for one row, or a
    refusal. The ONE parser the preview and the commit both call.

    The rules are the Staffing account form's, not stricter ones: the dates
    exist only under "MSA in place", and an MSA cannot end before it was
    signed. Dates under any other relationship are REFUSED rather than
    stripped — the file stated them, and dropping a stated fact silently is
    the failure this importer is built to avoid.

    Agreement is a Staffing field ("NULL on a Services account" —
    schemas/account.py), so a Services import that carries a value is refused,
    saying so. A session with NO division is the system actor's unfiltered view
    (core/division.py) and is not refused.
    """
    status = _coerce_enum(status_raw, _AGREEMENT_ALIASES, "agreement")
    signed = _agreement_date(signed_raw, "MSA signed date")
    ends = _agreement_date(ends_raw, "MSA end date")
    if status is None and signed is None and ends is None:
        return None, None, None
    if division == "services":
        raise Validation(
            "Agreement is recorded on Staffing accounts only, and this import "
            "is going into Services. Leave the Agreement and MSA date columns "
            "blank, or import the file as a Staffing user."
        )
    if (signed or ends) and status != "msa_active":
        raise Validation(
            "MSA signed and end dates apply only when Agreement is \"MSA in "
            f"place\" (this row says {status or 'nothing'!r}). Set the "
            "Agreement or clear the dates."
        )
    if signed and ends and ends < signed:
        raise Validation(
            f"The MSA cannot end ({ends.isoformat()}) before it was signed "
            f"({signed.isoformat()})."
        )
    return status, signed, ends


def _first_refusal(
    checks: tuple[tuple[str, Any, Any], ...],
) -> tuple[str, str] | None:
    """The first (field, message) a pure parser refuses, or None.

    Mirrors the commit path, which raises on the first bad value: reporting
    every complaint for one row would suggest several separate problems.
    """
    for field, parse, value in checks:
        try:
            parse(value)
        except Validation as exc:
            return field, str(exc)
    return None


def _whole(raw: Any) -> int | None:
    """A headcount-style integer. "1,200" and "1200.0" both read as 1200."""
    amount = _money(raw)
    return int(amount) if amount is not None and amount >= 0 else None

#: Entity types whose imports COMMIT ON UPLOAD instead of waiting in a review
#: queue (org decision 2026-08-20: "this approval is not required, and bulk
#: import just tracks the history").
#:
#: Leads only, deliberately. A lead is an unqualified inbound record that the
#: MQL/SQL gates already govern downstream, so nothing irreversible happens by
#: creating one. Opportunities are not here and must not be added casually:
#: they carry TCV into weighted pipeline and forecast the moment they exist,
#: and `test_unknown_account_and_unknown_stage_are_refused_not_guessed` is a
#: deliberate tombstone against inventing revenue-bearing rows. Accounts and
#: contacts stay in review because they are the records everything else keys
#: to, so a duplicate there is the expensive kind.
AUTO_COMMIT_ENTITIES = frozenset({"lead"})

#: Region an auto-created account falls back to when the file and the importing
#: user both leave region undetermined (org decision 2026-08-20: "region
#: default US"). Matched against region code OR name.
DEFAULT_REGION_HINTS = ("US", "United States")


#: How many per-row reasons the preview carries. This is a screen, not a
#: report - the aggregate counts stay complete, so truncating the list never
#: hides the fact that rows were refused.
_MAX_PREVIEW_ERRORS = 50


class BulkImportService(TenantScopedService):

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        # PER-REQUEST LOOKUP CACHES (2026-09-09). A real import commit spent
        # 8.4 SQL statements per row, and three of them were the SAME question
        # asked again: which account is "Brackwater Industries", what region is
        # it in, which user is "hattibele@pinacca.com". A 3,042-row contacts
        # file names ~1,000 companies and 19 owners, so most of that work was
        # repetition — 16 ms/row, or 49 seconds, against a 15-second client
        # timeout.
        #
        # Safe because of the transaction, not because of luck: the service is
        # constructed per request and a commit runs inside ONE transaction, so
        # nothing it caches can be changed by anybody else mid-commit. Rows the
        # commit itself creates are written THROUGH these caches where it
        # matters (`_ensure_account_id` records what it creates), so a file
        # naming a new company twice still gets one account.
        self._account_id_cache: dict[str, uuid.UUID | None] = {}
        self._account_region_cache: dict[uuid.UUID, uuid.UUID | None] = {}
        self._owner_id_cache: dict[str, uuid.UUID | None] = {}

    # ── Upload ────────────────────────────────────────────────────────────

    async def _ensure_source_channel(self, raw: str) -> str:
        """Resolve the user's Source choice to a REGISTERED lead-source code.

        The org's decision (2026-08-19) is that the Source dropdown lists the
        catalogue and a user may type their own value when nothing fits. Free
        text cannot be stored as-is: `LeadService.create` validates
        `source_channel` against `lead_sources` and refuses an unknown code, so
        every row of the import would fail at commit.

        So a typed value is REGISTERED on first use - the same find-or-create the
        D365 migration and the email-inbound door already use, and for the reason
        they state: "a REAL lead must never bounce off catalog config, but it
        must land under a registered, reportable channel rather than an
        unvalidated string." The side benefit is that the value stays usable in
        the Leads source filter and the funnel instead of becoming a dead string.

        Picking an existing code from the dropdown is idempotent: slugifying an
        existing slug returns it unchanged, so nothing is duplicated.
        """
        from src.models.lead_source import LeadSource

        typed = (raw or "").strip()
        if not typed:
            raise Validation("Source is required for a lead import.")
        code = re.sub(r"[^a-z0-9]+", "_", typed.lower()).strip("_")[:40]
        if not code:
            raise Validation(
                f"Source {typed!r} contains no usable characters for a source code.",
            )
        existing = (
            await self.session.execute(
                select(LeadSource)
                .where(LeadSource.org_id == self.org_id)
                .where(LeadSource.code == code)
            )
        ).scalar_one_or_none()
        if existing is not None:
            if not existing.is_active:
                # Refused rather than silently re-enabled: a disabled source was
                # disabled deliberately, and an import is not the place to
                # overturn that decision.
                raise Validation(
                    f"Source {existing.label!r} is disabled. Re-enable it in "
                    "Settings -> Lead Sources, or choose another source.",
                    details={"code": code},
                )
            return existing.code
        self.session.add(LeadSource(
            org_id=self.org_id,
            code=code,
            label=typed[:100],
            is_system=False,
        ))
        await self.session.flush()
        return code

    def _may_oversee_all_jobs(self) -> bool:
        return self.actor.role in _JOB_OVERSIGHT_ROLES

    def _assert_may_manage(self, job: BulkImportJob) -> None:
        """May this actor triage THIS job?

        Two conditions, and both are needed:
          - the role may import that entity type at all (`_assert_may_import`);
          - and it is their OWN upload, unless they are an admin.

        Before this, review/commit checked only the role — so any sales rep in
        the org could accept rows from a colleague's file, while the page that
        shows those rows was admin-only. Both halves were wrong in opposite
        directions: the API too generous, the UI too strict, and the net effect
        was that the one person who should obviously be able to finish an
        import - the person who started it - could not reach it.
        """
        self._assert_may_import(job.entity_type)
        if self._may_oversee_all_jobs():
            return
        if job.uploaded_by_user_id != self.actor.user_id:
            # NotFound, not PermissionDenied: consistent with the F-06 shape
            # used everywhere else for a record outside the actor's scope —
            # "this is not yours" should not confirm that it exists.
            raise NotFound("Bulk import job not found.")

    def _assert_may_import(self, entity_type: str) -> None:
        """ONE gate for upload / review / commit.

        Split gates produced a dead end the moment lead import was widened:
        upload allowed for a sales_manager, triage refused. Whoever may start an
        import must be able to finish it.
        """
        allowed = _roles_for(entity_type)
        if self.actor.role not in allowed:
            raise PermissionDenied(
                f"The {humanize_role(self.actor.role)} role isn't permitted to "
                f"import {entity_type}s.",
                details={"required": sorted(allowed), "entity_type": entity_type},
            )

    # --- shared tabular reader + pre-upload analysis -----------------------

    def _parse_tabular(
        self, file_bytes: bytes, file_name: str,
    ) -> tuple[list[str], list[dict[str, Any]]]:
        """Read CSV or XLSX into (headers, rows-of-str).

        One reader for both formats so mapping, validation, dedup and commit
        cannot behave differently depending on which button the user clicked.
        Every value is coerced to a trimmed string because the whole downstream
        pipeline was written against CSV text - handing it a datetime or a float
        from Excel would change parsing behaviour per format.
        """
        name = (file_name or "").lower()
        if name.endswith(_EXCEL_SUFFIXES):
            try:
                from openpyxl import load_workbook
            except ImportError as exc:  # pragma: no cover - declared dependency
                raise Validation(
                    "Excel support is unavailable on this server. "
                    "Save the file as CSV and retry.",
                ) from exc
            try:
                wb = load_workbook(io.BytesIO(file_bytes), read_only=True, data_only=True)
            except Exception as exc:
                raise Validation(
                    "That file could not be read as Excel. If it is an older "
                    ".xls file, save it as .xlsx or CSV and retry.",
                ) from exc
            ws = wb[wb.sheetnames[0]]  # first sheet; a multi-sheet import is not v1
            rows_iter = ws.iter_rows(values_only=True)
            try:
                header_row = next(rows_iter)
            except StopIteration:
                raise Validation("The spreadsheet has no rows.") from None
            headers = [str(h).strip() if h is not None else "" for h in header_row]
            out: list[dict[str, Any]] = []
            for raw in rows_iter:
                # Trailing all-empty rows are Excel padding, not data.
                if raw is None or all(c is None or str(c).strip() == "" for c in raw):
                    continue
                rec: dict[str, Any] = {}
                for i, h in enumerate(headers):
                    if not h:
                        continue
                    v = raw[i] if i < len(raw) else None
                    rec[h] = "" if v is None else str(v).strip()
                out.append(rec)
            wb.close()
            return [h for h in headers if h], out

        if name.endswith(".xls"):
            raise Validation(
                "The old .xls format is not supported. Save the file as .xlsx "
                "or CSV and retry.",
            )
        try:
            text = file_bytes.decode("utf-8-sig")  # strip BOM if present
        except UnicodeDecodeError:
            text = file_bytes.decode("latin-1")
        reader = csv.DictReader(io.StringIO(text))
        headers = [h.strip() for h in (reader.fieldnames or [])]
        rows = [
            {k.strip(): (v or "").strip() for k, v in raw.items() if k}
            for raw in reader
        ]
        return headers, rows

    async def analyze_file(
        self, *, entity_type: str, file_bytes: bytes, file_name: str,
        sample_rows: int = 5, column_mapping: dict[str, str] | None = None,
        source_system: str | None = None,
        source_channel: str | None = None,
    ) -> dict[str, Any]:
        """Inspect a file and PROPOSE a mapping. Writes nothing.

        Deliberately read-only and separate from `upload_csv`: the user must see
        and confirm the mapping before any job or row exists, so an abandoned
        analysis leaves nothing behind to clean up.
        """
        allowed = _roles_for(entity_type)
        if self.actor.role not in allowed:
            raise PermissionDenied(
                f"The {humanize_role(self.actor.role)} role isn't permitted to "
                f"import {entity_type}s.",
                details={"required": sorted(allowed), "entity_type": entity_type},
            )
        if entity_type not in JOB_ENTITY_TYPES:
            raise Validation(
                f"entity_type must be one of {JOB_ENTITY_TYPES}; got {entity_type!r}.",
            )
        if not file_bytes:
            raise Validation("Empty file.")
        if len(file_bytes) > 10 * 1024 * 1024:
            raise Validation("File exceeds the 10 MB limit.")

        headers, rows = self._parse_tabular(file_bytes, file_name)
        if not headers:
            raise Validation("No column headers found in the first row.")

        suggestions = suggest_mapping(headers, entity_type)
        proposed = {s.header: s.field for s in suggestions if s.field}
        # Count against the mapping that will ACTUALLY be used: the user's if
        # they have confirmed one, otherwise our proposal. Counting the proposal
        # after they edited it would report numbers for an import nobody is
        # about to run.
        effective = column_mapping if column_mapping is not None else proposed
        # `source_channel` reaches the preview for the same reason
        # `source_system` does: whether a row can import DEPENDS on it, and a
        # preview that cannot see it promises rows the commit then refuses.
        # Found live — a leads file with a mapped Source column and no fallback
        # previewed as "140 importable" and created 42.
        counts = self._row_readiness(
            rows, effective, entity_type, source_channel=source_channel,
        )
        ready_rows = counts.pop("_ready_rows", [])
        account_plan = await self._account_plan(rows, effective, entity_type)
        duplicates = await self._duplicate_preview(
            rows, effective, entity_type, ready_rows,
            source_system=source_system,
        )
        # A duplicate is not going to arrive, so it cannot be counted as ready.
        # The button reads "Import N leads" off this number.
        counts["importable_rows"] = max(
            0, int(counts["importable_rows"]) - len(duplicates),
        )
        return {
            "entity_type": entity_type,
            "file_name": file_name[:255],
            "total_rows": len(rows),
            "headers": headers,
            "suggestions": [
                {
                    "header": s.header,
                    "field": s.field,
                    "score": s.score,
                    "basis": s.basis,
                    "confident": s.confident,
                    # Why a column is not mapped: a recognised-but-unimportable
                    # column ("MQL Status") is a different fact from one we
                    # simply could not place, and the UI must not present them
                    # identically.
                    # Entity-aware: "Status" is a lead's lifecycle column and
                    # nothing at all on an account, and only the caller knows
                    # which file this is.
                    "not_importable": not_importable_reason(
                        s.header, entity_type,
                    ),
                }
                for s in suggestions
            ],
            # What the user still has to fix, computed from the PROPOSAL so the
            # UI can show the gap before they touch anything.
            "missing_required": list(missing_required(proposed, entity_type)),
            "unmapped_headers": list(unmapped_headers(proposed, headers)),
            # A few real rows so the mapping can be judged against actual data
            # rather than column names alone.
            "sample": rows[: max(0, sample_rows)],
            # Which named accounts we already hold and which will be created.
            "account_plan": account_plan,
            # Rows that WILL import fine but are already on file — skipped, not
            # refused. A different fact from `row_errors`, and a different fix.
            "duplicate_rows": duplicates,
            # Said out loud when the entity's real dedup test is WIDER than
            # what the preview can promise (accounts also match on SIMILAR
            # names). Better than a silent gap, better than a guess.
            "duplicate_note": self._DUPLICATE_NOTES.get(entity_type),
            # WHERE THE REGION WILL COME FROM. Stated because it was silent,
            # and silence put 1,001 imported accounts in one region: the file
            # carried no Region column, so every row inherited the region of
            # the admin running the import, and the result looked deliberate.
            #
            # Region governs who can ever SEE a record (Iron Rule 4), so it is
            # not a cosmetic default. It is also NOT derivable from the
            # country: a `Region` row holds a code, a name and a currency —
            # nothing says which countries belong to a sales region, and
            # guessing one would be inventing an org's territory model.
            "region_plan": await self._region_plan(entity_type, proposed, rows),
            **counts,
        }

    async def _duplicate_preview(
        self,
        rows: list[dict[str, Any]],
        mapping: dict[str, str],
        entity_type: str,
        ready_rows: list[int],
        *,
        source_system: str | None = None,
    ) -> list[dict[str, Any]]:
        """Rows that will be SKIPPED because we already hold that record.

        Dedup is decided at upload against live data, so this was once
        discoverable only afterwards - the preview said "4 of 4 ready" and the
        result said "3 skipped". Every entity now predicts its OWN dedup test,
        and only where that test is EXACT, so what this says is what the import
        does:

          * lead        - exact subject, org-wide
          * contact     - exact (account, email); (account, first, last) when
                          the file carries no email
          * opportunity - exact (account, name) among OPEN deals
          * account     - exact normalised name. Accounts also match on
                          pg_trgm SIMILARITY >= 0.92, which is a judgement and
                          is deliberately NOT predicted; `duplicate_note` says
                          so out loud instead of leaving it to be discovered.

        Only `ready_rows` are considered. A row already refused for a bad value
        must not also be reported as a duplicate, or one broken row would be
        subtracted from the total twice.

        Reported 2026-08-21: re-uploading an already-imported 1,000-account
        file previewed as "1019 of 1019 ready" and warned about nothing.
        """
        ready = set(ready_rows)
        # The SOURCE-KEY pass first, and for every entity (0055 leads +
        # opportunities, 0072 accounts + contacts). A GUID match is the most
        # exact test this importer has — more exact than the name/email tests
        # below, which is precisely the bar the docstring sets for what may be
        # predicted — and it is the DOMINANT case for the real work: re-running
        # a D365 export must preview "1,019 already imported", not
        # "1,019 ready".
        by_source = await self._dup_preview_source_key(
            rows, mapping, ready, entity_type, source_system=source_system
        )
        # A row the GUID already explains is REMOVED from the name/email pass.
        # Same rule the `ready_rows` filter enforces: one row must not be
        # subtracted from the importable total twice, and two sentences about
        # the same row would read as two problems.
        remaining = ready - {entry["row"] for entry in by_source}
        rest: list[dict[str, Any]] = []
        if entity_type == "lead":
            # The SAME resolver the upload uses, over the same remapped rows —
            # so the preview predicts the names the import will create rather
            # than the raw topics.
            resolved = await self._resolve_lead_subjects(
                [_remap_row(r, mapping) for r in rows]
            )
            rest = await self._dup_preview_lead(
                rows, mapping, remaining, resolved=resolved,
            )
        elif entity_type == "account":
            rest = await self._dup_preview_account(rows, mapping, remaining)
        elif entity_type == "contact":
            rest = await self._dup_preview_contact(rows, mapping, remaining)
        elif entity_type == "opportunity":
            rest = await self._dup_preview_opportunity(rows, mapping, remaining)
        # Sorted by row number so the reviewer reads the file in order rather
        # than getting every GUID hit before every name hit.
        return sorted(by_source + rest, key=lambda e: e["row"])

    #: Said out loud when an entity's dedup test is WIDER than what the preview
    #: can promise. Better than a silent gap, and better than a guess.
    _DUPLICATE_NOTES: dict[str, str] = {
        "account": (
            "Identical company names are listed above. Accounts are ALSO "
            "matched on similar names when you import (e.g. \"Mr Cooper\" "
            "against \"Mr. Cooper\"); those rows are held for you to review "
            "rather than imported, so the number above can only go down."
        ),
    }

    @staticmethod
    def _dup_header(mapping: dict[str, str], field: str) -> str | None:
        """The sender's column feeding a canonical field, if any."""
        return next((h for h, f in mapping.items() if f == field), None)

    def _dup_row(self, row_no: int, shown: str, reason: str) -> dict[str, Any]:
        return {"row": row_no, "value": shown, "reason": reason}

    async def _dup_preview_lead(
        self, rows: list[dict[str, Any]], mapping: dict[str, str], ready: set[int],
        *, resolved: dict[int, str] | None = None,
    ) -> list[dict[str, Any]]:
        """Exact subject match, org-wide - aligned with
        `LeadService._assert_subject_unique`, which is what makes it safe to
        say up front (org decision 2026-08-20: "we have to keep it in
        preview")."""
        header = self._dup_header(mapping, "subject")
        if not header:
            return []

        keyed: list[tuple[int, str, str]] = []
        for row_no, raw in enumerate(rows, start=1):
            if row_no not in ready:
                continue
            # Predicted against the name the import will actually CREATE,
            # which for a colliding topic is the composed one. Keying on the
            # raw Topic would report 150 of the 151 "AI" rows as duplicates
            # and then import all of them — the preview contradicting the
            # commit, which is the one thing this preview exists not to do.
            #
            # `resolved` is computed once for the whole file by the caller,
            # from the same function the upload uses.
            subject = ((resolved or {}).get(row_no) or "").strip()
            if subject:
                # SHOWN as it will be named, so a reviewer can find the row in
                # the Leads list afterwards rather than searching for a topic
                # that no longer exists on its own.
                keyed.append((row_no, subject, subject.lower()))
        if not keyed:
            return []

        # ONE query for every distinct subject in the file, rather than one per
        # row: a 1000-row upload would otherwise be 1000 round trips.
        held = {
            k
            for (k,) in (
                await self.session.execute(
                    select(func.lower(func.trim(Lead.subject)))
                    .where(Lead.org_id == self.org_id)
                    .where(
                        func.lower(func.trim(Lead.subject)).in_(
                            {k for _, _, k in keyed}
                        )
                    )
                )
            ).all()
        }
        return self._dup_collect(
            keyed, held,
            held_reason=(
                "A lead with this subject already exists. Lead subjects are "
                "unique across the org, so this row will be skipped."
            ),
            repeat_reason=(
                "An earlier row in this file uses the same subject. Only the "
                "first will be imported."
            ),
        )

    async def _dup_preview_account(
        self, rows: list[dict[str, Any]], mapping: dict[str, str], ready: set[int],
    ) -> list[dict[str, Any]]:
        """Exact normalised-name match.

        `normalize_name` is the same function `_resolve_account_id` and
        `Account.normalized_name` use, so an exact hit scores 1.000 against the
        0.92 dedup threshold - certain, not predicted. Similar-but-not-identical
        names are the part this cannot promise, and `_DUPLICATE_NOTES` says so.
        """
        from src.services.account_service import normalize_name

        header = self._dup_header(mapping, "name")
        if not header:
            return []

        keyed: list[tuple[int, str, str]] = []
        for row_no, raw in enumerate(rows, start=1):
            if row_no not in ready:
                continue
            shown = (raw.get(header) or "").strip()
            key = normalize_name(shown) if shown else ""
            if key:
                keyed.append((row_no, shown, key))
        if not keyed:
            return []

        held = {
            k
            for (k,) in (
                await self.session.execute(
                    select(Account.normalized_name)
                    .where(Account.org_id == self.org_id)
                    .where(Account.is_deleted.is_(False))
                    .where(Account.normalized_name.in_({k for _, _, k in keyed}))
                )
            ).all()
        }
        return self._dup_collect(
            keyed, held,
            held_reason=(
                "An account with this name already exists, so this row will be "
                "skipped rather than creating a second copy."
            ),
            repeat_reason=(
                "An earlier row in this file names the same company. Only the "
                "first will be imported."
            ),
        )

    async def _dup_preview_contact(
        self, rows: list[dict[str, Any]], mapping: dict[str, str], ready: set[int],
    ) -> list[dict[str, Any]]:
        """Exact (account, email), or (account, first, last) with no email.

        Mirrors `_dedup_contact` exactly, including the two branches: a person
        is identified by their address where there is one, and by their name at
        their company where there is not.
        """
        from src.services.account_service import normalize_name

        acct_header = self._dup_header(mapping, "account_name")
        email_header = self._dup_header(mapping, "email")
        first_header = self._dup_header(mapping, "first_name")
        last_header = self._dup_header(mapping, "last_name")
        if not acct_header:
            return []

        # Resolve every named account in ONE query, not one per row.
        wanted_names: set[str] = set()
        for row_no, raw in enumerate(rows, start=1):
            if row_no in ready:
                nm = normalize_name((raw.get(acct_header) or "").strip())
                if nm:
                    wanted_names.add(nm)
        if not wanted_names:
            return []
        accounts = {
            nm: aid
            for aid, nm in (
                await self.session.execute(
                    select(Account.id, Account.normalized_name)
                    .where(Account.org_id == self.org_id)
                    .where(Account.is_deleted.is_(False))
                    .where(Account.normalized_name.in_(wanted_names))
                )
            ).all()
        }
        if not accounts:
            return []

        keyed: list[tuple[int, str, str]] = []
        for row_no, raw in enumerate(rows, start=1):
            if row_no not in ready:
                continue
            acct_id = accounts.get(normalize_name((raw.get(acct_header) or "").strip()))
            if acct_id is None:
                continue  # a NEW account cannot already hold this contact
            email = ((raw.get(email_header) or "") if email_header else "").strip()
            if email:
                shown, key = email, f"e:{acct_id}:{email.lower()}"
            else:
                first = ((raw.get(first_header) or "") if first_header else "").strip()
                last = ((raw.get(last_header) or "") if last_header else "").strip()
                if not first and not last:
                    continue
                shown = f"{first} {last}".strip()
                key = f"n:{acct_id}:{first.lower()}:{last.lower()}"
            keyed.append((row_no, shown, key))
        if not keyed:
            return []

        held: set[str] = set()
        for aid, email, first, last in (
            await self.session.execute(
                select(
                    Contact.account_id, func.lower(Contact.email),
                    func.lower(Contact.first_name), func.lower(Contact.last_name),
                )
                .where(Contact.org_id == self.org_id)
                .where(Contact.account_id.in_(set(accounts.values())))
                .where(Contact.is_deleted.is_(False))
            )
        ).all():
            if email:
                held.add(f"e:{aid}:{email}")
            else:
                held.add(f"n:{aid}:{first or ''}:{last or ''}")

        return self._dup_collect(
            keyed, held,
            held_reason=(
                "This person is already on file at this account, so the row "
                "will be skipped."
            ),
            repeat_reason=(
                "An earlier row in this file is the same person at the same "
                "account. Only the first will be imported."
            ),
        )

    async def _dup_preview_opportunity(
        self, rows: list[dict[str, Any]], mapping: dict[str, str], ready: set[int],
    ) -> list[dict[str, Any]]:
        """Exact (account, name) among OPEN deals - mirrors
        `_dedup_opportunity`, closed deals excluded for the same reason: the
        same deal name recurs legitimately across periods."""
        from src.services.account_service import normalize_name

        name_header = self._dup_header(mapping, "name")
        acct_header = self._dup_header(mapping, "account_name")
        if not name_header or not acct_header:
            return []

        wanted_names: set[str] = set()
        for row_no, raw in enumerate(rows, start=1):
            if row_no in ready:
                nm = normalize_name((raw.get(acct_header) or "").strip())
                if nm:
                    wanted_names.add(nm)
        if not wanted_names:
            return []
        accounts = {
            nm: aid
            for aid, nm in (
                await self.session.execute(
                    select(Account.id, Account.normalized_name)
                    .where(Account.org_id == self.org_id)
                    .where(Account.is_deleted.is_(False))
                    .where(Account.normalized_name.in_(wanted_names))
                )
            ).all()
        }
        if not accounts:
            return []

        keyed: list[tuple[int, str, str]] = []
        for row_no, raw in enumerate(rows, start=1):
            if row_no not in ready:
                continue
            acct_id = accounts.get(normalize_name((raw.get(acct_header) or "").strip()))
            deal = (raw.get(name_header) or "").strip()
            if acct_id is None or not deal:
                continue
            keyed.append((row_no, deal, f"{acct_id}:{deal.lower()}"))
        if not keyed:
            return []

        held = {
            f"{aid}:{nm}"
            for aid, nm in (
                await self.session.execute(
                    select(Opportunity.account_id, func.lower(Opportunity.name))
                    .where(Opportunity.org_id == self.org_id)
                    .where(Opportunity.account_id.in_(set(accounts.values())))
                    .where(Opportunity.close_outcome.is_(None))
                    .where(Opportunity.is_deleted.is_(False))
                )
            ).all()
        }
        return self._dup_collect(
            keyed, held,
            held_reason=(
                "An OPEN deal of this name already exists on this account, so "
                "the row will be skipped - importing it again would "
                "double-count pipeline."
            ),
            repeat_reason=(
                "An earlier row in this file is the same deal on the same "
                "account. Only the first will be imported."
            ),
        )

    def _dup_collect(
        self,
        keyed: list[tuple[int, str, str]],
        held: set[str],
        *,
        held_reason: str | Callable[[str], str],
        repeat_reason: str,
    ) -> list[dict[str, Any]]:
        """Turn keyed rows into preview entries. Two distinct facts: already on
        file, and repeated within this one file - the fix differs, so the
        sentence does.

        `held_reason` may be a CALLABLE taking the key, for the one case where
        the sentence depends on which record was matched: a source-key hit on a
        SOFT-DELETED row needs "restore it from the recycle bin", not
        "re-importing will skip it", because those are different actions.
        Kept as one collector rather than a second loop — the within-file
        `claimed` set has to be shared or a row could be reported twice."""
        out: list[dict[str, Any]] = []
        claimed: set[str] = set()
        for row_no, shown, key in keyed:
            if key in held:
                reason = (
                    held_reason(key) if callable(held_reason) else held_reason
                )
                out.append(self._dup_row(row_no, shown, reason))
            elif key in claimed:
                out.append(self._dup_row(row_no, shown, repeat_reason))
            else:
                claimed.add(key)
        return out

    #: Which mapped column names a row for a human, per entity. The source key
    #: itself is an opaque GUID, and a preview listing 1,019 GUIDs tells the
    #: reviewer nothing they can act on.
    _SOURCE_KEY_DISPLAY: dict[str, tuple[str, ...]] = {
        "account": ("name",),
        "contact": ("email", "first_name", "last_name"),
        "lead": ("subject",),
        "opportunity": ("name",),
    }

    async def _dup_preview_source_key(
        self,
        rows: list[dict[str, Any]],
        mapping: dict[str, str],
        ready: set[int],
        entity_type: str,
        *,
        source_system: str | None = None,
    ) -> list[dict[str, Any]]:
        """Rows this org has ALREADY imported under the same source key.

        The exact test `_dedup_by_source_key` applies at upload, predicted here
        so a re-run is visible BEFORE anything is written. One batched query per
        entity: a 3,044-row contact file would otherwise be 3,044 round trips.

        Three things this reports that nothing else can:

        1. **Already imported.** The row will be skipped, not duplicated —
           which is the reassuring answer, and the one a reviewer staring at
           "3,044 rows" most needs.
        2. **Already imported AND SINCE DELETED.** A different action entirely:
           the unique index does not exclude soft-deleted rows, so re-importing
           will NOT bring the record back. It has to be restored from the
           recycle bin. Without this sentence the operator re-uploads, sees
           "skipped", and concludes the importer is broken.
        3. **Repeated inside this one file.** Two rows sharing a GUID both pass
           the database probe (it queries live data, not the sheet), so the
           second used to fail at COMMIT on the unique index — reported late,
           after the reviewer had already accepted the job. `_dup_collect`'s
           within-file `claimed` set catches it here instead.

        A row carrying only HALF a key (a system with no record id, or the
        reverse) is skipped: `_stamp_source` refuses to write a half pair, so
        there is nothing to have matched, and the row falls through to the
        name/email pass like any un-provenanced row.
        """
        model = {
            "account": Account,
            "contact": Contact,
            "lead": Lead,
            "opportunity": Opportunity,
        }.get(entity_type)
        if model is None:
            return []

        system_header = self._dup_header(mapping, "source_system")
        record_header = self._dup_header(mapping, "source_record_id")
        if not record_header:
            return []

        display_headers = [
            h
            for h in (
                self._dup_header(mapping, field)
                for field in self._SOURCE_KEY_DISPLAY.get(entity_type, ())
            )
            if h
        ]

        keyed: list[tuple[int, str, str]] = []
        systems: set[str] = set()
        for row_no, raw in enumerate(rows, start=1):
            if row_no not in ready:
                continue
            record_id = (raw.get(record_header) or "").strip()
            system = (
                (raw.get(system_header) or "").strip() if system_header else ""
            ) or (source_system or "").strip()
            if not record_id or not system:
                continue
            shown = " ".join(
                v for v in ((raw.get(h) or "").strip() for h in display_headers) if v
            )
            keyed.append((row_no, shown or record_id, _source_key(system, record_id)))
            systems.add(system)
        if not keyed:
            return []

        # `is_deleted` comes back with the id because it changes the ADVICE,
        # not just the wording.
        held: dict[str, bool] = {}
        found = (
            await self.session.execute(
                select(
                    model.source_system,
                    model.source_record_id,
                    model.is_deleted,
                )
                .where(model.org_id == self.org_id)
                .where(model.source_system.in_(systems))
                .where(
                    model.source_record_id.in_(
                        {k.split(_SOURCE_KEY_SEP, 1)[1] for _, _, k in keyed}
                    )
                )
            )
        ).all()
        for system, record_id, is_deleted in found:
            held[_source_key(system, record_id)] = bool(is_deleted)

        def _held_reason(key: str) -> str:
            if held.get(key):
                return (
                    "Already imported, and since deleted. Re-importing will "
                    "NOT bring it back — restore it from the recycle bin "
                    "instead. Its import key stays claimed either way, so this "
                    "row will be skipped."
                )
            return (
                "Already imported from this source. The existing record is "
                "kept as-is and this row will be skipped — nothing is "
                "duplicated and nothing is overwritten."
            )

        return self._dup_collect(
            keyed, set(held),
            held_reason=_held_reason,
            repeat_reason=(
                "An earlier row in this file carries the same source id. Only "
                "the first will be imported."
            ),
        )

    async def _account_plan(
        self, rows: list[dict[str, Any]], mapping: dict[str, str], entity_type: str,
    ) -> dict[str, Any]:
        """Which account names in this file we HAVE, and which we will create.

        The mapping step told the user "Must already exist in the StaffMind", and then
        the import silently created the missing ones — so the screen described a
        rule the product no longer follows. Rather than reword it to something
        vague, the preview now answers the actual question a name raises: will
        this land on the account I mean, or make a new one?

        Unlike `_row_readiness` this DOES read the database. That is a
        deliberate exception to the pure-counting rule and it is safe for the
        same reason dedup is not predicted here: account matching is exact and
        deterministic (`_resolve_account_id` normalises the name), so what this
        promises is what the commit does. It stays cheap by resolving each
        DISTINCT name once, not once per row.
        """
        if entity_type not in ("lead", "opportunity", "contact"):
            return {"matched": [], "will_create": [], "unmatched_effect": "refused"}
        header_for = {f: h for h, f in mapping.items() if f == "account_name"}
        header = header_for.get("account_name")
        if not header:
            return {
                "matched": [],
                "will_create": [],
                "unmatched_effect": _UNMATCHED_ACCOUNT_EFFECT[entity_type],
            }

        seen: dict[str, str] = {}
        for raw in rows:
            name = (raw.get(header) or "").strip()
            if name:
                seen.setdefault(name.lower(), name)
        matched: list[str] = []
        will_create: list[str] = []
        for name in seen.values():
            if await self._resolve_account_id(name):
                matched.append(name)
            else:
                will_create.append(name)
        return {
            "matched": sorted(matched),
            "will_create": sorted(will_create),
            "unmatched_effect": _UNMATCHED_ACCOUNT_EFFECT[entity_type],
        }

    def _row_readiness(
        self, rows: list[dict[str, Any]], mapping: dict[str, str], entity_type: str,
        *, source_channel: str | None = None,
    ) -> dict[str, Any]:
        """How many rows would import, why the rest would not, and WHICH rows.

        Pure counting over the parsed file - no DB, no writes. The org asked how
        a user knows what the sheet contains; "533 rows" alone does not answer
        that, because a row missing its Subject is not a lead that is going to
        arrive. Dedup is NOT predicted here: whether a row duplicates an existing
        record is decided per row at upload against live data, and guessing it
        now would put a number on screen that the import then contradicts.

        PER-ROW REASONS, added 2026-08-20. A value-level refusal was only
        discoverable AFTER importing: a row reading `mql_status: new` went in,
        failed, and its reason appeared on the Bulk Import review page - by which
        point the rest of the file was already committed. Worse, this counter did
        not know about those refusals at all, so the preview reported "4 of 4
        ready" for a file where one row was already doomed. Both halves are fixed
        here: the importer's OWN parsers run over the file, so the count is
        honest and the reason sits on the row before anything is created. Those
        parsers are pure, so this stays a no-DB read.
        """
        from src.services.import_mapping_rules import (
            parse_gate_status,
            parse_lead_status,
        )

        mapped_fields = {f for f in mapping.values() if f}
        required = set(required_fields(entity_type))
        issues: dict[str, int] = {}
        errors: list[dict[str, Any]] = []
        ready_rows: list[int] = []

        def refuse(row_no: int, code: str, field: str, message: str) -> None:
            issues[code] = issues.get(code, 0) + 1
            if len(errors) < _MAX_PREVIEW_ERRORS:
                errors.append({"row": row_no, "field": field, "message": message})

        for row_no, raw in enumerate(rows, start=1):
            values = {
                field: (raw.get(header) or "").strip()
                for header, field in mapping.items() if field
            }
            if not any(values.values()):
                issues["blank_row"] = issues.get("blank_row", 0) + 1
                continue
            missing = [f for f in required if f in mapped_fields and not values.get(f)]
            if missing:
                for f in missing:
                    label = f.replace("_", " ").capitalize()
                    refuse(
                        row_no, "missing_" + f, f,
                        label + " is required, and this row leaves it empty.",
                    )
                continue
            if entity_type == "lead":
                # The rule-11 branch: EITHER an existing account OR a net-new
                # company. Counted here rather than discovered row by row
                # afterwards.
                #
                # Routed through `_lead_branch` — the ONE home for the rule —
                # rather than re-checked inline, which is how the two used to
                # DISAGREE: this copy refused every row that set both, while
                # the commit path had learned that a Dynamics export states the
                # same company twice for an existing-account lead. The preview
                # then said "6 importable" and the import created 14. A
                # preview that under-promises is the same defect as one that
                # over-promises; only the direction of the surprise differs.
                #
                # The CODE is derived from which inputs were present, which is
                # not the rule — the rule is "is this one company or two", and
                # that lives in exactly one place.
                acct = values.get("account_name", "")
                comp = values.get("company_name", "")
                try:
                    self._lead_branch(values)
                except Validation as exc:
                    refuse(
                        row_no,
                        "account_and_company" if (acct and comp)
                        else "no_account_or_company",
                        "account_name",
                        str(exc),
                    )
                    continue
                # NO source check here any more (0073). A lead with no
                # Source is a legal record: the column is nullable, the D365
                # export's Lead Source is mostly empty, and refusing 98 of 140
                # rows over a label the source system never recorded loses real
                # leads. The importer leaves the field empty instead — the same
                # ruling as an unparented contact and a NULL lead currency.
                #
                # A source that IS given is still validated on the way in and
                # must be registered and active; only absence is legal.
                # Stage + gate VALUES, through the importer's own parsers so the
                # preview can never disagree with the commit. First refusal per
                # row wins, which is what the importer does (it raises on the
                # first) - reporting three complaints for one row would suggest
                # three separate problems to fix.
                bad: tuple[str, str] | None = None
                checks = (
                    ("status", parse_lead_status(values.get("status", ""))),
                    ("mql_status", parse_gate_status(
                        values.get("mql_status", ""), gate="MQL")),
                    ("sql_status", parse_gate_status(
                        values.get("sql_status", ""), gate="SQL")),
                )
                for field, (_value, err) in checks:
                    if err:
                        bad = (field, err)
                        break
                if bad is not None:
                    refuse(row_no, "bad_" + bad[0], bad[0], bad[1])
                    continue
            # CURRENCY, on every entity that stores one. Added 2026-09-09
            # after a real import: the preview said 486 leads were ready and
            # the commit then failed all 486 on
            # `StringDataRightTruncationError: value too long for type
            # character(3)`, because Dynamics exports "US Dollar" and the
            # column is three characters. The preview validated statuses,
            # dates and stages but never the currency, so the one value that
            # could not possibly fit was the one nobody checked.
            if entity_type in ("lead", "opportunity"):
                bad = _first_refusal((
                    ("currency", _currency, values.get("currency", "")),
                ))
                if bad is not None:
                    refuse(row_no, "bad_currency", "currency", bad[1])
                    continue
            if entity_type == "contact":
                # ONE handle, checked per row. Since 0075 both names may be
                # absent and email has been optional since 0066, so all three
                # can be blank at once — and that row is not a person, it is an
                # id with a company attached. Reported HERE so it is a
                # previewed count rather than 3,000 identical commit failures.
                if not any(
                    (values.get(f) or "").strip()
                    for f in ("first_name", "last_name", "email")
                ):
                    refuse(
                        row_no, "no_contact_handle", "first_name",
                        "A contact needs a first name, a last name or an "
                        "email address — this row has none of the three.",
                    )
                    continue
            if entity_type == "account":
                # The importer's own coercers, so the preview cannot disagree
                # with the commit. First refusal per row wins - three
                # complaints about one row reads as three problems to fix.
                bad = _first_refusal((
                    ("revenue_band", _revenue_band, values.get("revenue_band", "")),
                ))
                if bad is not None:
                    refuse(row_no, "bad_" + bad[0], bad[0], bad[1])
                    continue
                # Staffing agreement — the commit's own parser, with the
                # session's division, so a Services file carrying one is
                # counted as refused here rather than at commit.
                try:
                    _agreement(
                        values.get("agreement_status", ""),
                        values.get("agreement_date", ""),
                        values.get("agreement_end_date", ""),
                        division=session_division(self.session),
                    )
                except Validation as exc:
                    refuse(row_no, "bad_agreement", "agreement_status", str(exc))
                    continue
            if entity_type == "opportunity":
                bad = _first_refusal((
                    ("engagement_type", _engagement_type,
                     values.get("engagement_type", "")),
                    ("stage", _stage_value, values.get("stage", "")),
                    ("expected_close_date", _close_date,
                     values.get("expected_close_date", "")
                     or values.get("close_date", "")),
                ))
                if bad is not None:
                    refuse(row_no, "bad_" + bad[0], bad[0], bad[1])
                    continue
            ready_rows.append(row_no)

        labels = {
            "blank_row": "Empty rows (nothing to import)",
            "missing_subject": "Rows with no Subject (required)",
            "account_and_company": (
                "Rows naming an existing account and a DIFFERENT new company"
            ),
            "no_account_or_company": (
                "Rows with nothing that says who the lead is about (no "
                "account, company, contact or person name)"
            ),
            "bad_status": "Rows with a Lead stage we can't read",
            "bad_mql_status": "Rows with an MQL status we can't read",
            "bad_sql_status": "Rows with an SQL status we can't read",
            "bad_revenue_band": "Rows with a Revenue band we can't read",
            "bad_agreement": "Rows with an Agreement or MSA date we can't use",
            "bad_engagement_type": "Rows with an Engagement type we can't read",
            "bad_stage": "Rows with a Stage we can't read",
            "bad_expected_close_date": "Rows with a close date that isn't YYYY-MM-DD",
            "bad_currency": "Rows with a currency we can't read",
            "no_contact_handle": (
                "Rows with no first name, last name or email (nothing to "
                "identify the person)"
            ),
        }
        return {
            "importable_rows": len(ready_rows),
            "row_issues": [
                {
                    "code": code,
                    "label": labels.get(code, code.replace("_", " ").capitalize()),
                    "count": n,
                }
                for code, n in sorted(issues.items(), key=lambda kv: -kv[1])
            ],
            # Row number + field + the SAME sentence the import would have
            # given, so a file can be corrected before anything is created.
            "row_errors": errors,
            "row_errors_truncated": sum(issues.values()) > len(errors),
            # Uncapped, and internal: the duplicate prediction must only consider
            # rows that would otherwise import, or a row refused for a bad value
            # would be counted against the total twice.
            "_ready_rows": ready_rows,
        }

    async def upload_csv(
        self,
        *,
        entity_type: str,
        file_bytes: bytes,
        file_name: str,
        column_mapping: dict[str, str] | None = None,
        source_channel: str | None = None,
        source_system: str | None = None,
        promise_open_deals: bool = False,
    ) -> BulkImportJob:
        """Parse a CSV/XLSX, dedup-check each row, persist a job + per-row records.

        `column_mapping` (header -> canonical field) lets a file keep the sender's
        own column names: it is applied BEFORE the required-header check, so the
        rest of this pipeline sees exactly the canonical shape it always has.
        Omit it and behaviour is unchanged - a file already using canonical
        headers still imports, which is what keeps the older callers working.

        `source_channel` is stamped onto every row. The org's spec makes Source a
        single choice for the whole file rather than a column, and stamping it
        here means the committer's required field is satisfied without inventing
        a column that would compete with the choice.
        """
        allowed = _roles_for(entity_type)
        if self.actor.role not in allowed:
            raise PermissionDenied(
                f"The {humanize_role(self.actor.role)} role isn't permitted to "
                f"import {entity_type}s.",
                details={"required": sorted(allowed), "entity_type": entity_type},
            )
        if entity_type not in JOB_ENTITY_TYPES:
            raise Validation(
                f"entity_type must be one of {JOB_ENTITY_TYPES}; got {entity_type!r}.",
            )
        if not file_bytes:
            raise Validation("Empty file.")
        # Hard size cap (10 MB) — prevents DoS and matches FR-B-06 200-row
        # bulk-op cap from v2 §8.20.
        if len(file_bytes) > 10 * 1024 * 1024:
            raise Validation("CSV exceeds 10 MB limit.")

        headers, rows = self._parse_tabular(file_bytes, file_name)
        # Apply the confirmed mapping and the per-file Source BEFORE validating
        # headers, so the check below judges what will actually be committed
        # rather than what the sender happened to call their columns.
        if column_mapping:
            rows = [_remap_row(r, column_mapping) for r in rows]
            headers = sorted({k for r in rows for k in r})
        # SOURCE: the row wins, the upload-level choice fills the blanks.
        #
        # This used to stamp the file-level value over EVERY row unconditionally,
        # which threw away the one the source system had recorded. A Dynamics
        # lead export carries Lead Source per row — mostly empty, but real where
        # it is set — so forcing all 803 leads onto a single channel loses the
        # only information the column had (org decision 2026-09-08).
        #
        # Both are resolved through the SAME find-or-create, so a per-row value
        # lands under a registered, reportable channel rather than an
        # unvalidated string — `LeadService.create` refuses an unknown code, so
        # skipping that step would fail every row at commit. Resolved once per
        # DISTINCT value, not once per row: a 3,000-row file with nine sources
        # is nine lookups, not three thousand.
        if entity_type == "lead":
            fallback = (
                await self._ensure_source_channel(source_channel)
                if source_channel else None
            )
            resolved: dict[str, str] = {}
            for r in rows:
                typed = (r.get(SOURCE_IS_SET_PER_IMPORT) or "").strip()
                if typed:
                    if typed not in resolved:
                        resolved[typed] = await self._ensure_source_channel(typed)
                    r[SOURCE_IS_SET_PER_IMPORT] = resolved[typed]
                elif fallback:
                    r[SOURCE_IS_SET_PER_IMPORT] = fallback
            if (fallback or resolved) and SOURCE_IS_SET_PER_IMPORT not in headers:
                headers.append(SOURCE_IS_SET_PER_IMPORT)
        required = _required_headers(entity_type)
        missing = [h for h in required if h not in headers]
        if missing:
            raise Validation(
                f"Missing required columns: {', '.join(missing)}. "
                f"Required headers for {entity_type}: {list(required)}.",
            )

        # Everything that can reject the WHOLE file is decided before the job
        # row exists, so a whole-file refusal cannot leave an orphaned job
        # behind. (The row cap used to insert the job and then delete it.)
        #
        # Row cap. The everyday limit stays 1,000 — it is what stops a rep
        # pasting a junk list and filling the review queue.
        #
        # A DECLARED source system raises it to 10,000, because that is a
        # different act: a one-time migration out of another StaffMind. The real
        # Dynamics exports are 1,019 accounts and 3,044 contacts, so the old
        # cap refused the migration outright and "split the file" means
        # hand-splitting 3,044 rows and hoping the halves stay consistent.
        #
        # Provenance is the right thing to earn it on, not a flag: a file that
        # names its source system is IDEMPOTENT (every row carries a source
        # key), so a 10,000-row mistake is recoverable — soft-delete the batch
        # and re-run, and the re-run creates nothing. A file with no
        # provenance has no such undo, which is exactly why it keeps the
        # smaller cap.
        #
        # The 10 MB byte cap above still bounds the real resource risk either
        # way; this cap is about the review queue, not memory.
        declared_system = (source_system or "").strip()[:64]
        max_rows = 10_000 if declared_system else 1_000
        if len(rows) > max_rows:
            hint = (
                "Split the file and retry."
                if declared_system
                else (
                    "Split the file, or name the source system this export "
                    "came from — a provenanced import allows 10,000 rows "
                    "because it can be safely re-run."
                )
            )
            raise Validation(
                f"CSV has {len(rows)} data rows; max {max_rows} per upload. "
                f"{hint}",
            )

        cleaned_rows: list[dict[str, Any]] = [
            {k.strip(): (v or "").strip() for k, v in raw.items() if k} for raw in rows
        ]
        # Dates are decided ONCE for the file, before any row is stored, so
        # every row converts under the same convention (and an undecidable file
        # is refused whole rather than half-imported with shifted months).
        date_format = "iso"
        if _DATE_COLUMNS.get(entity_type):
            date_format = self._normalise_dates(
                cleaned_rows, _DATE_COLUMNS[entity_type],
            )

        # A declared source system, applied ONCE to the whole file.
        #
        # A source system is a property of the FILE, not of a row: every row in
        # a D365 export came from D365. Before this it was a mapped COLUMN, so
        # making a 1,019-row export idempotent meant hand-adding a column and
        # pasting "dynamics" into every cell — busywork whose only possible
        # outcomes are "skipped it" (no idempotency, silent duplicates on the
        # next run) and "typo'd one row" (that row outside the unique index).
        #
        # A per-ROW column still WINS where the file carries one: per-row is
        # more specific than per-file, and a genuine multi-source consolidation
        # file is the case that needs it. Rows with no `source_record_id` are
        # left alone — `_stamp_source` refuses a half pair, so filling in a
        # system beside a missing id would create exactly the half-provenanced
        # row the both-or-neither rule exists to prevent.
        if declared_system:
            for cleaned in cleaned_rows:
                if not (cleaned.get("source_record_id") or "").strip():
                    continue
                if not (cleaned.get("source_system") or "").strip():
                    cleaned["source_system"] = declared_system

        # LEAD SUBJECTS, resolved for the whole file before any row is stored.
        #
        # A colliding Topic is composed with the party it belongs to; a unique
        # one is left exactly as the file wrote it. Written ONTO the row, so
        # the dedup below and the commit later both read one decision instead
        # of re-deriving it — see `_resolve_lead_subjects`.
        if entity_type == "lead":
            resolved_subjects = await self._resolve_lead_subjects(cleaned_rows)
            for idx, cleaned in enumerate(cleaned_rows, start=1):
                new_subject = resolved_subjects.get(idx)
                if not new_subject:
                    continue
                was = (cleaned.get("subject") or "").strip()
                if new_subject != was:
                    # Kept so the rename stays traceable: composing MUTATES the
                    # lead's name, and "what was this called in Dynamics?" must
                    # remain answerable or the migration is lossy in a way
                    # nobody can see. `_commit_lead` audits it against the
                    # created lead.
                    cleaned["original_subject"] = was
                cleaned["subject"] = new_subject

        # Insert the job now so per-row records can FK to it.
        now = datetime.now(UTC)
        job = BulkImportJob(
            org_id=self.org_id,
            entity_type=entity_type,
            file_name=file_name[:255],
            status="ready_for_review",  # flipped below for AUTO_COMMIT_ENTITIES
            # The uploader's answer to "add these to the forecast", carried
            # to commit time (0078). Opportunities commit after review, so
            # this cannot live in a local variable.
            promise_open_deals=bool(promise_open_deals),
            uploaded_by_user_id=self.actor.user_id,
            uploaded_at=now,
        )
        self.session.add(job)
        await self.session.flush()  # populates job.id

        counts = {"pending_review": 0, "duplicate": 0, "rejected": 0}
        # Subjects this upload will create, so a repeat inside one file reads as
        # a duplicate rather than failing at commit. Rows that get REJECTED never
        # reach it, so a bad row does not reserve a name it will not use.
        claimed_subjects: set[str] = set()
        for idx, cleaned in enumerate(cleaned_rows, start=1):
            row = BulkImportRow(
                org_id=job.org_id,
                job_id=job.id,
                row_number=idx,
                raw_data=cleaned,
                status="pending_review",
            )
            try:
                # Source keys win over every name-based heuristic: if the row
                # names a record this org already imported from that system,
                # it IS that record. Checked first so a re-upload of the same
                # export lands as `duplicate` rather than being matched by a
                # name that may since have changed.
                claimed = await self._dedup_by_source_key(row, cleaned, entity_type)
                if not claimed:
                    if entity_type == "account":
                        await self._dedup_account(row, cleaned)
                    elif entity_type == "contact":
                        await self._dedup_contact(row, cleaned)
                    elif entity_type == "lead":
                        await self._dedup_lead(row, cleaned, claimed_subjects)
                    elif entity_type == "opportunity":
                        await self._dedup_opportunity(row, cleaned)
            except Validation as e:
                row.status = "rejected"
                row.validation_error = str(e)
            counts[row.status] = counts.get(row.status, 0) + 1
            self.session.add(row)

        job.total_rows          = len(rows)
        job.rows_pending_review = counts.get("pending_review", 0)
        job.rows_rejected       = counts.get("rejected", 0)
        # Duplicates surface for review like pending rows, but the counter
        # is split so the UI can show "12 likely dupes" separately.
        await self.write_audit(
            action="bulk_import.uploaded",
            entity_type="bulk_import_jobs",
            entity_id=job.id,
            context={
                "entity_type": entity_type,
                "file_name": file_name,
                "total_rows": job.total_rows,
                "pending_review": job.rows_pending_review,
                "rejected": job.rows_rejected,
                # Which convention the file's dates were read under — the one
                # inference this importer makes, so it is on the record.
                "date_format": date_format,
            },
        )
        await self.session.flush()

        # ── Commit on upload, for the entity types that do not gate on a human.
        #
        # This lives on the SERVER, not in the caller. It used to be the import
        # modal that accepted the rows and then called commit, which meant the
        # API's own contract was "uploaded, nothing created" and any other
        # caller got a queue nobody was watching. Whether an import needs a
        # human is a policy (AUTO_COMMIT_ENTITIES), and policy belongs with the
        # data.
        #
        # `duplicate` rows are still not created. That is not an approval step —
        # nobody is being asked to authorise anything — it is the dedup this
        # importer already computed, and creating a second copy of a lead we
        # already hold is the one outcome an importer must never produce
        # silently. They are recorded, with their match, in the history.
        if entity_type in AUTO_COMMIT_ENTITIES:
            await self.bulk_review(job.id, accept_all_pending=True)
            await self.commit_job(job.id)
            await self.session.flush()
        return job

    # ── Date normalisation ────────────────────────────────────────────────

    @staticmethod
    def _split_date(value: str) -> tuple[int, int, int] | None:
        """Split a `d/m/yyyy`-shaped value into (first, second, year).

        Returns None when the value is not three numeric parts with a 4-digit
        year — 2-digit years are deliberately unsupported, because '26' could be
        1926 or 2026 and a close date silently a century out is worse than a
        refused row.
        """
        parts = re.split(r"[/.\-]", value.strip())
        if len(parts) != 3 or not all(p.strip().isdigit() for p in parts):
            return None
        a, b, y = (int(p) for p in parts)
        if len(parts[2].strip()) != 4:
            return None
        return a, b, y

    def _detect_date_format(self, rows: list[dict[str, Any]], columns: tuple[str, ...]) -> str:
        """Decide, for the WHOLE FILE, whether slash dates are M/D/Y or D/M/Y.

        Per-row guessing is how imports quietly land a deal in the wrong month.
        This looks at every date in the file and decides once, from evidence:

          * a value whose FIRST part exceeds 12 (``31/07/2026``) can only be D/M
          * a value whose SECOND part exceeds 12 (``8/31/2026``) can only be M/D

        One kind of evidence ⇒ that format, applied to every row consistently.
        BOTH kinds ⇒ the file mixes conventions and is refused. NEITHER (every
        date ambiguous, e.g. only ``8/1/2026``) ⇒ also refused, with the fix in
        the message. ISO values need no detection and are always accepted.

        Returns 'iso' when nothing needs converting.
        """
        mdy = dmy = ambiguous = False
        for raw in rows:
            for col in columns:
                value = (raw.get(col) or "").strip()
                if not value or _ISO_DATE.match(value):
                    continue
                parts = self._split_date(value)
                if parts is None:
                    continue  # per-row problem; reported at commit, not here
                a, b, _y = parts
                if a > 12 and b <= 12:
                    dmy = True
                elif b > 12 and a <= 12:
                    mdy = True
                elif a <= 12 and b <= 12:
                    ambiguous = True
        if mdy and dmy:
            raise Validation(
                "This file mixes date formats — it contains both D/M/YYYY and "
                "M/D/YYYY dates. Re-export with ISO dates (YYYY-MM-DD).",
            )
        if mdy:
            return "mdy"
        if dmy:
            return "dmy"
        if ambiguous:
            raise Validation(
                "Every date in this file is ambiguous (e.g. 8/1/2026 could be "
                "1 August or 8 January), so the format cannot be determined "
                "safely. Re-export with ISO dates (YYYY-MM-DD).",
            )
        return "iso"

    def _normalise_dates(
        self, rows: list[dict[str, Any]], columns: tuple[str, ...],
    ) -> str:
        """Rewrite every slash date in-place to ISO using the file's detected
        format, so the stored row shows exactly the date that will be used and
        the commit path only ever handles one format."""
        fmt = self._detect_date_format(rows, columns)
        if fmt == "iso":
            return fmt
        for raw in rows:
            for col in columns:
                value = (raw.get(col) or "").strip()
                if not value or _ISO_DATE.match(value):
                    continue
                parts = self._split_date(value)
                if parts is None:
                    continue
                a, b, y = parts
                month, day = (a, b) if fmt == "mdy" else (b, a)
                try:
                    raw[col] = date(y, month, day).isoformat()
                except ValueError:
                    pass  # impossible date (e.g. 2/30) — refused at commit
        return fmt

    # ── Dedup per entity type ─────────────────────────────────────────────

    async def _dedup_account(self, row: BulkImportRow, data: dict[str, Any]) -> None:
        """Account dedup: pg_trgm similarity on normalized name. Mirrors
        AccountService.dedup_candidates threshold defaults."""
        name = data.get("name") or ""
        if not name:
            raise Validation("Missing required column: name.")
        try:
            cands = await AccountService(self.session, self.actor).dedup_check(
                name, limit=1,
            )
        except Exception as exc:
            raise Validation(f"Dedup lookup failed: {exc}") from exc
        if cands:
            top = cands[0]
            row.matched_entity_id = top.id
            row.dedup_similarity = Decimal(str(round(top.similarity, 3)))
            # High similarity → mark as duplicate (UI surfaces these
            # prominently so the reviewer doesn't bulk-accept them).
            if top.similarity >= 0.92:
                row.status = "duplicate"

    async def _dedup_contact(self, row: BulkImportRow, data: dict[str, Any]) -> None:
        """Contact dedup: exact (account, email) match. account_name resolves
        via Account.name within the actor's org."""
        email = (data.get("email") or "").strip()
        account_name = (data.get("account_name") or "").strip()
        # A blank company is a legitimate contact, not a missing column: 58% of
        # a real Dynamics export has none, and this used to refuse every one of
        # them. `contacts.account_id` has been nullable since 0065.
        #
        # A company that IS named but does not resolve NO LONGER refuses the
        # row (org decision 2026-09-08). The person imports unlinked, because
        # losing a contact you have on file is a worse trade than losing the
        # company label attached to them — and the label is recoverable from
        # the audit trail, while the person is not recoverable from anywhere.
        #
        # The dropped name is recorded rather than discarded: a typo of a
        # company you DO hold ("Ridgeline Manufactring") looks identical here
        # to a company you genuinely do not, and only one of those is worth
        # your time. `_commit_contact` writes that audit row.
        acct_id: uuid.UUID | None = None
        if account_name:
            acct_id = await self._resolve_account_id(account_name)

        # Two branches, because a contact's identity key depends on what the
        # file carries (rule 11 — each branch complete on its own):
        #
        #   email present  → (account, email). The strong key: one address is
        #                    one person, and a renamed contact still matches.
        #   email absent   → (account, first, last). 310 real contacts arrived
        #                    with a name, a company and a phone number and no
        #                    address (migration 0066 made the column nullable
        #                    for them). This used to REJECT the row, which read
        #                    as "email is required" long after it stopped being.
        #
        # What is NOT done is skipping dedup for the second branch: a re-upload
        # of the same file would then duplicate every contact in it.
        scoped = (
            select(Contact.id)
            .where(Contact.org_id == self.org_id)
            .where(Contact.is_deleted.is_(False))
        )
        # `is_(None)`, not `== None`: in SQL a NULL never equals anything, so
        # `account_id == None` would match no row and every unparented contact
        # would re-import as new on the second run — silently duplicating the
        # 58%.
        scoped = scoped.where(
            Contact.account_id == acct_id if acct_id is not None
            else Contact.account_id.is_(None)
        )
        if email:
            scoped = scoped.where(func.lower(Contact.email) == email.lower())
        else:
            first = (data.get("first_name") or "").strip()
            last = (data.get("last_name") or "").strip()
            if not first and not last:
                raise Validation(
                    "A contact with no email needs a name to be identified by: "
                    "map first_name and last_name, or add an email column."
                )
            scoped = (
                scoped
                .where(func.lower(Contact.first_name) == first.lower())
                .where(func.lower(Contact.last_name) == last.lower())
                # A namesake WITH an address is a different person we can tell
                # apart; matching them here would silently drop the new row.
                .where(Contact.email.is_(None))
            )
        existing = (await self.session.execute(scoped)).scalar_one_or_none()
        if existing is not None:
            row.matched_entity_id = existing
            row.dedup_similarity = Decimal("1.000")
            row.status = "duplicate"

    async def _dedup_by_source_key(
        self, row: BulkImportRow, data: dict[str, Any], entity_type: str,
    ) -> bool:
        """Idempotency probe. If the row carries source_system +
        source_record_id and this org already holds a record imported under
        that exact pair, flag it `duplicate` and return True.

        ALL FOUR entities carry the columns now — leads and opportunities
        since 0055, accounts and contacts since 0072. Before 0072 those two
        fell through to name/email dedup, which was materially weaker: the
        account probe filtered `is_deleted = FALSE` (so a soft-deleted account
        did not block a re-create), and the contact probe keyed on EMAIL, which
        0066 made optional — collapsing two different "John Smith" at one
        account into a single row.

        Soft-deleted rows COUNT as taken: the unique index does not exclude
        them, so claiming otherwise here would trade a readable review row for
        an IntegrityError at commit. The operator restores from the recycle bin
        instead of quietly gaining a live twin of a record they removed.

        A row whose key is only HALF present (a system with no record id, or
        the reverse) returns False and falls through to the name/email dedup —
        matching `_stamp_source`, which refuses to write a half pair. Anything
        else would let a row look provenanced while sitting outside the index.
        """
        system = (data.get("source_system") or "").strip()
        record_id = (data.get("source_record_id") or "").strip()
        if not system or not record_id:
            return False
        model = {
            "account": Account,
            "contact": Contact,
            "lead": Lead,
            "opportunity": Opportunity,
        }.get(entity_type)
        if model is None:
            return False
        existing = (
            await self.session.execute(
                select(model.id)
                .where(model.org_id == self.org_id)
                .where(model.source_system == system)
                .where(model.source_record_id == record_id)
                .limit(1)
            )
        ).scalar_one_or_none()
        if existing is None:
            return False
        row.matched_entity_id = existing
        row.dedup_similarity = Decimal("1.000")
        row.status = "duplicate"
        row.validation_error = (
            f"Already imported from {system!r} as record {record_id!r}."
        )
        return True

    def _lead_branch(self, data: dict[str, Any]) -> str:
        """Which legitimate lead shape this row is (rule 11).

        Returns `existing_account`, `new_company`, or — since 2026-09-09 —
        `person_only`. Raises when the row is BOTH of the first two with
        different companies, or names NO party at all.

        WHY THERE IS A THIRD SHAPE. Rule 11 exists so an import cannot create a
        half-record: something has to say who the lead is about. Two shapes
        were written down (a company we hold, or a new one), and a real export
        has a third — 50 of the org's 803 leads name no company on either
        column, because in Dynamics a lead can be an individual enquiry. Those
        rows carry a PERSON: a Parent Contact we already hold, or a first and
        last name.

        A lead with a subject and a named human is not a half-record — you can
        call them. Refusing it lost 50 real leads to a rule whose purpose it
        satisfied, which is the letter of rule 11 defeating its intent. It also
        follows the org's ruling on the neighbouring case ("in leads, if a lead
        has a primary contact also, allow it with a blank account").

        WHAT IS STILL REFUSED: a row with no company, no contact and no name.
        That one really is a subject and nothing else.
        """
        account_name = (data.get("account_name") or "").strip()
        company_name = (data.get("company_name") or "").strip()
        if account_name and company_name:
            # Both set is normally the ambiguity rule 11 exists to refuse --
            # but a Dynamics lead export populates BOTH for an
            # existing-account lead: "Parent Account for lead" is the lookup
            # and "Company Name" is the free-text copy of it. 543 of the org's
            # 803 real leads look like this, and refusing them all over a
            # duplicated fact would be pedantry.
            #
            # So: the same company stated twice is ONE fact, and the resolved
            # lookup wins. Two DIFFERENT companies is still a genuine
            # contradiction and still refused, because there is no way to know
            # which one the row means.
            from src.services.account_service import normalize_name

            if normalize_name(account_name) == normalize_name(company_name):
                return "existing_account"
            raise Validation(
                "A lead is EITHER against an existing account OR a net-new "
                f"company — this row names two different ones: "
                f"{account_name!r} and {company_name!r}. Clear whichever is "
                "wrong.",
            )
        if account_name:
            return "existing_account"
        if company_name:
            return "new_company"
        # THE PERSON-ONLY SHAPE. An individual enquiry: no company stated on
        # either column, but somebody is named — an existing contact, or a
        # first/last name the convert step will seed a Contact from.
        if any(
            (data.get(f) or "").strip()
            for f in (
                "parent_contact_name",
                "contact_first_name",
                "contact_last_name",
                "contact_email",
            )
        ):
            return "person_only"
        raise Validation(
            "A lead needs something that says who it is about: an existing "
            "account, a company name, or a person (contact name, first/last "
            "name, or email). This row has none of them.",
        )

    @staticmethod
    def _parse_qualification(data: dict[str, Any]) -> dict[str, str | None]:
        """The row's stage + gate decisions, or a Validation naming the cell.

        Called from BOTH the upload check (so a bad value is refused with its row
        number, before anything is created) and the commit (which needs the
        values). Pure parsing lives in `import_mapping_rules`; this only decides
        what to do with a refusal.
        """
        from src.services.import_mapping_rules import (
            parse_gate_status,
            parse_lead_status,
        )

        status, err = parse_lead_status(data.get("status") or "")
        if err:
            raise Validation(err)
        mql, err = parse_gate_status(data.get("mql_status") or "", gate="MQL")
        if err:
            raise Validation(err)
        sql, err = parse_gate_status(data.get("sql_status") or "", gate="SQL")
        if err:
            raise Validation(err)
        return {"status": status, "mql_status": mql, "sql_status": sql}

    async def _dedup_lead(
        self,
        row: BulkImportRow,
        data: dict[str, Any],
        claimed: set[str] | None = None,
    ) -> None:
        """Lead dedup: the subject, against the database AND the rest of the file.

        `claimed` carries the subjects earlier rows of THIS upload will create.
        Without it a file listing the same subject twice was not a duplicate at
        upload time — neither row existed yet — so both were marked importable,
        the first created the lead and the second FAILED at commit with "a lead
        named X already exists". A file with a repeated row is an ordinary
        mistake, and the honest outcome is "skipped, you already have this",
        not a failed row quoting a service guard.
        """
        # The subject the UPLOAD already resolved — composed where the topic
        # collided, untouched where it did not (see `_resolve_lead_subjects`).
        #
        # Deliberately NOT composed here. Resolving it once, before any row is
        # stored, and writing it into the row is what makes the preview, this
        # dedup and the commit agree BY CONSTRUCTION rather than by three
        # copies of the same rule staying in step — which is the failure that
        # produced "the preview promised N and the import created fewer" twice
        # in one day.
        subject = (data.get("subject") or "").strip()
        if not subject:
            raise Validation(
                "This row has no Subject, so there is nothing to name the lead "
                "after. Map the Topic column, or fill the cell.",
            )
        # No refusal for a missing Source (0073). It used to raise
        # "Missing required column: source_channel", which was wrong twice
        # over — the column is mapped and it is the CELL that is blank — and
        # then, briefly, a clearer refusal that was still the wrong ANSWER.
        # A lead with no source imports with the field empty.
        # Validates the rule-11 branch (EITHER an existing account OR a net-new
        # company) even though the dedup below no longer keys on it.
        self._lead_branch(data)
        # Refuse an unreadable stage / gate value HERE rather than at commit, so
        # the reviewer gets the row number and the cell, not a failed row.
        self._parse_qualification(data)

        # MIRRORS `LeadService._assert_subject_unique` EXACTLY, and has to.
        #
        # This used to match on (subject, account) — narrower than the service's
        # guard, which is ORG-WIDE and deliberately so ("the duplicate the org
        # reported was two identically-named leads regardless of account"). Two
        # consequences, both bad:
        #
        #   - a row whose subject clashed with a lead on a DIFFERENT account was
        #     not flagged, so it sailed through as importable and then FAILED at
        #     commit on the service guard. The preview promised a lead that could
        #     never arrive.
        #   - the same for a subject held by a SOFT-DELETED lead: this query
        #     filtered `is_deleted`, the guard deliberately does not (a guard you
        #     can defeat by deleting the row is not a guard).
        #
        # So the rule lives in one place conceptually and is asserted in both:
        # what the importer calls a duplicate is exactly what the service would
        # refuse. `tests/integration/test_import_review_access_live.py` pins that
        # they agree.
        key = subject.strip().lower()
        if claimed is not None and key in claimed:
            # An earlier row of this same file already claims the name. No
            # matched_entity_id: the record it collides with does not exist yet.
            row.dedup_similarity = Decimal("1.000")
            row.status = "duplicate"
            row.validation_error = (
                "An earlier row in this file already uses this subject, and lead "
                "subjects are unique. Only the first was imported."
            )
            return
        stmt = (
            select(Lead.id)
            .where(Lead.org_id == self.org_id)
            .where(func.lower(func.trim(Lead.subject)) == key)
        )
        existing = (await self.session.execute(stmt.limit(1))).scalar_one_or_none()
        if existing is not None:
            row.matched_entity_id = existing
            row.dedup_similarity = Decimal("1.000")
            row.status = "duplicate"
            return
        if claimed is not None:
            claimed.add(key)

    async def _dedup_opportunity(self, row: BulkImportRow, data: dict[str, Any]) -> None:
        """Opportunity dedup: exact (account, name) match among OPEN deals.

        Closed deals are excluded on purpose. The same deal name recurs
        legitimately against one account across periods ("Managed Services
        renewal" won in FY25 and open again in FY26), so matching a new row
        against a historical closed deal would flag real pipeline as a dupe.
        Rows that want true idempotency carry source_record_id instead.
        """
        name = data.get("name") or ""
        account_name = data.get("account_name") or ""
        if not name or not account_name:
            raise Validation("Missing required columns: name, account_name.")
        acct_id = await self._resolve_account_id(account_name)
        if not acct_id:
            # NOT a refusal since 0076: the deal imports unlinked, with the
            # company the file named kept on the record. Dedup simply cannot
            # run — its test is (account, name) among open deals, and there is
            # no account to test against — so the row goes through as new.
            #
            # The consequence, because it is the honest one: re-importing the
            # same unlinked deal twice creates two, unless the file carries a
            # source id (which the org's export does). That is a weaker
            # guarantee than a linked deal gets, and it is the price of holding
            # a deal whose customer is not on file yet.
            return
        existing = (
            await self.session.execute(
                select(Opportunity.id)
                .where(Opportunity.org_id == self.org_id)
                .where(Opportunity.account_id == acct_id)
                .where(func.lower(Opportunity.name) == name.lower())
                .where(Opportunity.close_outcome.is_(None))
                .where(Opportunity.is_deleted.is_(False))
                .limit(1)
            )
        ).scalar_one_or_none()
        if existing is not None:
            row.matched_entity_id = existing
            row.dedup_similarity = Decimal("1.000")
            row.status = "duplicate"

    async def _resolve_account_id(self, account_name: str) -> uuid.UUID | None:
        """Map a CSV account_name back to an Account.id. Case-insensitive
        exact match; for fuzzier matching, the user should use the Account
        bulk-import flow first to create accounts, then run Contact / Lead
        imports.

        MEMOISED per service instance (2026-09-09). A real contacts file names
        the same company on many rows — 3,042 contacts across 1,001 accounts —
        and this ran once per ROW, so a commit spent a third of its queries
        asking the same question. The cache lives on the instance, which is
        built per request, so it cannot go stale across imports; within one
        commit an account cannot appear or vanish, because the whole commit is
        one transaction.

        A MISS is cached too (as None): the unmatched-name case is the one that
        repeats most — a company nobody has migrated yet is named by every
        contact who works there.
        """
        key = account_name.strip().lower()
        if key in self._account_id_cache:
            return self._account_id_cache[key]
        stmt = (
            select(Account.id)
            .where(Account.org_id == self.org_id)
            .where(Account.is_deleted.is_(False))
            .where(func.lower(Account.name) == account_name.lower())
            .limit(1)
        )
        if self.is_region_scoped:
            stmt = stmt.where(self.region_predicate(Account.region_id))
        found = (await self.session.execute(stmt)).scalar_one_or_none()
        self._account_id_cache[key] = found
        return found

    async def _resolve_region_id(
        self,
        region: str | None,
        country: str | None = None,
        *,
        allow_blank: bool = False,
    ) -> uuid.UUID | None:
        """Resolve a CSV `region` (code or name, case-insensitive) to a region id.

        Falls back to the actor's own region when the column is absent. This
        exists because taking the region from the actor unconditionally
        SILENTLY mis-assigned every row: a leadership admin importing a
        multi-region export had every lead land in their own region, which then
        governs who can ever see it (Iron Rule 4). A named region that does not
        resolve is refused rather than quietly defaulted.
        """
        from src.models.region import Region

        wanted = (region or "").strip()
        if not wanted:
            # DERIVED FROM THE COUNTRY, when the file states no region (org,
            # 2026-09-09). Dynamics has no Region field — only `Address 1:
            # Country/Region` — so the org made its regions its countries, and
            # an ACCOUNT file maps that column to `country` (it has a field of
            # its own for it). Without this the account carried its real
            # country and the importer's region, which is how 1,001 accounts
            # landed in one territory.
            #
            # Nothing is invented: this resolves ONLY against regions the org
            # created itself, by code or name. A country with no region of that
            # name falls through to the actor default exactly as before.
            derived = await self._region_from_country(country)
            if derived is not None:
                return derived
            if allow_blank:
                # NOTHING, rather than the importing user's own region (0077).
                # The account import passes this: a territory the file does not
                # state is unknown, and 1,001 accounts inheriting one admin's
                # region reads as a statement about the whole book. A blank is
                # a visible gap somebody can fill; a guess is not findable.
                return None
            if self.actor.region_id is None:
                raise Validation(
                    "This import needs a region: either add a `region` column "
                    "(region code or name) or sign in with a default region.",
                )
            return self.actor.region_id
        rid = (
            await self.session.execute(
                select(Region.id)
                .where(Region.org_id == self.org_id)
                .where(
                    (func.lower(Region.code) == wanted.lower())
                    | (func.lower(Region.name) == wanted.lower())
                )
                .limit(1)
            )
        ).scalar_one_or_none()
        if rid is None:
            raise Validation(f"Region not found: {wanted!r}.")
        # Iron Rule 4 write-side: a region-scoped actor cannot import INTO
        # another region, even by naming it in the file. The entity services
        # enforce this too; failing here gives the reviewer the row number.
        if not self.region_allows(rid):
            raise Validation(
                f"Region {wanted!r} is outside your region — you cannot import "
                "records into it.",
            )
        return rid

    async def _lead_region_id(
        self, data: dict[str, Any], *, branch: str,
    ) -> uuid.UUID | None:
        """The region for an imported lead, or NONE when it is genuinely unknown.

        Precedence, narrowest first — so nothing derived can override something
        the file actually said:

          1. the `region` column, if stated. A STATED value that does not
             resolve is still REFUSED, not replaced: the file asserted
             something specific and we could not honour it;
          2. the region of the ACCOUNT this lead names. A lead in a different
             region from its own company is a record two territories both think
             is theirs;
          3. the COUNTRY column, if the file carried one. Resolve-or-blank,
             NEVER refuse (2026-11-17, pending.md §5): a country says where
             the company is, not which territory books the work, so a value we
             cannot place leaves the region unknown instead of throwing the row
             away. This is the step that stops `USA` failing at commit on a
             lead while the same cell imports fine on an account;
          4. **NOTHING** — a net-new-company lead has no account to inherit
             from, neither has one whose account carries no region, and no
             country was given or none matched.

        Step 3 SUPERSEDES THE 2026-08-20 RULING (org, 2026-09-09). That ruling
        made a missing region default to the importer's own, then to "US",
        which beat refusing an entire file — but it put 803 migrated leads in a
        territory nobody chose, and a wrong region is invisible in the data in a
        way an empty one is not. NULL says "unknown" and means it.

        The cost, stated: a region-less lead is invisible to region-scoped
        roles (`pre_sales`, `restricted_partner`) because NULL equals nothing
        in SQL. That is the intended direction — fail closed, never surface a
        record in a territory that may not own it. `sales_rep` and
        `sales_manager` read org-wide (2026-08-12) and still see them.

        Import-only: `LeadCreate` still requires a region.
        """
        stated = (data.get("region") or "").strip()
        if stated:
            # Refuses an unresolvable named region, as it always has.
            return await self._resolve_region_id(stated)

        if branch == "existing_account":
            from src.models.account import Account

            matched = await self._resolve_account_id(
                (data.get("account_name") or "").strip(),
            )
            if matched is not None:
                account_region = await self._region_of_account(matched)
                if account_region is not None:
                    return account_region

        # The country column. Tried LAST so nothing derived can override
        # something the file actually stated, and returning None when it does
        # not match — never raising, which is the whole point of the change.
        return await self._region_from_country(data.get("country"))

    async def _ensure_account_id(
        self, account_name: str, *, region_id: uuid.UUID, data: dict[str, Any],
    ) -> uuid.UUID:
        """The account with this name, CREATING it when we do not have it.

        Org decision 2026-08-20: an imported lead naming an account we have
        never heard of used to be refused ("Import accounts first"), which made
        a two-column lead file a two-step chore and pushed people back to
        spreadsheets. Now the account is created and the lead is attached to it.

        Two things this is careful about:
          - It goes through `AccountService.create`, so the new account gets the
            same validation, audit row and defaults as one typed into the form
            (rule 12 — no second creation path).
          - The new account takes the LEAD's region, not a global default. An
            account and its own lead sitting in different regions would be
            visible to different people (Iron Rule 4), which reads as data
            going missing.

        Find-or-create, not create: two rows in one file naming the same new
        company produce ONE account, because the first row's insert is flushed
        into this session before the second row resolves.
        """
        existing = await self._resolve_account_id(account_name)
        if existing:
            return existing
        from src.schemas.account import AccountCreate

        acct = await AccountService(self.session, self.actor).create(
            AccountCreate(name=account_name, region_id=region_id),
        )
        # `AccountService.create` owns the new account to the ACTOR, which for
        # an import is the ops user who uploaded the file — the exact outcome
        # `_resolve_owner_id` and `AccountService.reassign` were both written to
        # prevent ("left imported records stuck on the importer"). The row named
        # an owner for the lead; the account created to hold that lead belongs
        # to the same person. Same shared FK guard, via the same helper.
        await self._apply_owner(acct, data)
        await self.session.flush()
        await self.write_audit(
            action="bulk_import.account_auto_created",
            entity_type="accounts",
            entity_id=acct.id,
            context={"name": account_name, "reason": "named by an imported lead"},
        )
        # Written THROUGH the cache. `_resolve_account_id` memoises misses too
        # (the repeated-unknown-company case is the common one), so without
        # this the second row naming the same new company would read the cached
        # None and create a second account — turning a cache into a duplicate
        # factory. The flush above is what makes the id real.
        self._account_id_cache[account_name.strip().lower()] = acct.id
        self._account_region_cache[acct.id] = region_id
        return acct.id

    async def _region_of_account(
        self, account_id: uuid.UUID,
    ) -> uuid.UUID | None:
        """An account's region, memoised for the life of the request.

        Asked once per imported lead and per imported deal since the org made
        the record follow its customer's territory — and a file names the same
        company on many rows, so this was one query per ROW for an answer that
        cannot change inside the commit's transaction.
        """
        from src.models.account import Account

        if account_id in self._account_region_cache:
            return self._account_region_cache[account_id]
        found = (
            await self.session.execute(
                select(Account.region_id).where(Account.id == account_id)
            )
        ).scalar_one_or_none()
        self._account_region_cache[account_id] = found
        return found

    async def _resolve_owner_id(self, data: dict[str, Any]) -> uuid.UUID | None:
        """Thin delegate — the implementation moved to `TenantScopedService`
        (2026-08-21) so the Dynamics migration resolves owners the SAME way
        instead of stamping the importing admin on every record. Kept as a
        private alias because this service's call sites read better with it.

        MEMOISED here rather than in the shared resolver: an import repeats a
        handful of owners across thousands of rows (the org's export names 19
        people across 4,000 records), whereas the other callers resolve one
        owner once and would carry the cache for nothing. Keyed on the two
        columns the resolver actually reads.
        """
        key = "".join((
            (data.get("owner_email") or "").strip().lower(),
            (data.get("owner_name") or data.get("owner") or "").strip().lower(),
        ))
        if not key.strip(""):
            return None
        if key in self._owner_id_cache:
            return self._owner_id_cache[key]
        found = await self.resolve_owner_id(data)
        self._owner_id_cache[key] = found
        return found

    async def list_jobs(self, *, limit: int = 50) -> list[BulkImportJob]:
        """Recent imports: your own, or every one in the org for an admin.

        This used to be org-wide for ANY authenticated user, which is a wider
        read than anybody asked for — a job row carries the uploaded file's
        contents, so one rep could page through another rep's spreadsheet.
        """
        stmt = (
            select(BulkImportJob)
            .where(BulkImportJob.org_id == self.org_id)
            .order_by(BulkImportJob.uploaded_at.desc())
            .limit(limit)
        )
        if not self._may_oversee_all_jobs():
            stmt = stmt.where(
                BulkImportJob.uploaded_by_user_id == self.actor.user_id
            )
        return list((await self.session.execute(stmt)).scalars().all())

    async def get_job(self, job_id: uuid.UUID) -> BulkImportJob:
        """One job, if it is yours or you are an admin.

        `commit_job` calls this and then `_assert_may_import`, so the ownership
        check here is what keeps a foreign job out of every downstream path
        rather than only out of the list.
        """
        j = (
            await self.session.execute(
                select(BulkImportJob)
                .where(BulkImportJob.org_id == self.org_id)
                .where(BulkImportJob.id == job_id)
            )
        ).scalar_one_or_none()
        if j is None:
            raise NotFound("Bulk import job not found.")
        if (
            not self._may_oversee_all_jobs()
            and j.uploaded_by_user_id != self.actor.user_id
        ):
            raise NotFound("Bulk import job not found.")
        return j

    async def delete_job(self, job_id: uuid.UUID) -> None:
        """Remove one import job from the history.

        The list is a record of uploads, and a working week of retries makes it
        unreadable — so whoever may triage a job may also clear it (org request
        2026-08-20). `get_job` + `_assert_may_manage` mean that is your own
        upload, or any upload if you are an admin.

        THREE things this deliberately does NOT do:

          - it does not touch the records the import CREATED. `committed_entity_id`
            is a plain column with no foreign key, so the leads stay exactly where
            they are; deleting the receipt is not undoing the purchase. (Removing
            an imported lead is the recycle bin's job, where it is reversible.)
          - it does not lose the trail. `audit_logs` carries no FK to this table
            and the deletion writes its own row BEFORE the delete, so
            "who imported what, and when" survives the tidy-up — the same
            arrangement the recycle-bin purge uses.
          - it does not need to delete the rows by hand: `bulk_import_rows.job_id`
            is ON DELETE CASCADE, so the DATABASE is the policy (rule 13) and a
            missed cleanup cannot leave orphan rows behind.
        """
        job = await self.get_job(job_id)
        self._assert_may_manage(job)
        await self.write_audit(
            action="bulk_import.job_deleted",
            entity_type="bulk_import_jobs",
            entity_id=job.id,
            context={
                "entity_type": job.entity_type,
                "file_name": job.file_name,
                "total_rows": job.total_rows,
                "rows_committed": job.rows_committed,
                # Says plainly that the imported records are still there, so a
                # reader of the trail cannot mistake this for an undo.
                "imported_records_kept": True,
            },
        )
        await self.session.delete(job)
        await self.session.flush()

    async def list_rows(
        self, job_id: uuid.UUID, *, status: str | None = None, limit: int = 500,
    ) -> list[BulkImportRow]:
        await self.get_job(job_id)  # tenancy check
        stmt = (
            select(BulkImportRow)
            .where(BulkImportRow.org_id == self.org_id)
            .where(BulkImportRow.job_id == job_id)
            .order_by(BulkImportRow.row_number.asc())
            .limit(limit)
        )
        if status:
            stmt = stmt.where(BulkImportRow.status == status)
        return list((await self.session.execute(stmt)).scalars().all())

    # ── Review ───────────────────────────────────────────────────────────

    async def review_row(
        self, row_id: uuid.UUID, *, accept: bool,
    ) -> BulkImportRow:
        # Fetch row + job (tenancy enforced via the job.org_id check below).
        row, job = await self._get_row_with_job(row_id)
        # Gated on the JOB: whoever may import leads may triage a lead import,
        # and it has to be their own upload (or they are an admin). Checked
        # after the load because both facts belong to the job, not the request.
        self._assert_may_manage(job)
        if row.status not in ("pending_review", "duplicate"):
            raise Validation(
                f"Row {row.row_number} is in status {row.status!r}; can only review pending_review / duplicate.",
            )
        prior = row.status
        row.status = "accepted" if accept else "rejected"
        # Update job counters atomically.
        await self._recount_job(job)
        await self.write_audit(
            action="bulk_import.row_reviewed",
            entity_type="bulk_import_rows",
            entity_id=row.id,
            context={"job_id": str(job.id), "prior": prior, "new": row.status},
        )
        return row

    async def bulk_review(
        self, job_id: uuid.UUID, *, accept_all_pending: bool = False, accept_duplicates: bool = False,
    ) -> dict[str, int]:
        """Bulk-accept all pending_review rows (and optionally duplicates).
        Rejected rows are left alone. Useful when the reviewer scanned
        a clean upload and just wants to flip everything green."""
        job = await self.get_job(job_id)
        self._assert_may_manage(job)
        affected = {"accepted": 0}
        stmt = (
            select(BulkImportRow)
            .where(BulkImportRow.org_id == self.org_id)
            .where(BulkImportRow.job_id == job.id)
        )
        rows = list((await self.session.execute(stmt)).scalars().all())
        for r in rows:
            if accept_all_pending and r.status == "pending_review":
                r.status = "accepted"; affected["accepted"] += 1
            elif accept_duplicates and r.status == "duplicate":
                r.status = "accepted"; affected["accepted"] += 1
        await self._recount_job(job)
        return affected

    async def _get_row_with_job(self, row_id: uuid.UUID) -> tuple[BulkImportRow, BulkImportJob]:
        stmt = (
            select(BulkImportRow, BulkImportJob)
            .join(BulkImportJob, BulkImportJob.id == BulkImportRow.job_id)
            .where(BulkImportRow.id == row_id)
            .where(BulkImportJob.org_id == self.org_id)
        )
        result = (await self.session.execute(stmt)).first()
        if result is None:
            raise NotFound("Row not found.")
        return result[0], result[1]

    async def _recount_job(self, job: BulkImportJob) -> None:
        counts_q = (
            select(BulkImportRow.status, func.count())
            .where(BulkImportRow.org_id == self.org_id)
            .where(BulkImportRow.job_id == job.id)
            .group_by(BulkImportRow.status)
        )
        bands: dict[str, int] = {r[0]: int(r[1]) for r in (await self.session.execute(counts_q)).all()}
        job.rows_pending_review = bands.get("pending_review", 0) + bands.get("duplicate", 0)
        job.rows_accepted       = bands.get("accepted", 0)
        job.rows_rejected       = bands.get("rejected", 0)
        job.rows_committed      = bands.get("committed", 0)
        job.rows_failed         = bands.get("failed", 0)

    # ── Commit ───────────────────────────────────────────────────────────

    async def commit_job(
        self, job_id: uuid.UUID, *, limit: int | None = None,
    ) -> dict[str, int]:
        """Materialise accepted rows into real entities. Per-row failures
        don't abort the job — they flip the row to status=failed with the error
        captured. Returns counts, plus how many rows are still waiting.

        CHUNKABLE since 2026-09-09, because a real migration does not fit in
        one HTTP request. A commit costs ~12-18 ms per row (three inserts and
        two guard reads each, and the guards run on a per-row service so they
        cannot be memoised away), so the org's 1,001 accounts took ~16 s and
        its 3,042 contacts ~50 s — against a 15-second client timeout. The
        accounts import "failed" in the browser while every row landed, which
        is the worst way to lose confidence in an importer.

        `limit` commits at most that many rows and reports `remaining`. The
        caller loops until `remaining` is 0, which keeps every request short,
        gives the user progress instead of a spinner, and survives whatever
        idle timeout sits in front of the API. Called without `limit` it
        behaves exactly as before — every accepted row, one request — so the
        existing tests and any script keep working.
        """
        job = await self.get_job(job_id)
        self._assert_may_manage(job)
        job.status = "committing"
        await self.session.flush()

        stmt = (
            select(BulkImportRow)
            .where(BulkImportRow.org_id == self.org_id)
            .where(BulkImportRow.job_id == job.id)
            .where(BulkImportRow.status == "accepted")
            .order_by(BulkImportRow.row_number.asc())
        )
        if limit is not None:
            stmt = stmt.limit(max(1, limit))
        accepted_rows = (await self.session.execute(stmt)).scalars().all()

        committed = 0
        failed = 0
        for r in accepted_rows:
            # Each row commits inside its own SAVEPOINT. Catching the exception
            # is not enough on its own: a DATABASE error (a unique-index
            # violation, an FK violation) aborts the whole transaction, so
            # without a savepoint to roll back to, row 3's failure would take
            # rows 4..N down with it AND leave the session unusable — the job
            # could not even write its own audit row. Per-row isolation is the
            # documented contract of this method, so it has to be real.
            try:
                async with self.session.begin_nested():
                    if job.entity_type == "account":
                        new_id = await self._commit_account(r.raw_data)
                    elif job.entity_type == "contact":
                        new_id = await self._commit_contact(r.raw_data)
                    elif job.entity_type == "lead":
                        new_id = await self._commit_lead(r.raw_data)
                    elif job.entity_type == "opportunity":
                        new_id = await self._commit_opportunity(
                            r.raw_data,
                            # The uploader's own statement (0078), carried from
                            # the job because an opportunity import commits
                            # after its review step.
                            promise_open=job.promise_open_deals,
                        )
                    else:
                        raise Validation(f"Unknown entity_type {job.entity_type!r}.")
                r.committed_entity_id = new_id
                r.status = "committed"
                committed += 1
            except Exception as exc:
                r.status = "failed"
                r.validation_error = self._row_error(exc)
                failed += 1

        # FLUSHED FIRST. The session is autoflush=False, and a row's status is
        # set AFTER its savepoint closes — so the last row's "committed" is
        # still sitting unflushed here while every earlier one was pushed out
        # by the NEXT row's savepoint. Counting before this flush reported
        # `remaining` one too high (8 of 12 after committing 5), which would
        # have made the client's final pass commit nothing and stop on its
        # own no-progress guard rather than on a real zero.
        await self.session.flush()

        # Still-accepted rows after this pass. Counted BEFORE the job is
        # marked committed, because that is the flag the caller loops on — and
        # a job that says "committed" while rows are still queued would end the
        # loop halfway through the file.
        remaining = int(
            (
                await self.session.execute(
                    select(func.count(BulkImportRow.id))
                    .where(BulkImportRow.org_id == self.org_id)
                .where(BulkImportRow.org_id == self.org_id)
            .where(BulkImportRow.job_id == job.id)
                    .where(BulkImportRow.status == "accepted")
                )
            ).scalar_one()
            or 0
        )
        # A chunked run stays "committing" until the last chunk, so a job
        # interrupted halfway is visibly unfinished rather than looking done.
        job.status = "committing" if remaining else "committed"
        job.committed_at = datetime.now(UTC)
        # The session is autoflush=False (src/db/session.py), and `_recount_job`
        # counts by SELECT — so without this flush the LAST row's status change
        # is still sitting in the session and the job reports one row in its
        # previous band. Observed: three rows all failed, job said "1 accepted,
        # 2 failed". Earlier rows only looked right because the next iteration's
        # SAVEPOINT happened to flush them.
        await self.session.flush()
        await self._recount_job(job)
        await self.write_audit(
            action="bulk_import.committed",
            entity_type="bulk_import_jobs",
            entity_id=job.id,
            context={
                "committed": committed, "failed": failed, "remaining": remaining,
            },
        )
        return {
            "committed": committed, "failed": failed, "remaining": remaining,
        }

    @staticmethod
    def _row_error(exc: Exception) -> str:
        """A reviewer-readable reason for a failed row.

        A raw IntegrityError dumps the SQL, the bind parameters and a
        sqlalche.me link into a UI field — unreadable, and it leaks internals.
        The one constraint an importer hits routinely gets a sentence instead.
        """
        from pydantic import ValidationError as PydanticError
        from sqlalchemy.exc import IntegrityError

        # A Pydantic dump is five lines of model path, a URL and a repr of the
        # whole payload. The reviewer needs the FIELD and the RULE - that is
        # what makes the failed-rows download actionable rather than an
        # invitation to re-upload and hope.
        if isinstance(exc, PydanticError):
            parts = [
                f"{'.'.join(str(x) for x in e['loc']) or 'row'}: {e['msg']}"
                for e in exc.errors()[:4]
            ]
            more = len(exc.errors()) - len(parts)
            return "; ".join(parts)[:460] + (f" (+{more} more)" if more > 0 else "")

        if isinstance(exc, IntegrityError):
            detail = str(getattr(exc, "orig", exc))
            if "source_record" in detail:
                return (
                    "Already imported: another record in this org carries the "
                    "same source_system + source_record_id."
                )
            return f"Database rejected this row: {detail.splitlines()[0][:300]}"
        return str(exc)[:500]

    async def _commit_account(self, data: dict[str, Any]) -> uuid.UUID:
        from src.schemas.account import AccountCreate
        from src.services.industry_type_resolver import resolve_industry_type_id

        agreement_status, agreement_date, agreement_end_date = _agreement(
            data.get("agreement_status"),
            data.get("agreement_date"),
            data.get("agreement_end_date"),
            division=session_division(self.session),
        )
        payload = AccountCreate(
            name=data["name"],
            # Either spelling fills both columns: the bare host where a
            # match needs it, the value as given where a person reads it.
            # A file with one web column loses nothing.
            domain=_bare_domain(data.get("domain") or data.get("website")),
            country=canonical_country(_opt(data.get("country"))),
            # The country doubles as the region source when the file states no
            # region — one Dynamics column, both fields — and when neither
            # says anything the region is left BLANK (0077) rather than taking
            # the importing user's.
            region_id=await self._resolve_region_id(
                data.get("region"), data.get("country"), allow_blank=True,
            ),
            industry_type_id=await resolve_industry_type_id(self.session, data.get("industry")),
            # Account fundamentals (migration 0044). The columns existed and
            # the form captured them, but this importer dropped them - so a
            # file carrying a phone number, a headquarters address or a revenue
            # band imported an account with none of it, and the mapping screen
            # had no honest reason to offer them. Everything goes through
            # AccountCreate, which owns the length bounds and the enum
            # coercion: an import cannot write a value the form would refuse.
            website=_opt(data.get("website") or data.get("domain")),
            phone=_opt(data.get("phone")),
            ownership=_opt(data.get("ownership")),
            employee_count=_whole(data.get("employee_count")),
            public_revenue_usd=_money(data.get("public_revenue_usd")),
            revenue_band=_revenue_band(data.get("revenue_band")),
            address_street1=_opt(data.get("address_street1")),
            address_street2=_opt(data.get("address_street2")),
            address_city=_opt(data.get("address_city")),
            address_state=_opt(data.get("address_state")),
            address_postal_code=_opt(data.get("address_postal_code")),
            description=_opt(data.get("description")),
            agreement_status=agreement_status,
            agreement_date=agreement_date,
            agreement_end_date=agreement_end_date,
        )
        acct = await AccountService(self.session, self.actor).create(payload)
        # Migration 0072. Until accounts carried a source key the ONLY dedup
        # was a `normalized_name` probe that filtered `is_deleted = FALSE`, so
        # a second upload of the same export created 1,019 duplicate accounts —
        # and a soft-deleted account did not even block a re-create.
        self._stamp_source(acct, data)
        self._backdate(acct, data)
        # The row named an owner. Without this the account belonged to whoever
        # uploaded the file - the exact "stuck on the importer" outcome
        # `_apply_owner` exists to prevent. The lead path had it; this one did
        # not, so an owner column on an account file was silently ignored.
        await self._apply_owner(acct, data)
        return acct.id

    async def _commit_contact(self, data: dict[str, Any]) -> uuid.UUID:
        # TWO different facts, and only one of them is a refusal.
        #
        # A BLANK company means "no company on record" -- 58% of a real
        # Dynamics contact export (1,771 of 3,044) -- and those people import
        # unparented. Refusing them dropped over half the file on the floor.
        #
        # A company that is NAMED but does not match is still refused: the file
        # asserted a link, and quietly unparenting the contact would discard a
        # fact the file stated. "We could not find it" and "there wasn't one"
        # need different answers.
        named_account = (data.get("account_name") or "").strip()
        acct_id: uuid.UUID | None = None
        unresolved_account: str | None = None
        if named_account:
            acct_id = await self._resolve_account_id(named_account)
            if not acct_id:
                # Imported UNLINKED rather than refused (org decision
                # 2026-09-08). Recorded, never silent — see below.
                unresolved_account = named_account
        c = await ContactService(self.session, self.actor).create(
            account_id=acct_id,
            # `data["first_name"]` raised a KeyError when the column was not
            # mapped at all, which reached the reviewer as a mysterious failed
            # row — and a BLANK cell wrote "" into a NOT NULL column, so the
            # contact imported with the empty string as its name. Both are
            # absence, and since 0075 absence is NULL. `ContactService.create`
            # refuses a row with no name AND no email.
            first_name=_opt(data.get("first_name")),
            last_name=_opt(data.get("last_name")),
            # Nullable since migration 0066 (1,648 real contacts arrived with a
            # company and a phone but no address). `data["email"]` raised a
            # KeyError here when the column was simply not mapped, which read
            # to the reviewer as a mysterious failed row.
            email=_opt(data.get("email")),
            phone=_opt(data.get("phone")),
            title=_opt(data.get("title")),
            linkedin_url=_opt(data.get("linkedin_url")),
            notes=_opt(data.get("notes")),
        )
        # Not passed to `create`: assigning a contact to someone else there is
        # manager+, and sales_ops - who runs imports - is not in that set. The
        # shared FK guard inside `_apply_owner` still refuses an out-of-org or
        # deactivated owner, so this widens who can import, not who can own.
        await self._apply_owner(c, data)
        # Migration 0072 — what 0066 asked for and left undone. Contact dedup
        # ran on EMAIL, and 0066 made email optional, so the 10% of real
        # contacts with no address fell back to
        # (first_name, last_name, account_id) and two different "John Smith" at
        # one account collapsed into a single row.
        self._stamp_source(c, data)
        self._backdate(c, data)
        if unresolved_account is not None:
            # The company the FILE asserted, kept where it can be acted on.
            #
            # Nothing here is a guess: we do not create the account (a contacts
            # file must not invent companies — one typo would spawn a second
            # account and quietly reparent half the file to it), and we do not
            # fuzzy-match it onto a similar name. We record the string and
            # attach the person, so the operator can decide which it was.
            await self.write_audit(
                action="bulk_import.contact_account_unresolved",
                entity_type="contacts",
                entity_id=c.id,
                context={
                    "named_account": unresolved_account[:255],
                    "effect": "contact imported with no account",
                    "why": (
                        "no account in this org matches that name; it may be a "
                        "misspelling of one we hold, or a company we do not"
                    ),
                },
            )
        return c.id

    def _decimal(self, raw: str | None) -> Decimal | None:
        """Parse a money column tolerantly. Strips thousands separators and a
        leading currency symbol, since real exports carry "$1,250,000.00".
        An unparseable value returns None (no amount) rather than 0 — a zero
        would be a FALSE fact that also trips the stage value-gate.

        Delegates to the module-level `_money` so the account and opportunity
        paths cannot drift apart on what a number means (rule 12).
        """
        return _money(raw)

    def _stamp_source(self, entity: Any, data: dict[str, Any]) -> None:
        """Record import provenance on the new row (0055 leads/opportunities,
        0072 accounts/contacts — all four entities now). Both columns or
        neither: a half-set pair sits OUTSIDE the partial unique index, so the
        row looks provenanced to a human and is invisible to the database
        constraint, which is the worst of both.

        Entity-agnostic on purpose — one stamping rule for four committers, so
        they cannot drift on what a source key means (rule 12)."""
        system = (data.get("source_system") or "").strip()
        record_id = (data.get("source_record_id") or "").strip()
        if system and record_id:
            entity.source_system = system[:64]
            entity.source_record_id = record_id[:128]

    async def _opportunity_region_id(
        self, data: dict[str, Any], account_id: uuid.UUID | None,
    ) -> uuid.UUID | None:
        """A deal's region: its own column if stated, else ITS ACCOUNT'S.

        Org, 2026-09-09: "the opps region should be populated by the acc it is
        in". A deal is worked in the territory that owns the customer, and the
        Dynamics opportunity export carries no region column at all — so
        without this every imported deal took the region of whoever ran the
        import, exactly as 1,001 accounts did.

        `opportunities.account_id` is NOT NULL and the importer refuses a row
        whose customer it cannot match ("a deal without a customer is not a
        deal"), so the account is always there and this always resolves. The
        actor fallback below is unreachable in practice and kept only so a
        future nullable `account_id` degrades rather than crashes.

        A STATED region still wins. The account is a sensible default, not a
        correction: if the file says which territory books the deal, the file
        knows something we do not — and an unresolvable stated value is still
        refused rather than quietly replaced by the account's.
        """
        from src.models.account import Account

        if (data.get("region") or "").strip():
            return await self._resolve_region_id(data.get("region"))
        if account_id is not None:
            account_region = await self._region_of_account(account_id)
            if account_region is not None:
                return account_region

        # The country column, if the file carried one (2026-11-17, pending.md
        # §5). Same rule as the lead path: resolve-or-blank, never refuse. A
        # D365 opportunity export carries no region column, so before this the
        # `Country/Region` header was aliased onto `region` and an unresolvable
        # spelling failed the row at commit after the preview had counted it.
        country_region = await self._region_from_country(data.get("country"))
        if country_region is not None:
            return country_region

        # NO REGION (0076). Not the importer's, not a default: an unmatched
        # customer or a region-less one leaves the territory genuinely unknown,
        # and NULL says so. Invisible to region-scoped roles, which is the
        # point — a record whose territory nobody knows must not surface in a
        # territory that may not own it.
        return None

    async def _region_from_country(
        self, country: str | None,
    ) -> uuid.UUID | None:
        """The region a COUNTRY value names, or None.

        Tried twice, because a sheet and a region list rarely agree on
        spelling: the value AS WRITTEN, then its canonical country name. The
        org's export says "Korea, Republic of" and its region is "Korea
        (South)" — only the second attempt matches — while "Middle East" is
        not a country at all and only the first does.

        Deliberately NOT a mapping table: there is no rule here about which
        country belongs to which sales region, only a lookup against regions
        the org created. An org that has not made its regions countries gets
        None from this and the old behaviour.
        """
        from src.models.region import Region
        from src.services.countries import canonical_country

        raw = (country or "").strip()
        if not raw:
            return None
        candidates = [raw]
        canon = canonical_country(raw)
        if canon and canon.lower() != raw.lower():
            candidates.append(canon)
        for value in candidates:
            rid = (
                await self.session.execute(
                    select(Region.id)
                    .where(Region.org_id == self.org_id)
                    .where(
                        (func.lower(Region.code) == value.lower())
                        | (func.lower(Region.name) == value.lower())
                    )
                    .where(Region.is_active.is_(True))
                    # Region CODES are unique WITHIN AN ORG; names are not. Two
                    # regions sharing a name is a configuration mistake rather
                    # than a normal state, but an arbitrary pick between them
                    # would put records in a territory nobody chose and vary
                    # between runs — so the choice is at least deterministic.
                    #
                    # The org predicate above is what makes that reasoning hold
                    # at all now: without it, `.order_by(code).limit(1)` would
                    # deterministically pick ANOTHER TENANT's region whenever
                    # two customers used the same code.
                    .order_by(Region.code)
                    .limit(1)
                )
            ).scalar_one_or_none()
            if rid is not None:
                return rid
        return None

    async def _region_plan(
        self, entity_type: str, proposed: dict[str, str], rows: list[dict[str, Any]],
    ) -> dict[str, Any] | None:
        """Where each row's region will come from — stated before the import.

        Three sources, and the preview names which one applies to how many
        rows:

          `from_file`   — the row states a region and it resolves;
          `unresolved`  — the row states one we do not hold. Already refused at
                          commit; counted here so it is visible first;
          `left_blank`  — the row states nothing and its country names no
                          region we hold, so the record carries NO territory.

        `left_blank` is the number that matters, and it used to be
        `from_actor`: those rows inherited the region of whoever ran the
        import, which put 1,001 migrated accounts in one territory and read,
        in every regional report, as a statement about the whole book. The org
        ruled twice that an unstated region must stay empty (0076 for leads and
        deals, 0077 for accounts) — a blank is a visible gap somebody can fill,
        a guess is not findable.

        Still reported, because the consequence is real: a region-less record
        is invisible to region-scoped roles, and for an ACCOUNT that extends to
        its contacts.

        None for contacts: a contact has no region of its own and inherits
        scope through its account.
        """
        if entity_type == "contact" or "region" not in proposed.values():
            if entity_type == "contact":
                return None
        from src.models.region import Region

        actor_region = None
        if self.actor.region_id is not None:
            actor_region = (
                await self.session.execute(
                    select(Region.name)
                    .where(Region.org_id == self.org_id)
                    .where(Region.id == self.actor.region_id)
                )
            ).scalar_one_or_none()

        # The header the user mapped to `region`, if any.
        col = next((h for h, f in proposed.items() if f == "region"), None)
        stated = [
            (r.get(col) or "").strip() for r in rows
        ] if col else []
        wanted = {v.lower() for v in stated if v}
        known: set[str] = set()
        if wanted:
            known = {
                str(v).lower()
                for row in (
                    await self.session.execute(
                        select(Region.code, Region.name)
                        .where(Region.org_id == self.org_id)
                        .where(
                            func.lower(Region.code).in_(wanted)
                            | func.lower(Region.name).in_(wanted)
                        )
                    )
                ).all()
                for v in row
            }
        from_file = sum(1 for v in stated if v and v.lower() in known)
        unresolved = sorted(
            {v for v in stated if v and v.lower() not in known}
        )[:10]

        # Rows with no region of their own, split by whether their COUNTRY
        # names a region the org holds. Counted separately because the two are
        # different facts: one lands where the data says, the other lands on
        # the person running the import.
        country_col = next(
            (h for h, f in proposed.items() if f == "country"), None,
        )
        blank_rows = [
            r for r in rows if not (r.get(col) or "").strip()
        ] if col else list(rows)
        from_country = 0
        if country_col:
            for r in blank_rows:
                if await self._region_from_country(r.get(country_col)):
                    from_country += 1
        return {
            "column": col,
            "from_file": from_file,
            "unresolved_values": unresolved,
            # Derived from the country column — the org's regions ARE its
            # countries since 2026-09-09.
            "from_country": from_country,
            "country_column": country_col,
            # LEFT BLANK. Was `from_actor` until 0077, when the org said for
            # the second time that a region it has not stated must not be
            # filled in: "the blank region of accounts is being autopopulated
            # by the system, i asked to leave it blank right?". Renaming the
            # field rather than keeping the old name with new meaning, because
            # a client still reading `from_actor` would print a sentence that
            # is now false — and copy contradicting the server is worse than
            # no copy.
            "left_blank": len(blank_rows) - from_country,
            # Kept for the message only: "these rows would have gone to X"
            # explains what changed, and it is what the reader is checking.
            "actor_region": actor_region,
        }

    async def _currency_or_region_default(
        self, raw: str | None, region_id: uuid.UUID,
    ) -> str:
        """A currency CODE for a column that cannot be null.

        `opportunities.tcv_currency` is NOT NULL, so a blank cell needs a real
        answer. The region's own `default_currency` is that answer: it is a
        value the org declared for the place this deal lives, not a guess. The
        previous hardcoded "USD" was a guess, and for an INR region it
        overstates every blank-currency deal by ~80x once FX converts it.
        """
        from src.models.region import Region

        code = _currency(raw)
        if code:
            return code
        default = (
            await self.session.execute(
                select(Region.default_currency)
                .where(Region.org_id == self.org_id)
                .where(Region.id == region_id)
            )
        ).scalar_one_or_none()
        if not default:
            raise Validation(
                "This row has no currency and its region declares no default "
                "currency. Add a Currency column, or set the region's default "
                "in Settings.",
            )
        return default

    def _backdate(self, entity: Any, data: dict[str, Any]) -> None:
        """Date the record from when the SOURCE created it, not from now.

        Entity-agnostic, beside `_stamp_source`, for the same reason: one rule
        for four committers so they cannot drift.

        `created_at` normally means "when this row entered our system", and
        that fact is not lost — the create audit row carries the real import
        moment and `audit_logs` is append-only. So both questions stay
        answerable: the record shows its true age, the trail shows when we got
        it. Without this, a five-year-old account imports as new and every
        ageing rule, date sort and "recently created" view is wrong for the
        whole imported book.

        Silent when there is nothing usable: `parse_source_created` returns
        None for a blank, an unparseable value or a FUTURE date, and the row
        then keeps the import timestamp it would have had. A creation stamp is
        provenance, not business data — losing the record over it would be the
        wrong trade.
        """
        apply_source_created(entity, parse_source_created(data.get("source_created_at")))

    async def _apply_owner(self, entity: Any, data: dict[str, Any]) -> None:
        """Set the owner from `owner_email` when the column is present.

        Written directly + audited rather than through LeadService.reassign:
        reassign is a business event ("this lead changed hands") that notifies
        and records a prior owner, and neither is true of a row that has just
        been created. The FK is still guarded by the shared
        `assert_assignable_owner`, so an out-of-org or deactivated owner is
        refused exactly as it would be anywhere else.
        """
        owner_id = await self._resolve_owner_id(data)
        if owner_id is None or owner_id == entity.owner_user_id:
            return
        await self.assert_assignable_owner(owner_id)
        entity.owner_user_id = owner_id

    async def _resolve_lead_subjects(
        self, rows: list[dict[str, Any]],
    ) -> dict[int, str]:
        """`{row_number: the subject this lead will be created under}`.

        A Dynamics "Topic" is a category, not a name: in the org's export 151
        leads are called "AI", 64 "Microservices", 61 "Imagine23 Booth List".
        Lead names are unique ORG-WIDE (`LeadService._assert_subject_unique`,
        2026-08-12, so the list cannot show two identical rows), so only the
        first of each topic could ever import — 476 leads were refused on that
        alone. The org's resolution (2026-08-21) is to compose: "AI" becomes
        "AI — Patti Kolodziejczyk".

        COMPOSED ONLY WHERE THE TOPIC COLLIDES, which is the part that took two
        attempts. Composing every imported lead was the first cut, and it broke
        the contract every OTHER importer relies on — a rep uploading a
        twenty-row trade-show list with perfectly good distinct subjects got all
        twenty renamed. Twelve existing tests said so. A migration's problem
        must not become everyone's rename.

        So a unique topic is left EXACTLY as the file wrote it, and only a
        topic that cannot stand alone is anchored.

        ORDER-INDEPENDENT, which is why it is decided here for the whole file
        rather than row by row. Two rules:

        ONE rule: a topic appearing MORE THAN ONCE in this file is composed on
        every one of those rows, including the first. Sequential "compose it if
        it clashes with something already seen" would leave the first "AI" bare
        and anchor the other 150, which reads as arbitrary and changes if the
        sheet is sorted differently.

        A topic the ORG ALREADY HOLDS is deliberately NOT composed, and that
        cost an attempt to work out. Composing it looks right — the row is
        otherwise a guaranteed duplicate — but it breaks IDEMPOTENCY, which
        matters more: upload a file once and the topic is unique, so the lead
        is created bare; upload the SAME file again and the topic is now held,
        so it composes to a different name and a second lead appears. A
        re-upload must create nothing, and the existing behaviour (report it as
        the duplicate it is) is correct.

        Within-file collisions are also all the migration needs: the 476
        refused leads collided with EACH OTHER inside one export, and a second
        run of that export composes every row identically, matches what run one
        created, and skips the lot.

        Resolved ONCE, before any row is stored, and written into the row. That
        is what makes the preview, the upload dedup and the commit agree BY
        CONSTRUCTION instead of by three copies of a rule staying in step —
        which failed twice in a single day on exactly this shape.
        """
        subjects: dict[int, str] = {}
        composed: dict[int, ComposedSubject] = {}
        seen: Counter[str] = Counter()

        for idx, row in enumerate(rows, start=1):
            c = compose_lead_subject(row)
            if not c.original:
                continue
            composed[idx] = c
            seen[c.original.strip().lower()] += 1

        for idx, c in composed.items():
            collides = seen[c.original.strip().lower()] > 1
            # `c.subject` is the anchored form; the bare topic otherwise. When
            # there was no party to anchor with, keep the topic — the branch
            # rule refuses that row anyway, and this must not invent a name.
            subjects[idx] = (
                c.subject if (collides and c.anchor) else c.original
            )[:SUBJECT_MAX].strip()
        return subjects

    async def _resolve_lead_contact_id(
        self, named: str | None, account_id: uuid.UUID | None,
    ) -> uuid.UUID | None:
        """An existing contact ON that account, by full name. Never guesses.

        The D365 lead export carries "Parent Contact for lead" as a display
        NAME, and 43% of the real rows leave it blank. Matched against
        `first_name || ' ' || last_name` on the lead's own account, and accepted
        only when EXACTLY ONE contact matches:

          * zero matches   -> None. The lead still imports; the contact is an
                              honest absence. Losing a whole lead because one
                              person's name is spelled differently would be a
                              far worse trade.
          * two or more    -> None, and AUDITED. Two people at one company can
                              legitimately share a name, and picking one would
                              silently attach the lead to the wrong human.

        Both skips are audited rather than silent, because "the name was there
        and we did not use it" is exactly the kind of quiet omission that gets
        discovered months later as "the import lost our contacts".
        """
        wanted = (named or "").strip()
        if not wanted:
            return None
        # WITH NO ACCOUNT, matched ORG-WIDE (org, 2026-09-09: "in leads, if a
        # lead has a primary contact also, allow it with a blank account").
        # This used to return None for those rows, so a Dynamics lead naming a
        # Parent Contact but no Parent Account lost the one field that says who
        # to call.
        #
        # The exactly-one rule below is what makes the wider search safe rather
        # than a guess — and it bites more often org-wide, which is correct: a
        # name shared by two people is genuinely ambiguous and is skipped with
        # an audit row, not resolved by preferring a row.
        full = func.lower(
            func.trim(Contact.first_name + " " + Contact.last_name)
        )
        stmt = (
            select(Contact.id)
            .where(Contact.org_id == self.org_id)
            .where(Contact.is_deleted.is_(False))
            .where(full == wanted.lower())
            .limit(2)
        )
        if account_id is not None:
            stmt = stmt.where(Contact.account_id == account_id)
        matches = (await self.session.execute(stmt)).scalars().all()
        if len(matches) == 1:
            return matches[0]
        scope = "on this account" if account_id is not None else "in this org"
        await self.write_audit(
            action="bulk_import.lead_contact_unresolved",
            entity_type="accounts",
            # No account to hang the audit row on when the lead has none. The
            # row still has to exist — "the name was there and we did not use
            # it" is exactly the quiet omission that gets found months later as
            # "the import lost our contacts".
            entity_id=account_id,
            context={
                "name": wanted[:255],
                "matches": len(matches),
                "scope": scope,
                "reason": (
                    f"no contact {scope} has that name"
                    if not matches
                    else f"two or more contacts {scope} share that name"
                ),
                "effect": "lead imported with no primary contact",
            },
        )
        return None

    async def _commit_lead(self, data: dict[str, Any]) -> uuid.UUID:
        from src.services.lead_service import LeadService

        branch = self._lead_branch(data)
        # Resolved ONCE, so the lead and the account created for it land in the
        # same region rather than in two.
        #
        # On the EXISTING-ACCOUNT branch the account's own region wins over the
        # default, for the reason the org gave for opportunities: the record
        # belongs where its company does. A lead sitting in a different region
        # from the account it names is a record two territories both think is
        # theirs. A STATED region column still wins over both.
        region_id = await self._lead_region_id(data, branch=branch)
        acct_id: uuid.UUID | None = None
        if branch == "existing_account":
            # An ACCOUNT still needs a region — `accounts.region_id` stayed NOT
            # NULL in 0076, deliberately: an account is the anchor every
            # region-scoped read hangs off, and a region-less one would be
            # invisible to the people who work its territory.
            #
            # So on this branch the region cannot be blank. When the lead has
            # none (the named account is not on file and is about to be
            # created), the account gets the ordinary fallback — its country if
            # that names a region, else the importer's — and the LEAD then
            # inherits that, because it sits where its company does. Blank
            # regions are for leads with no company at all.
            # BLANK IS ALLOWED HERE TOO since 0077. This used to fall back to
            # the importing user's region because `accounts.region_id` was NOT
            # NULL; now nothing on the import path invents a territory, and an
            # account created for a lead is the last place that did.
            account_region = region_id or await self._resolve_region_id(
                None, data.get("country"), allow_blank=True,
            )
            acct_id = await self._ensure_account_id(
                data["account_name"].strip(), region_id=account_region, data=data,
            )
            region_id = region_id or account_region

        qualification = self._parse_qualification(data)
        lead_svc = LeadService(self.session, self.actor)
        lead = await lead_svc.create(
            # Already resolved at upload. Composing here too would be a
            # second implementation of the same rule.
            subject=data["subject"],
            # `.get(...) or None` — the key may be ABSENT (no column, no
            # fallback) or present-but-blank, and both mean the same thing:
            # nobody recorded where this lead came from. `data["..."]` raised a
            # KeyError on the first case, which read to the reviewer as a
            # mysterious failed row rather than a missing source.
            source_channel=(data.get("source_channel") or "").strip() or None,
            region_id=region_id,
            source_sub_channel=data.get("source_sub_channel") or None,
            account_id=acct_id,
            # Attached on EITHER branch since 2026-09-09 — a net-new-company
            # lead may name a person we already know, and refusing that threw
            # away the one field that says who to call.
            #
            # The D365 export's "Parent Contact for lead" is a display NAME, so
            # it is resolved against contacts on this account (or org-wide when
            # the lead has none) and accepted only when EXACTLY ONE matches.
            # Ambiguity is audited and left unset, never resolved by preferring
            # the first row.
            primary_contact_id=await self._resolve_lead_contact_id(
                data.get("parent_contact_name"), acct_id,
            ),
            estimated_value=self._decimal(data.get("estimated_value")),
            # Was passed through RAW, so "US Dollar" reached a CHAR(3) column
            # and 486 rows died on StringDataRightTruncationError. Blank stays
            # NULL — on a LEAD that is documented to mean "inherit the region
            # default at convert time", which is a real answer rather than a
            # gap.
            currency=_currency(data.get("currency")),
            # Net-new-company fields, and `company_name` is now branch-GATED
            # rather than trusted to be empty.
            #
            # That comment used to say "the branch check above guarantees
            # company_name is empty there", and it stopped being true the
            # moment `_lead_branch` learned to accept the same company stated
            # twice (which is what a Dynamics export does for an
            # existing-account lead). The lead then stored an account_id AND a
            # company_name — the exclusive choice rule 11 makes in the form,
            # contradicted on the record it produced.
            #
            # On the existing-account branch the ACCOUNT is the company, so the
            # free-text copy is dropped: keeping it would leave two answers to
            # "who is this lead for", and the one that can drift is the text.
            company_name=(
                None if branch == "existing_account"
                else ((data.get("company_name") or "").strip() or None)
            ),
            contact_first_name=(data.get("contact_first_name") or "").strip() or None,
            contact_last_name=(data.get("contact_last_name") or "").strip() or None,
            contact_email=(data.get("contact_email") or "").strip() or None,
            contact_phone=(data.get("contact_phone") or "").strip() or None,
            contact_title=(data.get("contact_title") or "").strip() or None,
            description=(data.get("description") or "").strip() or None,
        )
        self._stamp_source(lead, data)
        self._backdate(lead, data)
        await self._apply_owner(lead, data)
        # Stage + gate decisions the file carried. Applied AFTER create so the
        # lead exists to audit against, and through LeadService so the gate
        # rules (both approved -> Qualified, a rejection closes it) are the same
        # ones the app itself uses.
        await lead_svc.apply_imported_qualification(
            lead,
            status=qualification["status"],
            mql_status=qualification["mql_status"],
            sql_status=qualification["sql_status"],
            source_ref="bulk_import",
        )
        await self.session.flush()
        # The RENAME, on the record.
        #
        # Composing mutates the lead's name, so "what was this called in
        # Dynamics?" has to stay answerable — otherwise the migration is lossy
        # in a way nobody can see. Written only when the name actually changed,
        # so a lead whose topic was already unique-and-anchored produces no
        # noise.
        original = (data.get("original_subject") or "").strip()
        if original and original != data.get("subject"):
            await self.write_audit(
                action="bulk_import.lead_subject_composed",
                entity_type="leads",
                entity_id=lead.id,
                context={
                    "original_subject": original[:500],
                    "composed_subject": data["subject"],
                    "why": (
                        "this topic was not unique — a Dynamics Topic is a "
                        "category, not a name — and lead subjects are unique "
                        "org-wide, so it was composed with the party it "
                        "belongs to"
                    ),
                },
            )
        return lead.id

    async def _commit_opportunity(
        self, data: dict[str, Any], *, promise_open: bool = False,
    ) -> uuid.UUID:
        """Materialise one imported opportunity.

        Routed through `OpportunityService.create` for validation, short_id and
        the shared FK guards. Historical stage + close outcome are then set
        DIRECTLY under import authority — the same precedent the D365 migration
        set, and for the same reason: routing a historical win through
        `close_won` would fire the live side-effects meant for real-time wins
        (account activation, CS handoff, delivery push, BoB events). Importing
        500 closed deals must not raise 500 handoffs.

        Deliberately NOT written here: `revenue_actuals`. Realized revenue for
        imported wins comes from the Delivery/PMO feed (Ledger 4), and
        fabricating it from a CSV would put unverified numbers in the one ledger
        that is supposed to be the truth.
        """
        from src.models.opportunity import (
            CloseOutcome,
            EngagementType,
            OppHeat,
            OppStage,
        )
        from src.services.opportunity_service import OpportunityService

        acct_id = await self._resolve_account_id(data["account_name"])
        # IMPORTED UNLINKED rather than refused (org, 2026-09-09). This was a
        # refusal because `account_id` was a NOT NULL FK — 0076 relaxed it for
        # exactly this case. A deal that already exists in Dynamics, whose
        # account simply has not been migrated yet, is still a real deal with a
        # real value: holding it unlinked and VISIBLE beats losing it.
        #
        # The company the file named is kept on the record (`source_account_name`),
        # not just in an audit row — somebody has to link this deal, and they
        # cannot do that from a log.
        unmatched_account: str | None = None
        if not acct_id:
            unmatched_account = (data.get("account_name") or "").strip()[:255]
        offering_id = await self._resolve_offering_id(data.get("service_offering"))

        # THE DEAL BELONGS WHERE ITS CUSTOMER DOES (org, 2026-09-09). Resolved
        # once, here, because the currency fallback needs it too — and because
        # resolving it twice could in principle answer twice. No account, or an
        # account with no region ⇒ NO REGION: guessing one files real revenue
        # under a territory that never worked it.
        region_id = await self._opportunity_region_id(data, acct_id)

        amount = self._decimal(data.get("tcv_amount") or data.get("amount"))
        # `[:3].upper()` used to live here, and it did not fail on Dynamics'
        # "US Dollar" — it stored **"US "** and filed the deal in a currency
        # that does not exist. A truncation that RAISES is a bad row; a
        # truncation that SUCCEEDS is a wrong number in the revenue book, and
        # nobody finds it until a total disagrees.
        #
        # A blank cell now takes the REGION's declared default instead of a
        # hardcoded "USD": `tcv_currency` is NOT NULL so something real must
        # go in, and the region has already stated what "money" means where
        # this deal lives. Guessing USD for an INR region overstates the deal
        # by ~80x once FX converts it.
        currency = await self._currency_or_region_default(
            data.get("currency"), region_id,
        )

        prob_raw = (data.get("probability") or "").strip()
        try:
            probability = max(0, min(100, int(float(prob_raw)))) if prob_raw else 0
        except (ValueError, TypeError):
            probability = 0

        # A close date is a CALENDAR date — parsed and stored as-is, never
        # tz-shifted. Derived instants below anchor to UTC midnight: an imported
        # deal carries no source timezone, so UTC is the honest anchor rather
        # than a guessed local one.
        close_dt: date | None = None
        cd_raw = (data.get("expected_close_date") or data.get("close_date") or "").strip()
        if cd_raw:
            try:
                close_dt = date.fromisoformat(cd_raw[:10])
            except ValueError:
                raise Validation(
                    f"Unparseable close date {cd_raw!r} — use ISO format "
                    "(YYYY-MM-DD).",
                ) from None
        # When the deal actually closed, which is a DIFFERENT fact from when
        # it was expected to. Read under the same format convention as the
        # expected date (both are in `_DATE_COLUMNS`), so one file cannot have
        # its two dates interpreted two ways.
        actual_close_dt: date | None = None
        acd_raw = (data.get("actual_close_date") or "").strip()
        if acd_raw:
            try:
                actual_close_dt = date.fromisoformat(acd_raw[:10])
            except ValueError:
                raise Validation(
                    f"Unparseable actual close date {acd_raw!r} — use ISO "
                    "format (YYYY-MM-DD).",
                ) from None

        opp = await OpportunityService(self.session, self.actor).create(
            name=data["name"],
            account_id=acct_id,
            service_offering_id=offering_id,
            region_id=region_id,
            tcv_currency=currency,
            tcv_amount=amount,
            expected_close_date=close_dt,
            probability_pct=probability,
            # An import does NOT manufacture a rep's forecast commitment.
            #
            # `create` defaults `has_promise=True`, and the importer never
            # overrode it -- so every imported OPEN deal landed PROMISED. With
            # the export's own Probability column that put 75 real deals into
            # weighted pipeline, gap and coverage the instant the import
            # finished, with nobody having committed to a single one. RD §G
            # makes has_promise the rep's promise (H-8); a spreadsheet cannot
            # make a promise on their behalf, and "has promise" is already in
            # NOT_IMPORTABLE for exactly that reason.
            #
            # CONSEQUENCE, stated because it will look like a bug otherwise:
            # imported open deals appear in the pipeline and in Opportunities
            # immediately, but NOT in weighted pipeline or coverage until an
            # owner promises them. That is the honest reading of an imported
            # deal nobody has called yet.
            has_promise=False,   # see below: only the job's own flag lifts this
            owner_user_id=await self._resolve_owner_id(data),
            engagement_type=(
                EngagementType(engagement) if (engagement := _coerce_enum(
                    data.get("engagement_type"), _ENGAGEMENT_ALIASES,
                    "engagement type")) else None
            ),
        )

        # Historical stage (import authority — no live transition).
        stage_raw = (data.get("stage") or "").strip().lower()
        if stage_raw:
            # D365 sales processes are usually exported with their ordering
            # prefix -- "1-Qualify", "2. Develop", "3 Propose". Verified: all
            # of those were REFUSED, losing the whole deal over a number that
            # carries no meaning we keep. The prefix is stripped before the
            # lookup rather than adding four more alias spellings per stage,
            # because the next org's export will number them differently.
            stage_raw = re.sub(r"^\s*\d+\s*[-.)]?\s*", "", stage_raw).strip()
            mapped = _STAGE_ALIASES.get(stage_raw)
            if mapped is None:
                raise Validation(
                    f"Unknown stage {stage_raw!r}. Expected one of: "
                    f"{sorted(set(_STAGE_ALIASES.values()))}.",
                )
            opp.stage = OppStage(mapped)
            opp.stage_changed_at = datetime.now(UTC)

        # Historical outcome (import authority — never through close_won).
        outcome_raw = (data.get("status") or data.get("close_outcome") or "").strip().lower()
        if outcome_raw:
            mapped_outcome = _OUTCOME_ALIASES.get(outcome_raw)
            if mapped_outcome is None:
                # Previously fell through as "open", so an unreadable Status
                # imported a closed deal as LIVE PIPELINE and said nothing --
                # which inflates weighted pipeline, gap and coverage. Refusing
                # the row mirrors what `stage` already does with a value it
                # cannot read.
                raise Validation(
                    f"Unknown outcome {outcome_raw!r}. Expected Won, Lost or "
                    "Open.",
                )
            if mapped_outcome == "won":
                opp.close_outcome = CloseOutcome.WON
            elif mapped_outcome == "lost":
                opp.close_outcome = CloseOutcome.LOST
            if opp.close_outcome is not None:
                # The ACTUAL close date if the file states one, else the
                # expected close, else now. Before `actual_close_date` existed
                # a closed deal was always dated from its EXPECTED close -- so
                # a deal expected in Q2 and won in Q3 filed its revenue in Q2,
                # which is the exact attribution bug BoB number #2 exists to
                # prevent (CTO-REVIEW-V1 vector 7).
                _outcome_on = actual_close_dt or close_dt
                opp.close_outcome_at = (
                    datetime.combine(_outcome_on, datetime.min.time(), tzinfo=UTC)
                    if _outcome_on else datetime.now(UTC)
                )
                # A closed deal must not also read as live pipeline: a promised,
                # probability-carrying closed row would be counted by weighted
                # pipeline AND by bookings.
                opp.has_promise = False
                opp.probability_pct = 100 if mapped_outcome == "won" else 0
                # A CLOSED deal cannot sit at "qualifying". Without a Sales
                # Stage column -- and the D365 opportunity export does not
                # always have one -- `stage` kept the model default, so a won
                # deal imported as stage=qualifying + outcome=WON. That is
                # incoherent on the record and on every stage-funnel report,
                # and it is not a guess to fix it: a deal that closed reached
                # the end of the pipeline by definition.
                opp.stage = OppStage.CLOSING
                opp.stage_changed_at = opp.close_outcome_at
                # RD §H -- the amount the deal ACTUALLY closed at (D365's
                # "Actual Revenue"; 141 of the 486 real rows carry a non-zero
                # one). Written through the ONE writer, with `d365_import`
                # provenance, so a later CLM-executed contract outranks it and
                # nobody has to guess whether a figure came from a human or a
                # migration. `tcv_amount` is untouched -- the pursuit estimate
                # survives, which is the whole reason this is its own column.
                set_won_amount(
                    opp,
                    amount=self._decimal(data.get("won_amount")),
                    # No separate closed-currency column in the export, so the
                    # deal's own currency. Inventing a different one would be
                    # an FX error made up out of nothing.
                    currency=currency,
                    source=SOURCE_D365_IMPORT,
                )
            elif self._decimal(data.get("won_amount")) is not None:
                # A closed amount on a deal the file says is OPEN is a
                # contradiction, not a bonus field. Refusing beats picking one
                # of the two to believe.
                raise Validation(
                    "This row states a closed amount but its outcome is not "
                    "Won or Lost. Set the outcome, or clear the closed amount.",
                )

        heat_raw = (data.get("heat") or "").strip().lower()
        if heat_raw:
            if heat_raw not in {h.value for h in OppHeat}:
                raise Validation(
                    f"Unknown heat {heat_raw!r}. Expected one of: "
                    f"{sorted(h.value for h in OppHeat)}.",
                )
            opp.heat = OppHeat(heat_raw)

        # The company the FILE named, when we could not match it — on the
        # RECORD, so whoever links this deal can see who it is with.
        if unmatched_account:
            opp.source_account_name = unmatched_account

        # INTO THE FORECAST, but only because a person asked for this file
        # (0078). `has_promise` is the rep's commitment (RD §G, H-8) and the
        # importer still never assumes it — what changed is that an admin may
        # state it per import, with the consequence shown next to the box.
        #
        # OPEN DEALS ONLY, whatever the box says: a closed row carrying a
        # promise would be counted by weighted pipeline AND by bookings, which
        # is the double count the outcome branch above already guards against.
        #
        # Audited per deal rather than once per job: this is a forecast-moving
        # change to a specific record, and "why is this deal in the forecast
        # when nobody called it" has to be answerable on the deal itself.
        if promise_open and opp.close_outcome is None:
            opp.has_promise = True
            await self.write_audit(
                action="bulk_import.deal_promised",
                entity_type="opportunities",
                entity_id=opp.id,
                context={
                    "reason": "the uploader asked for this file's open deals "
                              "to count in the forecast",
                    "probability_pct": opp.probability_pct,
                    "effect": "counts in weighted pipeline, gap and coverage",
                },
            )
        self._stamp_source(opp, data)
        self._backdate(opp, data)
        await self.session.flush()
        # Import authority is an unusual authority — say so explicitly in the
        # audit trail, separately from the ordinary `opportunity.created` row
        # that OpportunityService.create already wrote.
        await self.write_audit(
            action="opportunity.created_via_import",
            entity_type="opportunities",
            entity_id=opp.id,
            context={
                "source_system": opp.source_system,
                "source_record_id": opp.source_record_id,
                "account": data["account_name"],
                "stage": opp.stage.value,
                "close_outcome": opp.close_outcome.value if opp.close_outcome else None,
                "authority": "import",
                "won_amount": (
                    str(opp.won_amount) if opp.won_amount is not None else None
                ),
                "won_amount_source": opp.won_amount_source,
                # Which date the outcome was filed under, so a fiscal-period
                # question about an imported win is answerable later without
                # re-reading the source file.
                "close_outcome_at_from": (
                    "actual_close_date" if actual_close_dt
                    else ("expected_close_date" if close_dt else "import_time")
                ),
                "note": "historical state set directly; no close_won side-effects, no actuals",
            },
        )
        return opp.id

    async def _resolve_offering_id(self, named: str | None) -> uuid.UUID:
        """Offering resolution, most-specific first: a named offering in this
        org, else a find-or-create 'Imported — Unspecified' fallback, so an
        import needs no mapping to succeed. Mirrors the D365 migration's
        `_resolve_service_offering_id` policy."""
        from src.models.service_offering import ServiceOffering

        wanted = (named or "").strip()
        if wanted:
            found = (
                await self.session.execute(
                    select(ServiceOffering.id)
                    .where(ServiceOffering.org_id == self.org_id)
                    .where(func.lower(ServiceOffering.name) == wanted.lower())
                    .limit(1)
                )
            ).scalar_one_or_none()
            if found is not None:
                return found
            raise Validation(
                f"Service offering not found: {wanted!r}. Create it in "
                "Settings, or clear the column to use "
                "'Imported — Unspecified'.",
            )
        existing = (
            await self.session.execute(
                select(ServiceOffering.id)
                .where(ServiceOffering.org_id == self.org_id)
                .where(ServiceOffering.code == "IMPORTED")
                .limit(1)
            )
        ).scalar_one_or_none()
        if existing is not None:
            return existing
        fallback = ServiceOffering(
            org_id=self.org_id, name="Imported — Unspecified", code="IMPORTED",
        )
        self.session.add(fallback)
        await self.session.flush()
        return fallback.id
