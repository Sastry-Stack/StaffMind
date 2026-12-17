
from __future__ import annotations

import uuid
from datetime import date, datetime

from pydantic import BaseModel, EmailStr, Field


class ContactCreate(BaseModel):
    account_id: uuid.UUID
    first_name: str = Field(..., min_length=1, max_length=100)
    last_name: str = Field(..., min_length=1, max_length=100)
    email: EmailStr
    phone: str | None = None
    title: str | None = None
    linkedin_url: str | None = None
    is_primary: bool = False
    is_decision_maker: bool = False
    is_influencer: bool = False
    owner_user_id: uuid.UUID | None = None
    lifecycle_stage: str | None = Field(default=None, max_length=40)
    lead_status: str | None = Field(default=None, max_length=40)
    preferred_channel: str | None = Field(default=None, max_length=40)
    last_interaction_at: datetime | None = None
    notes: str | None = None
    is_hiring_manager: bool = False
    contact_department: str | None = Field(default=None, max_length=150)
    reports_to: str | None = Field(default=None, max_length=150)
    team_size: str | None = Field(default=None, max_length=50)
    hires_for: str | None = Field(default=None, max_length=255)
    contact_source: str | None = Field(default=None, max_length=100)
    location: str | None = Field(default=None, max_length=150)
    next_follow_up_on: date | None = None
    next_follow_up_note: str | None = Field(default=None, max_length=500)


class ContactUpdate(BaseModel):
    account_id: uuid.UUID | None = None
    first_name: str | None = Field(default=None, min_length=1, max_length=100)
    last_name: str | None = Field(default=None, min_length=1, max_length=100)
    email: EmailStr | None = None
    phone: str | None = None
    title: str | None = None
    linkedin_url: str | None = None
    is_primary: bool | None = None
    is_decision_maker: bool | None = None
    is_influencer: bool | None = None
    owner_user_id: uuid.UUID | None = None
    lifecycle_stage: str | None = Field(default=None, max_length=40)
    lead_status: str | None = Field(default=None, max_length=40)
    preferred_channel: str | None = Field(default=None, max_length=40)
    last_interaction_at: datetime | None = None
    notes: str | None = None
    is_hiring_manager: bool | None = None
    contact_department: str | None = Field(default=None, max_length=150)
    reports_to: str | None = Field(default=None, max_length=150)
    team_size: str | None = Field(default=None, max_length=50)
    hires_for: str | None = Field(default=None, max_length=255)
    contact_source: str | None = Field(default=None, max_length=100)
    location: str | None = Field(default=None, max_length=150)
    next_follow_up_on: date | None = None
    next_follow_up_note: str | None = Field(default=None, max_length=500)


class BulkOwnerAssignment(BaseModel):
    contact_id: uuid.UUID
    owner_user_id: uuid.UUID | None = None


class BulkAssignOwnerRequest(BaseModel):
    assignments: list[BulkOwnerAssignment] = Field(..., min_length=1, max_length=200)


class BulkAssignOwnerResponse(BaseModel):
    previous_assignments: list[BulkOwnerAssignment]
    updated: int


class BulkContactIdsRequest(BaseModel):
    contact_ids: list[uuid.UUID] = Field(..., min_length=1, max_length=200)


class BulkOperationResponse(BaseModel):
    affected: int


class ContactResponse(BaseModel):
    id: uuid.UUID
    is_hiring_manager: bool = False
    contact_department: str | None = None
    reports_to: str | None = None
    team_size: str | None = None
    hires_for: str | None = None
    contact_source: str | None = None
    location: str | None = None
    next_follow_up_on: date | None = None
    next_follow_up_note: str | None = None
    account_id: uuid.UUID | None
    first_name: str | None
    last_name: str | None
    email: str | None
    phone: str | None
    title: str | None
    linkedin_url: str | None
    is_primary: bool
    is_decision_maker: bool
    is_influencer: bool

    created_at: datetime | None = None
    owner_user_id: uuid.UUID | None = None
    owner_name: str | None = None
    account_name: str | None = None
    account_open_opps: int = 0
    account_won_opps: int = 0
    account_lost_opps: int = 0
    last_activity_at: datetime | None = None
    latest_lead_status: str | None = None
    latest_lead_status_label: str | None = None
    opportunities_count: int | None = None
    lifecycle_stage: str | None = None
    lead_status: str | None = None
    preferred_channel: str | None = None
    last_interaction_at: datetime | None = None
    notes: str | None = None
    region_name: str | None = None
