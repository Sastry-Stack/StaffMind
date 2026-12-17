
from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, EmailStr, Field

from src.models.lead import LeadStatus, MqlStatus, SqlStatus


class LeadCreate(BaseModel):
    subject: str = Field(..., min_length=3, max_length=500)
    source_channel: str = Field(..., min_length=1, max_length=40)
    source_sub_channel: str | None = Field(default=None, max_length=100)
    region_id: uuid.UUID
    account_id: uuid.UUID | None = None
    primary_contact_id: uuid.UUID | None = None
    estimated_value: Decimal | None = Field(default=None, ge=0)
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    contact_first_name: str | None = Field(default=None, max_length=100)
    contact_last_name: str | None = Field(default=None, max_length=100)
    contact_email: EmailStr | None = Field(default=None, max_length=255)
    contact_phone: str | None = Field(default=None, max_length=50)
    contact_title: str | None = Field(default=None, max_length=150)
    company_name: str | None = Field(default=None, max_length=255)
    company_website: str | None = Field(default=None, max_length=255)
    company_industry_type_id: uuid.UUID | None = None
    company_employee_count: int | None = Field(default=None, ge=0)
    company_city: str | None = Field(default=None, max_length=120)
    company_country: str | None = Field(default=None, min_length=2, max_length=2)
    description: str | None = Field(default=None, max_length=4000)
    mql_approved: bool = False
    mql_score: Decimal | None = Field(default=None, ge=0, le=100)
    sql_approved: bool = False


class LeadUpdate(BaseModel):

    subject: str | None = Field(default=None, min_length=3, max_length=500)
    source_channel: str | None = Field(default=None, min_length=1, max_length=40)
    source_sub_channel: str | None = Field(default=None, max_length=100)
    account_id: uuid.UUID | None = None
    region_id: uuid.UUID | None = None
    primary_contact_id: uuid.UUID | None = None
    estimated_value: Decimal | None = Field(default=None, ge=0)
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    contact_first_name: str | None = Field(default=None, max_length=100)
    contact_last_name: str | None = Field(default=None, max_length=100)
    contact_email: EmailStr | None = Field(default=None, max_length=255)
    contact_phone: str | None = Field(default=None, max_length=50)
    contact_title: str | None = Field(default=None, max_length=150)
    company_name: str | None = Field(default=None, max_length=255)
    company_website: str | None = Field(default=None, max_length=255)
    company_industry_type_id: uuid.UUID | None = None
    company_employee_count: int | None = Field(default=None, ge=0)
    company_city: str | None = Field(default=None, max_length=120)
    company_country: str | None = Field(default=None, min_length=2, max_length=2)
    description: str | None = Field(default=None, max_length=4000)


class LeadBantUpdate(BaseModel):

    budget: bool | None = None
    authority: bool | None = None
    need: bool | None = None
    timeline: bool | None = None
    competitive: bool | None = None


class LeadResponse(BaseModel):
    id: uuid.UUID
    subject: str
    source_channel: str | None
    source_sub_channel: str | None
    status: LeadStatus
    mql_status: MqlStatus
    sql_status: SqlStatus
    mql_score: float | None = None
    mql_scored_at: datetime | None = None
    mql_approved_at: datetime | None = None
    mql_approved_by: uuid.UUID | None = None
    mql_approved_by_name: str | None = None
    sql_approved_at: datetime | None = None
    sql_approved_by: uuid.UUID | None = None
    sql_approved_by_name: str | None = None
    has_promise: bool
    account_id: uuid.UUID | None
    primary_contact_id: uuid.UUID | None
    owner_user_id: uuid.UUID | None
    region_id: uuid.UUID | None
    first_contact_at: datetime | None
    created_at: datetime
    is_deleted: bool = False
    estimated_value: Decimal | None = None
    currency: str | None = None
    contact_first_name: str | None = None
    contact_last_name: str | None = None
    contact_email: str | None = None
    contact_phone: str | None = None
    contact_title: str | None = None
    company_name: str | None = None
    company_website: str | None = None
    company_industry_type_id: uuid.UUID | None = None
    company_employee_count: int | None = None
    company_city: str | None = None
    company_country: str | None = None
    description: str | None = None
    account_name: str | None = None
    primary_contact_name: str | None = None
    owner_name: str | None = None
    region_name: str | None = None
    source_system: str | None = None
    source_record_id: str | None = None
    bant_state: dict | None = None
    converted_opportunity_id: uuid.UUID | None = None


class MqlApproveRequest(BaseModel):
    score: float | None = Field(default=None, ge=0, le=100)
    rationale: str | None = Field(default=None, max_length=2000)


class LeadReopenRequest(BaseModel):

    reason: str = Field(min_length=1, max_length=2000)


class MqlRejectRequest(BaseModel):
    reason: str | None = None


class LeadScoreRequest(BaseModel):

    mql_score: float = Field(ge=0, le=100)
    agent_recommended: bool = False


class SqlActionRequest(BaseModel):
    reason: str | None = None
    bant_override: bool = False


class PromiseRequest(BaseModel):
    has_promise: bool


class CloseLeadRequest(BaseModel):
    reason: str = Field(..., min_length=2)


class ReassignRequest(BaseModel):
    new_owner_user_id: uuid.UUID


class ChangeStatusRequest(BaseModel):

    new_status: LeadStatus
    reason: str | None = Field(default=None, max_length=500)


class LeadFromEmailRequest(BaseModel):

    sender_address: str = Field(..., max_length=255)
    sender_name: str | None = Field(default=None, max_length=200)
    subject: str = Field(..., min_length=1, max_length=500)
    body_text: str = Field(default="", max_length=200_000)
    org_slug: str = Field(
        ..., max_length=100, description="Routing slug extracted from To: address."
    )
    region_code: str | None = Field(
        default=None,
        max_length=10,
        description="Region inferred from sender or " "explicit X-Region header.",
    )
    source_channel: str = Field(default="inbound_marketing", min_length=1, max_length=40)
    received_at: datetime | None = None
    message_id: str | None = Field(
        default=None, max_length=998, description="RFC-822 Message-ID for dedup."
    )


class LeadFromTeamsRequest(BaseModel):

    subject: str = Field(..., min_length=1, max_length=500)
    teams_user_id: str = Field(..., max_length=200)
    teams_channel_id: str | None = Field(default=None, max_length=200)
    notes: str | None = Field(default=None, max_length=5000)
    account_id: uuid.UUID | None = None
