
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
    name: str | None = Field(default=None, min_length=1, max_length=100)
    is_active: bool | None = None
