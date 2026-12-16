"""Service Offering schemas. Spec: §03.1 service_offerings."""

from __future__ import annotations

import re
import uuid

from pydantic import BaseModel, Field, field_validator

_CODE_RE = re.compile(r"^[A-Z0-9][A-Z0-9_-]*$")


class ServiceOfferingResponse(BaseModel):
    id: uuid.UUID
    code: str
    name: str
    parent_id: uuid.UUID | None
    is_active: bool


class ServiceOfferingCreate(BaseModel):
    """Body for POST /service-offerings. Code is uppercase letters/digits/
    hyphen/underscore (e.g. AI, CLD, DATA, INT-RPA). Name is the human label."""
    code: str = Field(..., min_length=1, max_length=50)
    name: str = Field(..., min_length=1, max_length=100)
    parent_id: uuid.UUID | None = None
    is_active: bool = True

    @field_validator("code")
    @classmethod
    def _normalize_code(cls, v: str) -> str:
        v = v.strip().upper()
        if not _CODE_RE.match(v):
            raise ValueError(
                "code must be uppercase letters / digits / hyphen / underscore "
                "(e.g. 'AI' or 'INT-RPA')."
            )
        return v


class ServiceOfferingUpdate(BaseModel):
    """PATCH body — every field optional. `code` is immutable; create a
    new offering if you need a different code."""
    name: str | None = Field(default=None, min_length=1, max_length=100)
    parent_id: uuid.UUID | None = None
    is_active: bool | None = None
