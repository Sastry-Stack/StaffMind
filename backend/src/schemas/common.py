
from __future__ import annotations

import uuid
from typing import Any, Generic, TypeVar

from pydantic import BaseModel, Field

T = TypeVar("T")


class BulkIdsRequest(BaseModel):

    ids: list[uuid.UUID] = Field(..., min_length=1, max_length=200)


class BulkOperationResponse(BaseModel):

    affected: int


class ErrorBody(BaseModel):
    code: str
    message: str
    details: dict[str, Any] = Field(default_factory=dict)


class ErrorResponse(BaseModel):
    error: ErrorBody


class PaginatedResponse(BaseModel, Generic[T]):
    items: list[T]
    total: int
    page: int
    page_size: int


class HealthStatus(BaseModel):

    status: str
    version: str
    services: dict[str, str]
