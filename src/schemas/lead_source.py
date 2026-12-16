"""Lead source schemas.

Phase 1 slice 2 of the Leads redesign — admin-editable display attributes
for lead source codes. Since migration 0020, the source taxonomy is no
longer a Postgres enum: admins can create new codes (is_system=false) and
disable any code without a schema change. System-seeded codes (the
original 8 SourceChannel values) are marked is_system=true and protected
from deletion to avoid orphaning historical leads.
"""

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
    """Body for POST /lead-sources. Code is lowercase snake (matches the
    convention of the seeded system codes). Label is what reps see in the
    dropdown; icon is an optional emoji or shortcode."""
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
    """All fields optional — PATCH semantics. Code cannot be changed; create
    a new row if you need a different code."""
    label: str | None = Field(default=None, min_length=1, max_length=100)
    icon: str | None = Field(default=None, max_length=40)
    sort_order: int | None = Field(default=None, ge=0, le=1000)
    is_active: bool | None = None
