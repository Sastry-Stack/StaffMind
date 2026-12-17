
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

_JOB_OVERSIGHT_ROLES = frozenset({"org_admin", "super_admin"})

_IMPORT_EXTERNAL_ROLES = frozenset({"restricted_partner"})

_IMPORT_ROLES: dict[str, frozenset[str]] = {
    "lead": frozenset(LEAD_WRITE_ROLES),
    "account": frozenset(PIPELINE_WRITE_ROLES) - _IMPORT_EXTERNAL_ROLES,
    "contact": frozenset(CONTACT_WRITE_ROLES) - _IMPORT_EXTERNAL_ROLES,
    "opportunity": frozenset(PIPELINE_WRITE_ROLES) - _IMPORT_EXTERNAL_ROLES,
}


def _roles_for(entity_type: str) -> frozenset[str]:
    return _IMPORT_ROLES.get(entity_type, _WRITE_ROLES)

_EXCEL_SUFFIXES = (".xlsx", ".xlsm")


def _remap_row(raw: dict[str, Any], mapping: dict[str, str]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for header, value in raw.items():
        field = mapping.get(header)
        if not field:
            continue
        if out.get(field):
            continue
        out[field] = value
    return out


_PER_IMPORT_REQUIRED: dict[str, tuple[str, ...]] = {}


def _required_headers(entity_type: str) -> tuple[str, ...]:
    return required_fields(entity_type) + _PER_IMPORT_REQUIRED.get(entity_type, ())

_SOURCE_HEADERS = ("source_system", "source_record_id")

_SOURCE_KEY_SEP = chr(31)


def _source_key(system: str, record_id: str) -> str:
    return f"{system}{_SOURCE_KEY_SEP}{record_id}"


_STAGE_ALIASES: dict[str, str] = {
    "qualify": "qualifying", "qualifying": "qualifying", "qualification": "qualifying",
    "prospecting": "qualifying", "discovery": "qualifying",
    "develop": "developing", "developing": "developing", "development": "developing",
    "propose": "proposing", "proposing": "proposing", "proposal": "proposing",
    "quote": "proposing", "value proposition": "proposing",
    "close": "closing", "closing": "closing", "negotiation": "closing",
    "negotiate": "closing", "bafo": "closing", "final": "closing",
}

_DATE_COLUMNS: dict[str, tuple[str, ...]] = {
    "opportunity": ("close_date", "expected_close_date", "actual_close_date"),
}

_UNMATCHED_ACCOUNT_EFFECT: dict[str, str] = {
    "lead": "created",
    "contact": "imported_unlinked",
    "opportunity": "imported_unlinked",
}

_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}")

_OUTCOME_ALIASES: dict[str, str] = {
    "won": "won", "win": "won", "closed won": "won", "closedwon": "won",
    "closed-won": "won", "1": "won",
    "lost": "lost", "loss": "lost", "closed lost": "lost", "closedlost": "lost",
    "closed-lost": "lost", "2": "lost",
    "open": "open", "in progress": "open", "active": "open", "0": "open",
    "3": "open", "not closed": "open", "ongoing": "open",
}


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

_REVENUE_BAND_CUTS: tuple[tuple[Decimal, str], ...] = (
    (Decimal("50000000"), "under_50m"),
    (Decimal("250000000"), "from_50m_to_250m"),
    (Decimal("1000000000"), "from_250m_to_1b"),
)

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
    txt = str(raw).strip() if raw is not None else ""
    return txt or None


def _currency(raw: Any) -> str | None:
    from src.services.currencies import UnknownCurrency, canonical_currency

    try:
        return canonical_currency(raw)
    except UnknownCurrency as exc:
        raise Validation(str(exc)) from exc


def _bare_domain(raw: Any) -> str | None:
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
    return _coerce_enum(raw, _ENGAGEMENT_ALIASES, "engagement type")


def _stage_value(raw: Any) -> str | None:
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
    for field, parse, value in checks:
        try:
            parse(value)
        except Validation as exc:
            return field, str(exc)
    return None


def _whole(raw: Any) -> int | None:
    amount = _money(raw)
    return int(amount) if amount is not None and amount >= 0 else None

AUTO_COMMIT_ENTITIES = frozenset({"lead"})

DEFAULT_REGION_HINTS = ("US", "United States")


_MAX_PREVIEW_ERRORS = 50


