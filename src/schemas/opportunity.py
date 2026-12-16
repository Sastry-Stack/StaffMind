"""Opportunity schemas. Spec: §04.5, §05.05..05.07, §05.13."""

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
    # Additional (non-primary) offerings for a multi-service deal — informational
    # only; `service_offering_id` above remains the primary that owns revenue/BoB.
    additional_service_offering_ids: list[uuid.UUID] = Field(default_factory=list)
    region_id: uuid.UUID
    tcv_currency: str = Field(..., min_length=3, max_length=3)
    tcv_amount: Decimal | None = None
    # REQUIRED on this schema, and deliberately not on `ConvertLeadRequest`
    # (UAT 2026-08-26). This is the DIRECT create endpoint — the two "new
    # opportunity" forms — where the rep is choosing to open a deal and knows
    # when they expect it to land. A dateless deal sits in no forecast period,
    # so it counts for nothing; the field being optional here is what let both
    # forms enforce it in the browser only, with nothing behind them.
    #
    # The three other creation callers are unaffected because they bypass this
    # schema and call `OpportunityService.create` directly: `convert_lead`
    # (optional by design — see stage_transitions.validate_stage_transition for
    # why forcing a guess at convert time is worse than a null), bulk CSV import,
    # and the historical D365 migration.
    expected_close_date: date
    primary_contact_id: uuid.UUID | None = None
    engagement_type: EngagementType | None = None
    rfp_flag: bool = False
    poc_required: bool = False
    heat: OppHeat = OppHeat.COLD
    probability_pct: int = Field(default=0, ge=0, le=100)
    has_promise: bool = True


class ClmStatusInfo(BaseModel):
    """Snapshot of the external CLM tool's view of a deal's contract
    paperwork. Mirror of `claim_status_surface` (Iron Rule 2 — Claim is
    the source of truth; StaffMind stores a read-only cache). All fields nullable
    because Claim may have no record yet (deal hasn't entered legal yet).
    """
    nda_status: str | None = None
    msa_status: str | None = None
    sow_status: str | None = None
    redline_state: str | None = None
    last_synced_at: datetime | None = None


class ServiceOfferingRef(BaseModel):
    """A lightweight {id, name} reference to a service offering — used for the
    additional (non-primary) offerings on a multi-service opportunity."""
    id: uuid.UUID
    name: str | None = None


class OpportunityResponse(BaseModel):
    id: uuid.UUID
    short_id: str
    name: str
    #: None for an IMPORTED deal whose customer is not in the StaffMind yet (0076).
    #: `source_account_name` below carries the company the file named, so the
    #: UI can show WHO the deal is with and who to link it to. Required on
    #: `OpportunityCreate` — a human creating a deal knows the customer.
    account_id: uuid.UUID | None
    #: The company an import named but could not match. Rendered beside the
    #: missing account rather than left in an audit row.
    source_account_name: str | None = None
    service_offering_id: uuid.UUID
    #: None for an imported deal with no territory to inherit (0076).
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
    # Win-side audit fields, parallel to the closed_lost_* trio above.
    # Free-text (no enum) because win reasons aren't analytically categorised
    # the same way losses are, and MULTI-VALUED since 2026-08-13 — a deal is
    # rarely won for a single reason. Empty list = none recorded.
    closed_won_reasons: list[str] = Field(default_factory=list)
    closed_won_notes: str | None = None
    notes: str | None = None
    # Live competitor intelligence (multi-line narrative for ongoing deals).
    # Stored separately from closed_lost_competitor so an active deal's
    # competitive context survives across won/lost transitions.
    competitor_intel: str | None = None
    # CLM (Contract Lifecycle Management) mirror — populated by the
    # ClaimStatusService from the external CLM tool (Claim) when present.
    # NULL means no Claim record exists yet for this deal (it hasn't
    # entered legal review). Read-only — Claim is the source of truth.
    clm_status: ClmStatusInfo | None = None
    is_pass_through: bool
    created_at: datetime
    # The lead this opportunity was promoted from. NULL for opportunities
    # created directly (no lead origin) or for legacy rows from before the
    # column existed. Surfaced so the Deal detail page can deep-link back
    # to the originating lead.
    originating_lead_id: uuid.UUID | None = None
    # Primary contact at the customer for this deal. Editable from the
    # side-panel DETAILS section. Denormalized name comes from the
    # response builder so the UI doesn't have to re-fetch the contact row.
    primary_contact_id: uuid.UUID | None = None
    # Denormalized display fields populated by the router (FIX-5).
    # These avoid the N+1 + UUID-only contract gap flagged in UI-AUDIT FM-011..FM-017.
    account_name: str | None = None
    owner_name: str | None = None
    region_name: str | None = None
    primary_contact_name: str | None = None
    service_offering_name: str | None = None
    # Additional (non-primary) offerings for a multi-service deal — display only.
    additional_service_offerings: list[ServiceOfferingRef] = Field(default_factory=list)
    days_in_stage: int = 0
    # Import provenance (0055) — read-only. Answers "where did this deal
    # come from?" and lets reconciliation match rows to their source system.
    source_system: str | None = None
    source_record_id: str | None = None
    # The captured FINAL amount (0071) — read-only here; written only through
    # close-won. NULL means "not captured", in which case every won-revenue
    # read falls back to `tcv_amount`, so the UI must NOT render a blank as
    # "won nothing". `won_amount_source` is what lets a reader tell a human's
    # figure from a contracted one.
    won_amount: Decimal | None = None
    won_currency: str | None = None
    won_amount_source: str | None = None


