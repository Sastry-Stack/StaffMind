
from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel, Field, HttpUrl

from src.models.opportunity import (
    ClosedLostReason,
    CloseOutcome,
    EngagementType,
    OppHeat,
    OppStage,
    OppSubStatus,
    PartnerType,
)


class OpportunityCreate(BaseModel):
    name: str = Field(..., min_length=3, max_length=255)
    account_id: uuid.UUID
    service_offering_id: uuid.UUID
    additional_service_offering_ids: list[uuid.UUID] = Field(default_factory=list)
    region_id: uuid.UUID
    tcv_currency: str = Field(..., min_length=3, max_length=3)
    tcv_amount: Decimal | None = None
    expected_close_date: date
    primary_contact_id: uuid.UUID | None = None
    engagement_type: EngagementType | None = None
    rfp_flag: bool = False
    poc_required: bool = False
    heat: OppHeat = OppHeat.COLD
    probability_pct: int = Field(default=0, ge=0, le=100)
    has_promise: bool = True


class ClmStatusInfo(BaseModel):
    nda_status: str | None = None
    msa_status: str | None = None
    sow_status: str | None = None
    redline_state: str | None = None
    last_synced_at: datetime | None = None


class ServiceOfferingRef(BaseModel):
    id: uuid.UUID
    name: str | None = None


class OpportunityResponse(BaseModel):
    id: uuid.UUID
    short_id: str
    name: str
    account_id: uuid.UUID | None
    source_account_name: str | None = None
    service_offering_id: uuid.UUID
    region_id: uuid.UUID | None
    owner_user_id: uuid.UUID
    stage: OppStage
    stage_changed_at: datetime
    sub_status: OppSubStatus | None
    heat: OppHeat
    probability_pct: int
    has_promise: bool
    tcv_amount: Decimal | None
    tcv_currency: str
    expected_close_date: date | None
    engagement_type: EngagementType | None
    rfp_flag: bool
    poc_required: bool
    close_outcome: CloseOutcome | None
    close_outcome_at: datetime | None
    closed_lost_reason: ClosedLostReason | None
    closed_lost_competitor: str | None
    closed_lost_notes: str | None
    closed_won_reasons: list[str] = Field(default_factory=list)
    closed_won_notes: str | None = None
    notes: str | None = None
    competitor_intel: str | None = None
    clm_status: ClmStatusInfo | None = None
    is_pass_through: bool
    created_at: datetime
    originating_lead_id: uuid.UUID | None = None
    primary_contact_id: uuid.UUID | None = None
    account_name: str | None = None
    owner_name: str | None = None
    region_name: str | None = None
    primary_contact_name: str | None = None
    service_offering_name: str | None = None
    additional_service_offerings: list[ServiceOfferingRef] = Field(default_factory=list)
    days_in_stage: int = 0
    source_system: str | None = None
    source_record_id: str | None = None
    won_amount: Decimal | None = None
    won_currency: str | None = None
    won_amount_source: str | None = None


class StageChangeRequest(BaseModel):
    new_stage: OppStage
    reason: str | None = None


class ReopenClosedLostRequest(BaseModel):
    reason: str = Field(..., min_length=1, max_length=1000)


class RevertWonRequest(BaseModel):
    reason: str = Field(..., min_length=1, max_length=1000)


class SubStatusRequest(BaseModel):
    sub_status: OppSubStatus | None = None


class HeatRequest(BaseModel):
    heat: OppHeat


class ProbabilityRequest(BaseModel):
    probability_pct: int = Field(..., ge=0, le=100)


class PromiseRequest(BaseModel):
    has_promise: bool


class CloseWonRequest(BaseModel):
    provisional: bool = True
    reasons: list[str] | None = None
    reason: str | None = Field(default=None, max_length=255)
    notes: str | None = None
    won_exception_reason: str | None = Field(default=None, max_length=50)
    evidence_ref: str | None = Field(default=None, max_length=500)
    won_amount: Decimal | None = Field(
        default=None, ge=0, max_digits=14, decimal_places=2
    )
    won_currency: str | None = Field(
        default=None, min_length=3, max_length=3, pattern="^[A-Za-z]{3}$"
    )

    @property
    def resolved_reasons(self) -> list[str] | None:
        if self.reasons is not None:
            return self.reasons
        if self.reason is not None:
            trimmed = self.reason.strip()
            return [trimmed] if trimmed else []
        return None


class CloseLostRequest(BaseModel):
    reason: ClosedLostReason
    competitor: str | None = None
    notes: str | None = None


class DownSizeRequest(BaseModel):
    new_tcv: Decimal = Field(..., ge=0)
    currency: str = Field(..., min_length=3, max_length=3)
    new_end_date: date | None = None
    reason: str | None = None
    supporting_email_ref: str | None = None


class PartnerRequest(BaseModel):
    partner_name: str = Field(..., min_length=2, max_length=255)
    partner_type: PartnerType


class PartnerResponse(BaseModel):

    id: uuid.UUID
    opportunity_id: uuid.UUID
    partner_name: str
    partner_type: PartnerType
    created_at: datetime


class OpportunityDetailsUpdate(BaseModel):

    name: str | None = Field(default=None, min_length=3, max_length=255)
    tcv_amount: Decimal | None = Field(default=None, ge=0)
    tcv_currency: str | None = Field(default=None, min_length=3, max_length=3)
    expected_close_date: date | None = None
    notes: str | None = None
    competitor_intel: str | None = None
    region_id: uuid.UUID | None = None
    primary_contact_id: uuid.UUID | None = None
    service_offering_id: uuid.UUID | None = None
    account_id: uuid.UUID | None = None
    engagement_type: EngagementType | None = None


class ProposalUrlBody(BaseModel):

    url: HttpUrl | None = None


class ConvertLeadRequest(BaseModel):

    name: str = Field(..., min_length=3, max_length=255)
    service_offering_id: uuid.UUID
    additional_service_offering_ids: list[uuid.UUID] = Field(default_factory=list)
    tcv_currency: str = Field(..., min_length=3, max_length=3)
    tcv_amount: Decimal | None = None
    expected_close_date: date | None = None
    engagement_type: EngagementType | None = None
    rfp_flag: bool = False
    poc_required: bool = False
    heat: OppHeat = OppHeat.COLD
    probability_pct: int = Field(default=0, ge=0, le=100)
    has_promise: bool = True
    auto_account_name: str | None = Field(default=None, min_length=2, max_length=255)
    lead_notes: str | None = Field(default=None, max_length=4000)
