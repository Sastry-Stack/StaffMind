"""Target / Forecast / SOW schemas. Spec: §04.7."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, Field


class TargetUpsertRequest(BaseModel):
    fiscal_year: int = Field(..., ge=2020, le=2100)
    # quarter: 1..4 for a quarter-specific target, or None for an annual one.
    quarter: int | None = Field(default=None, ge=1, le=4)
    service_offering_id: uuid.UUID
    salesperson_user_id: uuid.UUID | None = None
    # region_id: set a target directly against a region (not inherited from
    # the salesperson's region). None = not region-scoped.
    region_id: uuid.UUID | None = None
    target_amount: Decimal = Field(..., ge=0)
    currency: str = Field(..., min_length=3, max_length=3)
    version: int = 1
    version_label: str | None = None


class TargetUpdateRequest(BaseModel):
    """In-place edit of a single target row (Phase 1 management screen).

    Only the amount + label are editable; the natural-key dimensions
    (fy/quarter/offering/salesperson/region) are immutable — to move a
    target to a different dimension, delete it and create a new one. A
    large reduction still trips the same down-size approval gate the
    re-plan path enforces.
    """

    target_amount: Decimal = Field(..., ge=0)
    version_label: str | None = None


class TargetBulkUpsertRequest(BaseModel):
    """Bulk upsert — powers the Plan Grid (set many reps'/regions' targets in
    one save). Each item is a normal TargetUpsertRequest; the whole batch is
    applied in a single transaction, so either all rows land or none do.
    """

    targets: list[TargetUpsertRequest] = Field(..., min_length=1, max_length=2000)


class CloneFromPriorFiscalRequest(BaseModel):
    """FR-T-11 — clone-from-prior-fiscal request body."""

    prior_fiscal_year: int = Field(..., ge=2020, le=2100)
    new_fiscal_year: int = Field(..., ge=2020, le=2100)
    version_label: str | None = None


class NewVersionRequest(BaseModel):
    """FR-T-10 — per-target re-plan body."""

    new_amount: Decimal = Field(..., ge=0)
    version_label: str | None = None


class TargetResponse(BaseModel):
    id: uuid.UUID
    fiscal_year: int
    quarter: int | None = None
    service_offering_id: uuid.UUID
    salesperson_user_id: uuid.UUID | None
    region_id: uuid.UUID | None = None
    target_amount: Decimal
    currency: str
    version: int
    version_label: str | None
    # V&R Closure #2 — FR-T-03. The paired pre-sales person for the
    # (salesperson, service_offering) tuple, when one is configured.
    # Read-only "shadow" attribution; underlying target stays against the
    # salesperson per the V&R Must.
    pre_sales_user_id: uuid.UUID | None = None
    pre_sales_user_name: str | None = None


class QuarterlyForecastRow(BaseModel):
    salesperson_user_id: uuid.UUID | None
    # The owner's display name, resolved server-side. None on the company-plan
    # row and None when the user record has gone -- the client must not fill
    # this in by re-fetching the role-gated user directory.
    name: str | None = None
    target: Decimal
    bob: Decimal
    won_to_date: Decimal
    provisional: Decimal
    in_pipeline: Decimal
    gap: Decimal


class QuarterlyForecastCumulative(BaseModel):
    target: Decimal
    bob: Decimal
    won_to_date: Decimal
    provisional: Decimal
    in_pipeline: Decimal
    gap: Decimal


class QuarterlyForecastResponse(BaseModel):
    fiscal_year: int
    quarter: int
    period_start: str
    period_end: str
    rows: list[QuarterlyForecastRow]
    cumulative: QuarterlyForecastCumulative
    bob_source_note: str


class SowAttachRequest(BaseModel):
    opportunity_id: uuid.UUID
    total_amount: Decimal = Field(..., ge=0)
    currency: str = Field(..., min_length=3, max_length=3)
    signed_at_iso: str | None = None
    payment_terms: dict[str, Any] = Field(default_factory=dict)