class StageChangeRequest(BaseModel):
    new_stage: OppStage
    reason: str | None = None


class ReopenClosedLostRequest(BaseModel):
    """FR-OC-09 — re-open a closed-lost opportunity. `reason` is required so
    the audit trail can explain why the deal is back in play."""
    reason: str = Field(..., min_length=1, max_length=1000)


class RevertWonRequest(BaseModel):
    """The governed Won-correction. `reason` is mandatory — the audit trail
    must explain why revenue left the book."""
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
    # Optional audit fields surfaced by the Mark-Deal-as-Won modal.
    # `reasons` is the multi-select capture (free-text labels, 2026-08-13);
    # `notes` is the custom text shown when the user picks "Other". Nullable for
    # back-compat with callers that close without specifying them.
    reasons: list[str] | None = None
    #: DEPRECATED single-value form, kept so a browser still running the old
    #: bundle does not silently lose the field mid-rollout: pydantic ignores
    #: unknown keys, so dropping `reason` outright would have accepted the
    #: request and thrown the reason away. Read `resolved_reasons`, never
    #: either field directly.
    reason: str | None = Field(default=None, max_length=255)
    notes: str | None = None
    # RD §C.2 evidence gate — a HARD win with no executed/linked contract must
    # name a governed exception + an evidence reference (a PO#, order-form
    # link, interaction id). Optional for provisional + CLM-backed wins.
    won_exception_reason: str | None = Field(default=None, max_length=50)
    evidence_ref: str | None = Field(default=None, max_length=500)
    # RD §H — the FINAL amount, as stated by the human closing the deal. The
    # system no longer assumes the pursuit estimate was the outcome.
    #
    # `max_digits`/`decimal_places` MIRROR the column exactly (NUMERIC(14,2)):
    # without them a figure that Pydantic accepts fails at flush as an opaque
    # DB error, and `ge=0` refuses a negative booking here rather than letting
    # it corrupt attainment.
    #
    # `None` means "not stated" and leaves the deal alone — it is NOT a
    # request to clear a captured amount (only `revert_won` does that). A
    # client that omits the field therefore behaves exactly as before.
    won_amount: Decimal | None = Field(
        default=None, ge=0, max_digits=14, decimal_places=2
    )
    #: Omit to inherit the deal's pursuit currency, which is the common case.
    #: Stated only when the deal contracts in a different currency than it was
    #: pursued in — pairing a captured amount with the wrong currency is a
    #: silent FX error, so this is a real field and not a convenience.
    won_currency: str | None = Field(
        default=None, min_length=3, max_length=3, pattern="^[A-Za-z]{3}$"
    )

    @property
    def resolved_reasons(self) -> list[str] | None:
        """The ONE value callers should read — never `reason`/`reasons` directly.

        `reasons` wins when both are sent. `None` means "not specified" and
        leaves whatever is on the deal untouched; `[]` explicitly clears it.
        Those are different requests and the service treats them differently.
        """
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
    """Slice F — partner row returned by GET /opportunities/:id/partners."""

    id: uuid.UUID
    opportunity_id: uuid.UUID
    partner_name: str
    partner_type: PartnerType
    created_at: datetime


