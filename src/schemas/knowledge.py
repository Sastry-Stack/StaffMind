"""Knowledge Base schemas."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, Field


class KnowledgeArticleCreate(BaseModel):
    title: str = Field(..., min_length=2, max_length=255)
    category: str = Field(default="General", min_length=1, max_length=80)
    body: str = ""
    tags: str | None = None
    is_published: bool = True


class KnowledgeArticleUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=2, max_length=255)
    category: str | None = Field(default=None, min_length=1, max_length=80)
    body: str | None = None
    tags: str | None = None
    is_published: bool | None = None


class KnowledgeArticleResponse(BaseModel):
    id: uuid.UUID
    title: str
    category: str
    body: str
    tags: str | None
    is_published: bool
    author_user_id: uuid.UUID | None
    author_name: str | None = None
    created_at: datetime
    updated_at: datetime
