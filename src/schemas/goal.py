"""Goal schemas. Spec: §04.6, §05.08."""

from __future__ import annotations

import uuid
from decimal import Decimal

from pydantic import BaseModel, Field

from src.models.goal import GoalStatus


class GoalCreate(BaseModel):
    account_id: uuid.UUID
    name: str = Field(..., min_length=2, max_length=255)
    target_currency: str = Field(..., min_length=3, max_length=3)
    fiscal_year: int = Field(..., ge=2020, le=2100)
    target_tcv: Decimal | None = None


class GoalUpdate(BaseModel):
    """All fields optional — a PATCH leaves anything omitted untouched
    (same convention as OpportunityService.update_details)."""
    name: str | None = Field(None, min_length=2, max_length=255)
    target_currency: str | None = Field(None, min_length=3, max_length=3)
    fiscal_year: int | None = Field(None, ge=2020, le=2100)
    target_tcv: Decimal | None = None
    clear_target_tcv: bool = False  # explicit clear, since target_tcv=None means "unchanged"


class GoalResponse(BaseModel):
    id: uuid.UUID
    account_id: uuid.UUID
    name: str
    target_tcv: Decimal | None
    target_currency: str
    fiscal_year: int
    status: GoalStatus


class GoalRollupResponse(BaseModel):
    target: Decimal
    won_to_date: Decimal
    provisional_won: Decimal
    in_pipeline: Decimal
    gap: Decimal
    tagged_opportunities: int


class GoalStatusRequest(BaseModel):
    status: GoalStatus