class OpportunityDetailsUpdate(BaseModel):
    """Slice E — partial update payload for PATCH /opportunities/{id}/details.

    Every field optional; the service applies only the keys actually
    sent. Mirrors the per-field-mutation pattern of the existing
    setters but bundles the four "core deal detail" fields the side
    panel edits inline. Empty body is a no-op (returns the opp
    unchanged).
    """

    # Renaming a deal, added 2026-10-28. Same bounds as `OpportunityCreate.name`
    # so a name that was legal to create stays legal to correct — a typo caught
    # after save had no path at all before this (rule 11: no dead ends).
    #
    # It needs no gate of its own. `update_details` already enforces
    # PIPELINE_WRITE_ROLES, then owner-or-manager+, then refuses outright once
    # the deal is closed; the rename inherits all three.
    name: str | None = Field(default=None, min_length=3, max_length=255)
    tcv_amount: Decimal | None = Field(default=None, ge=0)
    tcv_currency: str | None = Field(default=None, min_length=3, max_length=3)
    expected_close_date: date | None = None
    notes: str | None = None
    competitor_intel: str | None = None
    # Region + primary contact + service offering — editable from the
    # side-panel DETAILS section. region_id and service_offering_id are
    # NOT NULL on the model so we forbid setting them to null;
    # primary_contact_id is nullable so callers can clear it.
    region_id: uuid.UUID | None = None
    primary_contact_id: uuid.UUID | None = None
    service_offering_id: uuid.UUID | None = None
    # The customer this deal belongs to. NOT NULL on the model, so null is
    # forbidden — a deal always has an account. Correcting one filed against
    # the wrong customer had no path at all before this (2026-08-12).
    account_id: uuid.UUID | None = None
    # Capture-audit 2026-07-10: T&M/fixed-bid/managed-services is a daily
    # pipeline-mix dimension — the column existed with no edit path.
    engagement_type: EngagementType | None = None


class ProposalUrlBody(BaseModel):
    """FR-OP-05 — payload for PATCH /opportunities/{id}/proposal-url.

    Pass ``url=null`` to clear the field. Pydantic validates the URL.
    """

    url: HttpUrl | None = None


class ConvertLeadRequest(BaseModel):
    """Body for POST /leads/{id}/convert — uses OpportunityCreate minus
    fields derived from the lead (account_id, region_id, primary_contact_id).

    Slice B.1: `auto_account_name` lets the UI ask the user for a company
    name to stub-create an account inline when the lead was captured
    without one (P1-M-1 path in OpportunityService.convert_lead). Falls
    back to a clean 422 with a useful field error if neither
    `lead.account_id` nor `auto_account_name` is present.
    """

    # Bounded like OpportunityCreate.name, which this body stands in for. It
    # was unbounded, while `opportunities.name` is VARCHAR(255) and a lead
    # subject may be 500 — so a long-subject lead failed at the DB with a 500
    # instead of a field-level 422 naming the offending input.
    name: str = Field(..., min_length=3, max_length=255)
    service_offering_id: uuid.UUID
    # Additional (non-primary) offerings for a multi-service deal — informational.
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
    #: Notes to write onto the LEAD when it has none, so conversion is not
    #: blocked for a lead that arrived without context (import / webhook /
    #: email capture, where there was nobody to prompt). Ignored when the lead
    #: already has a description — conversion never overwrites what the rep
    #: wrote at capture. `convert_lead` refuses when the lead has no notes and
    #: none are supplied here.
    lead_notes: str | None = Field(default=None, max_length=4000)
