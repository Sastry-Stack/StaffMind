
from __future__ import annotations

import uuid

from pydantic import BaseModel, Field


class LeadSubChannelResponse(BaseModel):
    id: uuid.UUID
    source_channel: str
    label: str
    icon: str | None
    sort_order: int
    is_active: bool


class LeadSubChannelCreate(BaseModel):
    source_channel: str = Field(..., min_length=2, max_length=40)
    label: str = Field(..., min_length=1, max_length=100)
    icon: str | None = Field(default=None, max_length=40)
    sort_order: int | None = Field(default=None, ge=0, le=1000)
    is_active: bool = True


class LeadSubChannelUpdate(BaseModel):
    label: str | None = Field(default=None, min_length=1, max_length=100)
    icon: str | None = Field(default=None, max_length=40)
    sort_order: int | None = Field(default=None, ge=0, le=1000)
    is_active: bool | None = None
