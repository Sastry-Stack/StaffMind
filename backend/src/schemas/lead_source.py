
from __future__ import annotations

import re
import uuid

from pydantic import BaseModel, Field, field_validator

_CODE_RE = re.compile(r"^[a-z0-9][a-z0-9_]*$")


class LeadSourceResponse(BaseModel):
    id: uuid.UUID
    code: str
    label: str
    icon: str | None
    sort_order: int
    is_active: bool
    is_system: bool


class LeadSourceCreate(BaseModel):
    code: str = Field(..., min_length=2, max_length=40)
    label: str = Field(..., min_length=1, max_length=100)
    icon: str | None = Field(default=None, max_length=40)
    sort_order: int | None = Field(default=None, ge=0, le=1000)
    is_active: bool = True

    @field_validator("code")
    @classmethod
    def _normalize_code(cls, v: str) -> str:
        v = v.strip().lower()
        if not _CODE_RE.match(v):
            raise ValueError(
                "code must be lowercase letters / digits / underscore "
                "(e.g. 'event_2026' or 'channel_partner')."
            )
        return v


class LeadSourceUpdate(BaseModel):
    label: str | None = Field(default=None, min_length=1, max_length=100)
    icon: str | None = Field(default=None, max_length=40)
    sort_order: int | None = Field(default=None, ge=0, le=1000)
    is_active: bool | None = None
