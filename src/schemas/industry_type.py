"""Industry Type schemas (UAT fix 2026-08-25).

Surfaced by GET /api/v1/industry-types so the Account create/edit forms can
populate a real searchable <Select> instead of a free-text box. Since the
admin CRUD slice is tiny, write schemas live alongside the read one (mirrors
src/schemas/region.py).
"""

from __future__ import annotations

import uuid

from pydantic import BaseModel, Field


class IndustryTypeResponse(BaseModel):
    id: uuid.UUID
    name: str
    is_active: bool = True


class IndustryTypeCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    is_active: bool = True


class IndustryTypeUpdate(BaseModel):
    """All fields optional — PATCH semantics."""
    name: str | None = Field(default=None, min_length=1, max_length=100)
    is_active: bool | None = None
