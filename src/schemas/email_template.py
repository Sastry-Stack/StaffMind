"""Email template schemas."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, Field


class EmailTemplateCreate(BaseModel):
    name: str = Field(..., min_length=2, max_length=255)
    category: str = Field(default="General", min_length=1, max_length=80)
    subject: str = Field(default="", max_length=500)
    body: str = ""
    is_shared: bool = True


class EmailTemplateUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=255)
    category: str | None = Field(default=None, min_length=1, max_length=80)
    subject: str | None = Field(default=None, max_length=500)
    body: str | None = None
    is_shared: bool | None = None


class EmailTemplateResponse(BaseModel):
    id: uuid.UUID
    name: str
    category: str
    subject: str
    body: str
    is_shared: bool
    author_user_id: uuid.UUID | None
    author_name: str | None = None
    created_at: datetime
    updated_at: datetime
