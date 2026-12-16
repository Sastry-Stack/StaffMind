"""Lead status display schemas.

Phase 1 thin-slice of the Leads redesign — admin-editable display
attributes for the backend LeadStatus enum. `code` is read-only and
locked to the enum (src/models/lead.py::LeadStatus).
"""

from __future__ import annotations

import uuid

from pydantic import BaseModel, Field


class LeadStatusDisplayResponse(BaseModel):
    id: uuid.UUID
    code: str
    label: str
    color: str
    icon: str | None
    sort_order: int
    show_as_kpi_card: bool
    is_active: bool


class LeadStatusDisplayUpdate(BaseModel):
    """All fields optional — PATCH semantics. Code cannot be changed."""
    label: str | None = Field(default=None, min_length=1, max_length=100)
    color: str | None = Field(default=None, min_length=1, max_length=40)
    icon: str | None = Field(default=None, max_length=40)
    sort_order: int | None = Field(default=None, ge=0, le=1000)
    show_as_kpi_card: bool | None = None
    is_active: bool | None = None
