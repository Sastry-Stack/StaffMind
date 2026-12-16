"""Shared response shapes per docs/04-api-contract.md §4.0."""

from __future__ import annotations

import uuid
from typing import Any, Generic, TypeVar

from pydantic import BaseModel, Field

T = TypeVar("T")


class BulkIdsRequest(BaseModel):
    """Generic id-list payload for bulk lifecycle ops (delete/restore/
    deactivate). Reused across entities — contacts keeps its own
    contact-scoped variant for back-compat, new grids use this."""

    ids: list[uuid.UUID] = Field(..., min_length=1, max_length=200)


class BulkOperationResponse(BaseModel):
    """Count of rows actually changed (already-in-target rows aren't
    double-counted)."""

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
    """The core of `GET /api/v1/health` — the part this model owns.

    The comment here used to say `"unhealthy"`, a value the endpoint has never
    emitted; it says `"fail"`. A contract that names a state nobody produces is
    worse than no contract, because the reader writes their alert against it.

    The response body is a SUPERSET of this model (`email`, `not_in_use`): the
    handler returns a JSONResponse so it can choose 503, which means no
    response_model ever validated it. See the comment on `routers.health.health`
    for why that declaration was dropped instead of this model being grown.
    """

    status: str  # "ok" | "degraded" | "fail"
    version: str
    #: per-service: "ok" | "fail" | "not_in_use" (deployed, used by nothing)
    services: dict[str, str]
