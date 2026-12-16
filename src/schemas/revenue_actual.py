"""Ledger 4 — Actuals API schemas."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel, Field


class RevenueActualCreate(BaseModel):
    opportunity_id: uuid.UUID
    amount: Decimal = Field(description="Signed: positive recognition or negative correction.")
    currency: str = Field(min_length=3, max_length=3)
    recognized_at: datetime
    note: str | None = None
    source_reference: str | None = None


class RevenueActualRead(BaseModel):
    id: uuid.UUID
    opportunity_id: uuid.UUID
    fiscal_year: int
    fiscal_period: int
    period_start: date
    period_end: date
    amount: Decimal
    currency: str
    source: str
    source_reference: str | None
    recognized_at: datetime
    entered_by_user_id: uuid.UUID | None
    note: str | None

    model_config = {"from_attributes": True}


class RevenueActualList(BaseModel):
    items: list[RevenueActualRead]
    total: int


class PmoActualsFeedItem(BaseModel):
    opportunity_id: uuid.UUID
    amount: Decimal
    currency: str = Field(min_length=3, max_length=3)
    recognized_at: datetime
    source_reference: str


class PmoActualsFeedBatch(BaseModel):
    org_slug: str
    items: list[PmoActualsFeedItem]