class BulkImportService(TenantScopedService):

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._account_id_cache: dict[str, uuid.UUID | None] = {}
        self._account_region_cache: dict[uuid.UUID, uuid.UUID | None] = {}
        self._owner_id_cache: dict[str, uuid.UUID | None] = {}


    async def _ensure_source_channel(self, raw: str) -> str:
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
        self._assert_may_import(job.entity_type)
        if self._may_oversee_all_jobs():
            return
        if job.uploaded_by_user_id != self.actor.user_id:
            raise NotFound("Bulk import job not found.")

    def _assert_may_import(self, entity_type: str) -> None:
        allowed = _roles_for(entity_type)
        if self.actor.role not in allowed:
            raise PermissionDenied(
                f"The {humanize_role(self.actor.role)} role isn't permitted to "
                f"import {entity_type}s.",
                details={"required": sorted(allowed), "entity_type": entity_type},
            )


    def _parse_tabular(
        self, file_bytes: bytes, file_name: str,
    ) -> tuple[list[str], list[dict[str, Any]]]:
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
            ws = wb[wb.sheetnames[0]]
            rows_iter = ws.iter_rows(values_only=True)
            try:
                header_row = next(rows_iter)
            except StopIteration:
                raise Validation("The spreadsheet has no rows.") from None
            headers = [str(h).strip() if h is not None else "" for h in header_row]
            out: list[dict[str, Any]] = []
            for raw in rows_iter:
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
            text = file_bytes.decode("utf-8-sig")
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
        effective = column_mapping if column_mapping is not None else proposed
        counts = self._row_readiness(
            rows, effective, entity_type, source_channel=source_channel,
        )
        ready_rows = counts.pop("_ready_rows", [])
        account_plan = await self._account_plan(rows, effective, entity_type)
        duplicates = await self._duplicate_preview(
            rows, effective, entity_type, ready_rows,
            source_system=source_system,
        )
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
                    "not_importable": not_importable_reason(
                        s.header, entity_type,
                    ),
                }
                for s in suggestions
            ],
            "missing_required": list(missing_required(proposed, entity_type)),
            "unmapped_headers": list(unmapped_headers(proposed, headers)),
            "sample": rows[: max(0, sample_rows)],
            "account_plan": account_plan,
            "duplicate_rows": duplicates,
            "duplicate_note": self._DUPLICATE_NOTES.get(entity_type),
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
        ready = set(ready_rows)
        by_source = await self._dup_preview_source_key(
            rows, mapping, ready, entity_type, source_system=source_system
        )
        remaining = ready - {entry["row"] for entry in by_source}
        rest: list[dict[str, Any]] = []
        if entity_type == "lead":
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
        return sorted(by_source + rest, key=lambda e: e["row"])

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
        return next((h for h, f in mapping.items() if f == field), None)

    def _dup_row(self, row_no: int, shown: str, reason: str) -> dict[str, Any]:
        return {"row": row_no, "value": shown, "reason": reason}

    async def _dup_preview_lead(
        self, rows: list[dict[str, Any]], mapping: dict[str, str], ready: set[int],
        *, resolved: dict[int, str] | None = None,
    ) -> list[dict[str, Any]]:
        header = self._dup_header(mapping, "subject")
        if not header:
            return []

        keyed: list[tuple[int, str, str]] = []
        for row_no, raw in enumerate(rows, start=1):
            if row_no not in ready:
                continue
            subject = ((resolved or {}).get(row_no) or "").strip()
            if subject:
                keyed.append((row_no, subject, subject.lower()))
        if not keyed:
            return []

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
        from src.services.account_service import normalize_name

        acct_header = self._dup_header(mapping, "account_name")
        email_header = self._dup_header(mapping, "email")
        first_header = self._dup_header(mapping, "first_name")
        last_header = self._dup_header(mapping, "last_name")
        if not acct_header:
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
            if acct_id is None:
                continue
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
            if entity_type in ("lead", "opportunity"):
                bad = _first_refusal((
                    ("currency", _currency, values.get("currency", "")),
                ))
                if bad is not None:
                    refuse(row_no, "bad_currency", "currency", bad[1])
                    continue
            if entity_type == "contact":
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
                bad = _first_refusal((
                    ("revenue_band", _revenue_band, values.get("revenue_band", "")),
                ))
                if bad is not None:
                    refuse(row_no, "bad_" + bad[0], bad[0], bad[1])
                    continue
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
            "row_errors": errors,
            "row_errors_truncated": sum(issues.values()) > len(errors),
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
            raise Validation("CSV exceeds 10 MB limit.")

        headers, rows = self._parse_tabular(file_bytes, file_name)
        if column_mapping:
            rows = [_remap_row(r, column_mapping) for r in rows]
            headers = sorted({k for r in rows for k in r})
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
        date_format = "iso"
        if _DATE_COLUMNS.get(entity_type):
            date_format = self._normalise_dates(
                cleaned_rows, _DATE_COLUMNS[entity_type],
            )

        if declared_system:
            for cleaned in cleaned_rows:
                if not (cleaned.get("source_record_id") or "").strip():
                    continue
                if not (cleaned.get("source_system") or "").strip():
                    cleaned["source_system"] = declared_system

        if entity_type == "lead":
            resolved_subjects = await self._resolve_lead_subjects(cleaned_rows)
            for idx, cleaned in enumerate(cleaned_rows, start=1):
                new_subject = resolved_subjects.get(idx)
                if not new_subject:
                    continue
                was = (cleaned.get("subject") or "").strip()
                if new_subject != was:
                    cleaned["original_subject"] = was
                cleaned["subject"] = new_subject

        now = datetime.now(UTC)
        job = BulkImportJob(
            org_id=self.org_id,
            entity_type=entity_type,
            file_name=file_name[:255],
            status="ready_for_review",
            promise_open_deals=bool(promise_open_deals),
            uploaded_by_user_id=self.actor.user_id,
            uploaded_at=now,
        )
        self.session.add(job)
        await self.session.flush()

        counts = {"pending_review": 0, "duplicate": 0, "rejected": 0}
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
                "date_format": date_format,
            },
        )
        await self.session.flush()

        if entity_type in AUTO_COMMIT_ENTITIES:
            await self.bulk_review(job.id, accept_all_pending=True)
            await self.commit_job(job.id)
            await self.session.flush()
        return job


    @staticmethod
    def _split_date(value: str) -> tuple[int, int, int] | None:
        parts = re.split(r"[/.\-]", value.strip())
        if len(parts) != 3 or not all(p.strip().isdigit() for p in parts):
            return None
        a, b, y = (int(p) for p in parts)
        if len(parts[2].strip()) != 4:
            return None
        return a, b, y

    def _detect_date_format(self, rows: list[dict[str, Any]], columns: tuple[str, ...]) -> str:
        mdy = dmy = ambiguous = False
        for raw in rows:
            for col in columns:
                value = (raw.get(col) or "").strip()
                if not value or _ISO_DATE.match(value):
                    continue
                parts = self._split_date(value)
                if parts is None:
                    continue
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
                    pass
        return fmt


    async def _dedup_account(self, row: BulkImportRow, data: dict[str, Any]) -> None:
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
            if top.similarity >= 0.92:
                row.status = "duplicate"

    async def _dedup_contact(self, row: BulkImportRow, data: dict[str, Any]) -> None:
        email = (data.get("email") or "").strip()
        account_name = (data.get("account_name") or "").strip()
        acct_id: uuid.UUID | None = None
        if account_name:
            acct_id = await self._resolve_account_id(account_name)

        scoped = (
            select(Contact.id)
            .where(Contact.org_id == self.org_id)
            .where(Contact.is_deleted.is_(False))
        )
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
        account_name = (data.get("account_name") or "").strip()
        company_name = (data.get("company_name") or "").strip()
        if account_name and company_name:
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
        subject = (data.get("subject") or "").strip()
        if not subject:
            raise Validation(
                "This row has no Subject, so there is nothing to name the lead "
                "after. Map the Topic column, or fill the cell.",
            )
        self._lead_branch(data)
        self._parse_qualification(data)

        key = subject.strip().lower()
        if claimed is not None and key in claimed:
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
        name = data.get("name") or ""
        account_name = data.get("account_name") or ""
        if not name or not account_name:
            raise Validation("Missing required columns: name, account_name.")
        acct_id = await self._resolve_account_id(account_name)
        if not acct_id:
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
        from src.models.region import Region

        wanted = (region or "").strip()
        if not wanted:
            derived = await self._region_from_country(country)
            if derived is not None:
                return derived
            if allow_blank:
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
        if not self.region_allows(rid):
            raise Validation(
                f"Region {wanted!r} is outside your region — you cannot import "
                "records into it.",
            )
        return rid

    async def _lead_region_id(
        self, data: dict[str, Any], *, branch: str,
    ) -> uuid.UUID | None:
        stated = (data.get("region") or "").strip()
        if stated:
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

        return await self._region_from_country(data.get("country"))

    async def _ensure_account_id(
        self, account_name: str, *, region_id: uuid.UUID, data: dict[str, Any],
    ) -> uuid.UUID:
        existing = await self._resolve_account_id(account_name)
        if existing:
            return existing
        from src.schemas.account import AccountCreate

        acct = await AccountService(self.session, self.actor).create(
            AccountCreate(name=account_name, region_id=region_id),
        )
        await self._apply_owner(acct, data)
        await self.session.flush()
        await self.write_audit(
            action="bulk_import.account_auto_created",
            entity_type="accounts",
            entity_id=acct.id,
            context={"name": account_name, "reason": "named by an imported lead"},
        )
        self._account_id_cache[account_name.strip().lower()] = acct.id
        self._account_region_cache[acct.id] = region_id
        return acct.id

    async def _region_of_account(
        self, account_id: uuid.UUID,
    ) -> uuid.UUID | None:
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
                "imported_records_kept": True,
            },
        )
        await self.session.delete(job)
        await self.session.flush()

    async def list_rows(
        self, job_id: uuid.UUID, *, status: str | None = None, limit: int = 500,
    ) -> list[BulkImportRow]:
        await self.get_job(job_id)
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


    async def review_row(
        self, row_id: uuid.UUID, *, accept: bool,
    ) -> BulkImportRow:
        row, job = await self._get_row_with_job(row_id)
        self._assert_may_manage(job)
        if row.status not in ("pending_review", "duplicate"):
            raise Validation(
                f"Row {row.row_number} is in status {row.status!r}; can only review pending_review / duplicate.",
            )
        prior = row.status
        row.status = "accepted" if accept else "rejected"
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


    async def commit_job(
        self, job_id: uuid.UUID, *, limit: int | None = None,
    ) -> dict[str, int]:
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

        await self.session.flush()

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
        job.status = "committing" if remaining else "committed"
        job.committed_at = datetime.now(UTC)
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
        from pydantic import ValidationError as PydanticError
        from sqlalchemy.exc import IntegrityError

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
            domain=_bare_domain(data.get("domain") or data.get("website")),
            country=canonical_country(_opt(data.get("country"))),
            region_id=await self._resolve_region_id(
                data.get("region"), data.get("country"), allow_blank=True,
            ),
            industry_type_id=await resolve_industry_type_id(self.session, data.get("industry")),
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
        self._stamp_source(acct, data)
        self._backdate(acct, data)
        await self._apply_owner(acct, data)
        return acct.id

    async def _commit_contact(self, data: dict[str, Any]) -> uuid.UUID:
        named_account = (data.get("account_name") or "").strip()
        acct_id: uuid.UUID | None = None
        unresolved_account: str | None = None
        if named_account:
            acct_id = await self._resolve_account_id(named_account)
            if not acct_id:
                unresolved_account = named_account
        c = await ContactService(self.session, self.actor).create(
            account_id=acct_id,
            first_name=_opt(data.get("first_name")),
            last_name=_opt(data.get("last_name")),
            email=_opt(data.get("email")),
            phone=_opt(data.get("phone")),
            title=_opt(data.get("title")),
            linkedin_url=_opt(data.get("linkedin_url")),
            notes=_opt(data.get("notes")),
        )
        await self._apply_owner(c, data)
        self._stamp_source(c, data)
        self._backdate(c, data)
        if unresolved_account is not None:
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
        return _money(raw)

    def _stamp_source(self, entity: Any, data: dict[str, Any]) -> None:
        system = (data.get("source_system") or "").strip()
        record_id = (data.get("source_record_id") or "").strip()
        if system and record_id:
            entity.source_system = system[:64]
            entity.source_record_id = record_id[:128]

    async def _opportunity_region_id(
        self, data: dict[str, Any], account_id: uuid.UUID | None,
    ) -> uuid.UUID | None:
        from src.models.account import Account

        if (data.get("region") or "").strip():
            return await self._resolve_region_id(data.get("region"))
        if account_id is not None:
            account_region = await self._region_of_account(account_id)
            if account_region is not None:
                return account_region

        country_region = await self._region_from_country(data.get("country"))
        if country_region is not None:
            return country_region

        return None

    async def _region_from_country(
        self, country: str | None,
    ) -> uuid.UUID | None:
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
            "from_country": from_country,
            "country_column": country_col,
            "left_blank": len(blank_rows) - from_country,
            "actor_region": actor_region,
        }

    async def _currency_or_region_default(
        self, raw: str | None, region_id: uuid.UUID,
    ) -> str:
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
        apply_source_created(entity, parse_source_created(data.get("source_created_at")))

    async def _apply_owner(self, entity: Any, data: dict[str, Any]) -> None:
        owner_id = await self._resolve_owner_id(data)
        if owner_id is None or owner_id == entity.owner_user_id:
            return
        await self.assert_assignable_owner(owner_id)
        entity.owner_user_id = owner_id

    async def _resolve_lead_subjects(
        self, rows: list[dict[str, Any]],
    ) -> dict[int, str]:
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
            subjects[idx] = (
                c.subject if (collides and c.anchor) else c.original
            )[:SUBJECT_MAX].strip()
        return subjects

    async def _resolve_lead_contact_id(
        self, named: str | None, account_id: uuid.UUID | None,
    ) -> uuid.UUID | None:
        wanted = (named or "").strip()
        if not wanted:
            return None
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
        region_id = await self._lead_region_id(data, branch=branch)
        acct_id: uuid.UUID | None = None
        if branch == "existing_account":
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
            subject=data["subject"],
            source_channel=(data.get("source_channel") or "").strip() or None,
            region_id=region_id,
            source_sub_channel=data.get("source_sub_channel") or None,
            account_id=acct_id,
            primary_contact_id=await self._resolve_lead_contact_id(
                data.get("parent_contact_name"), acct_id,
            ),
            estimated_value=self._decimal(data.get("estimated_value")),
            currency=_currency(data.get("currency")),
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
        await lead_svc.apply_imported_qualification(
            lead,
            status=qualification["status"],
            mql_status=qualification["mql_status"],
            sql_status=qualification["sql_status"],
            source_ref="bulk_import",
        )
        await self.session.flush()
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
        from src.models.opportunity import (
            CloseOutcome,
            EngagementType,
            OppHeat,
            OppStage,
        )
        from src.services.opportunity_service import OpportunityService

        acct_id = await self._resolve_account_id(data["account_name"])
        unmatched_account: str | None = None
        if not acct_id:
            unmatched_account = (data.get("account_name") or "").strip()[:255]
        offering_id = await self._resolve_offering_id(data.get("service_offering"))

        region_id = await self._opportunity_region_id(data, acct_id)

        amount = self._decimal(data.get("tcv_amount") or data.get("amount"))
        currency = await self._currency_or_region_default(
            data.get("currency"), region_id,
        )

        prob_raw = (data.get("probability") or "").strip()
        try:
            probability = max(0, min(100, int(float(prob_raw)))) if prob_raw else 0
        except (ValueError, TypeError):
            probability = 0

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
            has_promise=False,
            owner_user_id=await self._resolve_owner_id(data),
            engagement_type=(
                EngagementType(engagement) if (engagement := _coerce_enum(
                    data.get("engagement_type"), _ENGAGEMENT_ALIASES,
                    "engagement type")) else None
            ),
        )

        stage_raw = (data.get("stage") or "").strip().lower()
        if stage_raw:
            stage_raw = re.sub(r"^\s*\d+\s*[-.)]?\s*", "", stage_raw).strip()
            mapped = _STAGE_ALIASES.get(stage_raw)
            if mapped is None:
                raise Validation(
                    f"Unknown stage {stage_raw!r}. Expected one of: "
                    f"{sorted(set(_STAGE_ALIASES.values()))}.",
                )
            opp.stage = OppStage(mapped)
            opp.stage_changed_at = datetime.now(UTC)

        outcome_raw = (data.get("status") or data.get("close_outcome") or "").strip().lower()
        if outcome_raw:
            mapped_outcome = _OUTCOME_ALIASES.get(outcome_raw)
            if mapped_outcome is None:
                raise Validation(
                    f"Unknown outcome {outcome_raw!r}. Expected Won, Lost or "
                    "Open.",
                )
            if mapped_outcome == "won":
                opp.close_outcome = CloseOutcome.WON
            elif mapped_outcome == "lost":
                opp.close_outcome = CloseOutcome.LOST
            if opp.close_outcome is not None:
                _outcome_on = actual_close_dt or close_dt
                opp.close_outcome_at = (
                    datetime.combine(_outcome_on, datetime.min.time(), tzinfo=UTC)
                    if _outcome_on else datetime.now(UTC)
                )
                opp.has_promise = False
                opp.probability_pct = 100 if mapped_outcome == "won" else 0
                opp.stage = OppStage.CLOSING
                opp.stage_changed_at = opp.close_outcome_at
                set_won_amount(
                    opp,
                    amount=self._decimal(data.get("won_amount")),
                    currency=currency,
                    source=SOURCE_D365_IMPORT,
                )
            elif self._decimal(data.get("won_amount")) is not None:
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

        if unmatched_account:
            opp.source_account_name = unmatched_account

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
                "close_outcome_at_from": (
                    "actual_close_date" if actual_close_dt
                    else ("expected_close_date" if close_dt else "import_time")
                ),
                "note": "historical state set directly; no close_won side-effects, no actuals",
            },
        )
        return opp.id

    async def _resolve_offering_id(self, named: str | None) -> uuid.UUID:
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
