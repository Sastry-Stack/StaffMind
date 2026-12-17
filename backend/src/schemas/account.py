
from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field

from src.models.account import RevenueBand


class _AccountFundamentals(BaseModel):
    domain: str | None = None
    website: str | None = Field(default=None, max_length=255)
    phone: str | None = Field(default=None, max_length=50)
    country: str | None = Field(default=None, max_length=100)
    industry_type_id: uuid.UUID | None = None
    ownership: str | None = Field(default=None, max_length=30)
    employee_count: int | None = Field(default=None, ge=0)
    public_revenue_usd: Decimal | None = Field(
        default=None, ge=0, max_digits=18, decimal_places=2
    )
    revenue_band: RevenueBand | None = None
    parent_account_id: uuid.UUID | None = None
    primary_contact_id: uuid.UUID | None = None
    address_street1: str | None = Field(default=None, max_length=255)
    address_street2: str | None = Field(default=None, max_length=255)
    address_city: str | None = Field(default=None, max_length=120)
    address_state: str | None = Field(default=None, max_length=120)
    address_postal_code: str | None = Field(default=None, max_length=20)
    description: str | None = Field(default=None, max_length=4000)
    agreement_status: Literal["none", "msa_active", "previously_pursued", "personal_connect"] | None = None
    agreement_date: date | None = None
    agreement_end_date: date | None = None


class AccountCreate(_AccountFundamentals):
    name: str = Field(..., min_length=1, max_length=255)
    region_id: uuid.UUID | None = None


class AccountUpdate(_AccountFundamentals):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    region_id: uuid.UUID | None = None


class AccountResponse(BaseModel):
    id: uuid.UUID
    name: str
    normalized_name: str
    domain: str | None
    country: str | None
    region_id: uuid.UUID | None
    industry: str | None
    industry_type_id: uuid.UUID | None = None
    account_status: str
    is_sister_company: bool
    owner_user_id: uuid.UUID | None
    revenue_band: str | None = None
    region_name: str | None = None
    contacts_count: int = 0
    open_opportunities: int = 0
    won_opportunities: int = 0
    lost_opportunities: int = 0
    total_open_tcv: str = "0"
    last_activity_at: str | None = None
    created_at: str | None = None
    website: str | None = None
    phone: str | None = None
    ownership: str | None = None
    employee_count: int | None = None
    public_revenue_usd: str | None = None
    address_street1: str | None = None
    address_street2: str | None = None
    address_city: str | None = None
    address_state: str | None = None
    address_postal_code: str | None = None
    description: str | None = None
    parent_account_id: uuid.UUID | None = None
    parent_account_name: str | None = None
    primary_contact_id: uuid.UUID | None = None
    primary_contact_name: str | None = None
    division: str = "services"
    agreement_status: str | None = None
    agreement_date: date | None = None
    agreement_end_date: date | None = None
    open_requirements: int = 0
    positions_won: int = 0


class AccountDedupCandidate(BaseModel):
    id: uuid.UUID
    name: str
    normalized_name: str
    similarity: float = Field(..., ge=0.0, le=1.0)


class AccountDedupResponse(BaseModel):
    candidates: list[AccountDedupCandidate]
