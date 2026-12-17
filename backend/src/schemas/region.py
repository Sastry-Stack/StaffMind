
from __future__ import annotations

import re
import uuid

from pydantic import BaseModel, Field, field_validator

_CODE_RE = re.compile(r"^[A-Z0-9][A-Z0-9-]*$")

_ALLOWED_CURRENCIES: frozenset[str] = frozenset({
    "USD", "EUR", "GBP", "INR", "CAD", "AUD", "JPY", "CHF", "SGD", "HKD",
    "CNY", "AED", "SAR", "ZAR", "BRL", "MXN", "NZD", "SEK", "NOK", "DKK",
    "PLN", "TRY", "THB", "MYR", "PHP", "IDR", "KRW", "TWD", "ILS", "VND",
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
    name: str | None = Field(default=None, min_length=1, max_length=100)
    default_currency: str | None = Field(default=None, min_length=3, max_length=3)
    is_active: bool | None = None

    @field_validator("default_currency")
    @classmethod
    def _normalize_currency(cls, v: str | None) -> str | None:
        if v is None:
            return v
        return _validate_currency(v)
