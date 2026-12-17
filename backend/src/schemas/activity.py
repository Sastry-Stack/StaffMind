
from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from pydantic import BaseModel, Field, model_validator

from src.models.activity_transcript import ActionItemStatus, ActivityType


class ActivityCreate(BaseModel):
    activity_type: ActivityType
    occurred_at: datetime
    subject: str | None = Field(default=None, max_length=500)
    body: str | None = None
    account_id: uuid.UUID | None = None
    contact_id: uuid.UUID | None = None
    lead_id: uuid.UUID | None = None
    opportunity_id: uuid.UUID | None = None
    requirement_id: uuid.UUID | None = None
    participants: dict[str, Any] | None = None
    call_outcome: str | None = Field(default=None, max_length=20)
    meeting_source: str | None = Field(default=None, max_length=30)
    pain_points: str | None = Field(default=None, max_length=4000)
    upcoming_projects: str | None = Field(default=None, max_length=4000)

    @model_validator(mode="after")
    def _validate_call_outcome(self) -> ActivityCreate:
        allowed = {"connected", "voicemail", "no_show", "left_message"}
        if self.call_outcome is not None and self.call_outcome not in allowed:
            raise ValueError(
                f"call_outcome must be one of {sorted(allowed)}."
            )
        return self

    @model_validator(mode="after")
    def _at_least_one_anchor(self) -> ActivityCreate:
        if not any(
            (
                self.account_id, self.contact_id, self.lead_id, self.opportunity_id,
                self.requirement_id,
            )
        ):
            raise ValueError(
                "Activity must be linked to at least one of: account_id, "
                "contact_id, lead_id, opportunity_id, requirement_id."
            )
        return self


class ActivityRead(BaseModel):
    id: uuid.UUID
    activity_type: ActivityType
    occurred_at: datetime
    subject: str | None
    body: str | None
    call_outcome: str | None = None
    account_id: uuid.UUID | None
    contact_id: uuid.UUID | None
    lead_id: uuid.UUID | None
    opportunity_id: uuid.UUID | None
    requirement_id: uuid.UUID | None = None
    participants: dict[str, Any] | None
    extracted_by_agent: bool
    hitl_approved_at: datetime | None
    account_name: str | None = None
    contact_name: str | None = None
    lead_subject: str | None = None
    opportunity_name: str | None = None
    requirement_title: str | None = None
    requirement_short_id: str | None = None
    owner_user_id: uuid.UUID | None = None
    owner_role: str | None = None
    owner_name: str | None = None
    meeting_source: str | None = None
    pain_points: str | None = None
    upcoming_projects: str | None = None

    model_config = {"from_attributes": True}


class ActivityList(BaseModel):
    items: list[ActivityRead]
    total: int


class ActionItemCreate(BaseModel):
    description: str = Field(..., min_length=1, max_length=2000)
    owner_user_id: uuid.UUID | None = None
    owner_role: str | None = Field(default=None, max_length=50)
    due_date: date | None = None
    opportunity_id: uuid.UUID | None = None
    lead_id: uuid.UUID | None = None
    requirement_id: uuid.UUID | None = None
    account_id: uuid.UUID | None = None
    contact_id: uuid.UUID | None = None
    source_activity_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def _linked(self) -> ActionItemCreate:
        if not (self.opportunity_id or self.lead_id or self.requirement_id
                or self.account_id or self.contact_id):
            raise ValueError("A task must be linked to a record.")
        return self


class ActionItemRead(BaseModel):
    id: uuid.UUID
    description: str
    owner_user_id: uuid.UUID | None
    owner_role: str | None
    due_date: date | None
    opportunity_id: uuid.UUID | None
    lead_id: uuid.UUID | None
    requirement_id: uuid.UUID | None = None
    account_id: uuid.UUID | None = None
    contact_id: uuid.UUID | None = None
    source_activity_id: uuid.UUID | None
    status: ActionItemStatus
    completed_at: datetime | None
    anchor_kind: str | None = None
    anchor_label: str | None = None

    model_config = {"from_attributes": True}


class ActionItemReschedule(BaseModel):
    due_date: date | None = None


class ActionItemList(BaseModel):
    items: list[ActionItemRead]
    total: int
