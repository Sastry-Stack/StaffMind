"""Bookmark request/response shapes."""

from __future__ import annotations

import uuid

from pydantic import BaseModel, Field


class BookmarkCreate(BaseModel):
    entity_type: str = Field(..., min_length=1, max_length=20)
    entity_id: uuid.UUID
    label: str = Field(..., min_length=1, max_length=255)


class BookmarkResponse(BaseModel):
    id: uuid.UUID
    entity_type: str
    entity_id: uuid.UUID
    label: str
    created_at: str | None = None
