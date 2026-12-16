"""Contact schemas. Spec: §04.3."""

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
    # Optional contact properties added in migration 0026. If omitted at
    # create time the columns stay NULL.
    owner_user_id: uuid.UUID | None = None
    lifecycle_stage: str | None = Field(default=None, max_length=40)
    lead_status: str | None = Field(default=None, max_length=40)
    preferred_channel: str | None = Field(default=None, max_length=40)
    last_interaction_at: datetime | None = None
    notes: str | None = None
    # Staffing (0098) — a hiring manager owns open roles at the client.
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
    """PATCH /contacts/{id} body. Every field optional; missing fields are
    untouched. `owner_user_id` may be passed as `null` to unassign the
    contact (distinct from omitting the key, which leaves it unchanged) —
    routers must use `model_dump(exclude_unset=True)` to honor this."""
    #: Re-parent the contact to a different account (manager+). Present-only
    #: semantics: omit to leave untouched. Never null — a contact with no
    #: company is a state the D365 import can produce, not one a user picks.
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
    """One element in BulkAssignOwnerRequest.assignments — the per-contact
    pair (id, new_owner_user_id). owner_user_id may be null to unassign."""
    contact_id: uuid.UUID
    owner_user_id: uuid.UUID | None = None


class BulkAssignOwnerRequest(BaseModel):
    assignments: list[BulkOwnerAssignment] = Field(..., min_length=1, max_length=200)


class BulkAssignOwnerResponse(BaseModel):
    """Returns the previous owner per contact so the frontend can build a
    one-click Undo by re-POSTing the prior assignments."""
    previous_assignments: list[BulkOwnerAssignment]
    updated: int


class BulkContactIdsRequest(BaseModel):
    contact_ids: list[uuid.UUID] = Field(..., min_length=1, max_length=200)


class BulkOperationResponse(BaseModel):
    affected: int


class ContactResponse(BaseModel):
    id: uuid.UUID
    # Staffing (0098).
    is_hiring_manager: bool = False
    contact_department: str | None = None
    reports_to: str | None = None
    team_size: str | None = None
    hires_for: str | None = None
    contact_source: str | None = None
    location: str | None = None
    next_follow_up_on: date | None = None
    next_follow_up_note: str | None = None
    #: None for an unparented contact (0065). NOT optional on ContactCreate —
    #: a human filling the form knows the company.
    account_id: uuid.UUID | None
    #: None for a migrated contact whose export left the name blank (0075).
    #: NOT optional on ContactCreate — a human filling the form knows who they
    #: are typing in. Marking it optional HERE is the half that matters: the
    #: same relaxation on `leads.source_channel` in 0073 skipped the response
    #: model and one source-less row 500'd the entire Leads page.
    first_name: str | None
    last_name: str | None
    #: None for a migrated contact with no address (0066). ContactCreate still
    #: requires a valid EmailStr — a human filling the form has the address.
    email: str | None
    phone: str | None
    title: str | None
    linkedin_url: str | None
    is_primary: bool
    is_decision_maker: bool
    is_influencer: bool

    # Enriched fields for the redesigned Contacts list (Phase 1b).
    # All optional with None defaults so /contacts/{id} and POST /contacts —
    # which still use `from_attributes=True` against the raw Contact model —
    # validate without supplying them.
    created_at: datetime | None = None
    owner_user_id: uuid.UUID | None = None
    owner_name: str | None = None
    account_name: str | None = None
    # The linked account's deal tallies (2026-08-04) — lets the contacts
    # grid answer "what business sits behind this person" without a
    # round-trip per row. Defaults keep from_attributes callers valid.
    account_open_opps: int = 0
    account_won_opps: int = 0
    account_lost_opps: int = 0
    last_activity_at: datetime | None = None
    latest_lead_status: str | None = None
    latest_lead_status_label: str | None = None
    # Count of OPEN opportunities where this contact is the primary. Only the
    # enriched detail read (get_detail) supplies it; other paths leave it None.
    opportunities_count: int | None = None
    # New direct contact properties (migration 0026). `lead_status` here is
    # the user-set value on the contact, distinct from the derived
    # `latest_lead_status` above (which comes from related leads).
    lifecycle_stage: str | None = None
    lead_status: str | None = None
    preferred_channel: str | None = None
    last_interaction_at: datetime | None = None
    notes: str | None = None
    #: The region this contact sits in, resolved through its ACCOUNT — the
    #: contacts table has no region column of its own (see ContactService).
    #: Added 2026-11-23: the API returned no region at all, so the frontend
    #: fell back to a hardcoded "Global" and every contact in the product
    #: claimed to be global. None for an unparented contact, which genuinely
    #: has no region — that is why the UI must not substitute a word for it.
    #:
    #: Declared HERE and not only in the service dict because both the list
    #: and the detail route carry `response_model=ContactResponse`, and an
    #: undeclared key is dropped on the way out rather than reaching anyone.
    region_name: str | None = None
