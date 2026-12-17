
from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, Field


class TargetUpsertRequest(BaseModel):
    fiscal_year: int = Field(..., ge=2020, le=2100)
    quarter: int | None = Field(default=None, ge=1, le=4)
    service_offering_id: uuid.UUID
    salesperson_user_id: uuid.UUID | None = None
    region_id: uuid.UUID | None = None
    target_amount: Decimal = Field(..., ge=0)
    currency: str = Field(..., min_length=3, max_length=3)
    version: int = 1
    version_label: str | None = None


class TargetUpdateRequest(BaseModel):

    target_amount: Decimal = Field(..., ge=0)
    version_label: str | None = None


class TargetBulkUpsertRequest(BaseModel):

    targets: list[TargetUpsertRequest] = Field(..., min_length=1, max_length=2000)


class CloneFromPriorFiscalRequest(BaseModel):

    prior_fiscal_year: int = Field(..., ge=2020, le=2100)
    new_fiscal_year: int = Field(..., ge=2020, le=2100)
    version_label: str | None = None


class NewVersionRequest(BaseModel):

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
    pre_sales_user_id: uuid.UUID | None = None
    pre_sales_user_name: str | None = None


class QuarterlyForecastRow(BaseModel):
    salesperson_user_id: uuid.UUID | None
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
