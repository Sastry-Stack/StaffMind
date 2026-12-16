"""Region schemas. Spec: §03.1 regions.

Surfaced by GET /api/v1/regions so the Lead/Opp create forms can populate
real <Select>s instead of asking the user to paste a UUID. Since the admin
CRUD slice, write schemas live alongside the read one.
"""

from __future__ import annotations

import re
import uuid

from pydantic import BaseModel, Field, field_validator

_CODE_RE = re.compile(r"^[A-Z0-9][A-Z0-9-]*$")

# Allow-list of ISO 4217 currency codes the StaffMind supports for region default.
# This is an explicit allow-list rather than the full ISO set because a
# misspelled but well-formed code (e.g. "BAD") would otherwise pass length
# + alpha checks and silently land in production reports.
_ALLOWED_CURRENCIES: frozenset[str] = frozenset({
    "USD", "EUR", "GBP", "INR", "CAD", "AUD", "JPY", "CHF", "SGD", "HKD",
    "CNY", "AED", "SAR", "ZAR", "BRL", "MXN", "NZD", "SEK", "NOK", "DKK",
    "PLN", "TRY", "THB", "MYR", "PHP", "IDR", "KRW", "TWD", "ILS", "VND",
    # QAR joined on 2026-09-09: the org moved to a region-per-country model and
    # its Dynamics book has Qatar accounts. The alternative was giving a Qatar
    # region the DIRHAM, which would misprice every blank-currency deal there
    # (the opportunity importer takes its region's default when the file states
    # no currency). An allow-list exists to catch typos, not to be short.
    "QAR",
})


def _validate_currency(v: str) -> str:
    v = v.strip().upper()
    if v not in _ALLOWED_CURRENCIES:
        raise ValueError(
            f"default_currency must be one of the supported ISO 4217 codes "
            f"({', '.join(sorted(_ALLOWED_CURRENCIES)[:5])}, ...). Got {v!r}."
        )
    return v


class RegionResponse(BaseModel):
    id: uuid.UUID
    code: str
    name: str
    default_currency: str
    is_active: bool = True


class RegionCreate(BaseModel):
    """Body for POST /regions. Codes are uppercase short identifiers — the
    seeded set uses two- or four-char codes like 'US' or 'IN-AS'. The
    default_currency is a 3-letter ISO 4217 code (USD, INR, EUR, …)."""
    code: str = Field(..., min_length=2, max_length=16)
    name: str = Field(..., min_length=1, max_length=100)
    default_currency: str = Field(..., min_length=3, max_length=3)
    is_active: bool = True

    @field_validator("code")
    @classmethod
    def _normalize_code(cls, v: str) -> str:
        v = v.strip().upper()
        if not _CODE_RE.match(v):
            raise ValueError(
                "code must be uppercase letters / digits / hyphen "
                "(e.g. 'EU' or 'APAC-N')."
            )
        return v

    @field_validator("default_currency")
    @classmethod
    def _normalize_currency(cls, v: str) -> str:
        return _validate_currency(v)


class RegionUpdate(BaseModel):
    """All fields optional — PATCH semantics. `code` is immutable; create a
    new region if you need a different code."""
    name: str | None = Field(default=None, min_length=1, max_length=100)
    default_currency: str | None = Field(default=None, min_length=3, max_length=3)
    is_active: bool | None = None

    @field_validator("default_currency")
    @classmethod
    def _normalize_currency(cls, v: str | None) -> str | None:
        if v is None:
            return v
        return _validate_currency(v)
