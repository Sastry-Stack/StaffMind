"""Lead schemas. Spec: §04.4."""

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
    # Rep's early estimate of the deal size. Carries through to
    # opportunity.tcv_amount when the lead is converted.
    estimated_value: Decimal | None = Field(default=None, ge=0)
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    # Inline capture (0043): the person + company as typed, before any
    # Contact/Account exists. On convert they seed the Contact + find-or-create
    # the Account. All optional — an existing-contact lead leaves them blank.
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
    #: ISO 3166-1 alpha-2.
    company_country: str | None = Field(default=None, min_length=2, max_length=2)
    description: str | None = Field(default=None, max_length=4000)
    # ── Qualification captured on the CREATE form (2026-08-13 spec) ─────────
    # Role decides which of these the screen offers; the SERVICE enforces it and
    # REFUSES a role that asks for a gate it cannot decide, rather than dropping
    # the flag silently. Ticking either one does NOT move the lead's stage —
    # qualification and lifecycle are independent dimensions (spec §5).
    mql_approved: bool = False
    #: Advisory on its own: a score with `mql_approved=False` is recorded via
    #: `set_mql_score` and approves nothing.
    mql_score: Decimal | None = Field(default=None, ge=0, le=100)
    #: No SQL score exists by design — the spec is explicit that SQL is a
    #: yes/no decision, not a number.
    sql_approved: bool = False


class LeadUpdate(BaseModel):
    """PATCH body — every field optional, only present fields are changed.

    Slice B of the Sales redesign — gives admins/owners a way to fix
    wrong source taxonomy, attach an account that was missed at capture
    time, or rewrite the subject after the first qualifying conversation.

    Owner reassignment lives on its own endpoint (POST /reassign) so it
    can carry its own role gate; this PATCH cannot change the owner.
    """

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
    #: ISO 3166-1 alpha-2.
    company_country: str | None = Field(default=None, min_length=2, max_length=2)
    description: str | None = Field(default=None, max_length=4000)


class LeadBantUpdate(BaseModel):
    """PATCH /leads/{id}/bant — partial update of the advisory BANT checklist.

    Each criterion is optional; only present keys are changed. Unknown keys
    are accepted (the criteria set is intentionally flexible) but the UI
    currently exposes: budget, authority, need, timeline, competitive.
    """

    budget: bool | None = None
    authority: bool | None = None
    need: bool | None = None
    timeline: bool | None = None
    competitive: bool | None = None


class LeadResponse(BaseModel):
    id: uuid.UUID
    subject: str
    # NULLABLE since 0073, and the read path has to say so or one source-less
    # lead 500s the whole Leads page — which is exactly what happened on
    # 2026-09-09, the first time an import created one. A migrated lead may
    # carry no channel (Dynamics mostly left the column empty, and inventing
    # one would forge an attribution); `LeadCreate` still REQUIRES one, so a
    # human creating a lead in the app cannot leave it blank.
    source_channel: str | None
    source_sub_channel: str | None
    status: LeadStatus
    mql_status: MqlStatus
    sql_status: SqlStatus
    # The MQL confidence score (FR-Q-02). NULL until an agent or human
    # scores the lead — the frontend uses null vs. number to distinguish
    # "not scored yet" from "scored 0".
    mql_score: float | None = None
    # When the score was last set (agent or human) — lets the UI show
    # "scored {date}" instead of a frozen, context-free number.
    mql_scored_at: datetime | None = None
    # Who decided each gate, and when (0059). Distinct from mql_scored_at: a
    # score can exist with no approval behind it. NULL for leads approved before
    # the columns existed — the UI renders "—" rather than inventing a name.
    mql_approved_at: datetime | None = None
    mql_approved_by: uuid.UUID | None = None
    mql_approved_by_name: str | None = None
    sql_approved_at: datetime | None = None
    sql_approved_by: uuid.UUID | None = None
    sql_approved_by_name: str | None = None
    has_promise: bool
    account_id: uuid.UUID | None
    primary_contact_id: uuid.UUID | None
    #: None for an UNASSIGNED Staffing lead (0099) — nobody has taken it yet
    #: and it is the team's to claim. The Services create path always sets an
    #: owner, so this is absent only on rows Staffing wrote. See the note on
    #: `region_id` below: it is the same lesson, and this field is why it had
    #: to be learned twice. Tombstone: `tests/test_lead_owner_asymmetry.py`.
    owner_user_id: uuid.UUID | None
    #: None for an IMPORTED lead with no account to inherit a region from
    #: (0076). Required on `LeadCreate`: a human creating a lead picks the
    #: territory. Optional HERE is the half that matters — the same
    #: relaxation on `source_channel` skipped the response model and one
    #: row 500'd the whole Leads page.
    region_id: uuid.UUID | None
    first_contact_at: datetime | None
    created_at: datetime
    #: Already soft-deleted. Terminal status and removal are DIFFERENT
    #: things: convert_lead and close_without_conversion set this, but a
    #: lead can also be disqualified while still live. The grid needs the
    #: distinction to know whether Delete would do anything (deleting an
    #: already-removed lead 404s with 'Lead not found').
    is_deleted: bool = False
    # Estimated value + currency captured at lead creation (FR-OQ companion).
    # Both nullable — pre-existing leads were created before these columns
    # were added, and new leads can skip the estimate if the rep doesn't have
    # a number yet.
    estimated_value: Decimal | None = None
    currency: str | None = None
    # Inline capture (0043) — the person + company as captured on the lead.
    contact_first_name: str | None = None
    contact_last_name: str | None = None
    # Plain str, NOT EmailStr: this is a READ model — it must render what is
    # stored. Validation belongs at the write door (Create/Update keep
    # EmailStr); a legacy/imported oddity in one row must not 500 the whole
    # list (2026-08-04: a D365 lead carried "a@x.com, b@x.com").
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
    # Slice B.1 — denormalized display names so the UI doesn't have to
    # round-trip to /accounts /contacts /users /regions per row. Resolved
    # by `_resolve_display_fields` in the router (mirrors the same pattern
    # used by /api/v1/opportunities).
    account_name: str | None = None
    primary_contact_name: str | None = None
    owner_name: str | None = None
    region_name: str | None = None
    # Import provenance (0055) — read-only. Lets reconciliation match a
    # migrated lead back to its source-system record.
    source_system: str | None = None
    source_record_id: str | None = None
    # Advisory BANT checklist — coverage signal, not a formal gate.
    # NULL means no criteria have been ticked yet.
    bant_state: dict | None = None
    # The opportunity created when this lead was promoted. NULL for leads
    # that haven't been converted (or pre-conversion leads from before the
    # column was added). Surfaced so the Leads UI can deep-link a converted
    # lead's side panel to the resulting deal.
    converted_opportunity_id: uuid.UUID | None = None


class MqlApproveRequest(BaseModel):
    score: float | None = Field(default=None, ge=0, le=100)
    # Slice B.2 — optional rationale, captured into the audit log
    # alongside the score. Parity with SqlActionRequest.reason.
    rationale: str | None = Field(default=None, max_length=2000)


class LeadReopenRequest(BaseModel):
    """Re-open a disqualified lead (RD `disqualified -> re-opened`).

    `reason` is REQUIRED, unlike the reject requests where it is optional. The
    asymmetry is deliberate: rejecting records a judgement the rejector is making
    in the moment, while re-opening overturns somebody else's recorded decision,
    and that needs a stated basis. min_length=1 rather than a bare `str` so an
    empty body is refused by the schema instead of reaching the service.
    """

    reason: str = Field(min_length=1, max_length=2000)


class MqlRejectRequest(BaseModel):
    reason: str | None = None


class LeadScoreRequest(BaseModel):
    """Set/update the MQL score outside the approve moment (advisory)."""

    mql_score: float = Field(ge=0, le=100)
    # True when a human accepts the AGT-03 suggestion → advances a still-pending
    # gate to AGENT_RECOMMENDED (never APPROVED). Default = a plain manual score.
    agent_recommended: bool = False


class SqlActionRequest(BaseModel):
    reason: str | None = None
    # When the 3 required BANT items aren't confirmed, SQL-approval is a
    # governed override: the caller must set this AND provide `reason` (the
    # justification). Absent it, the service refuses with a 409 listing the
    # missing items. Qualified leads (required BANT met) ignore this.
    bant_override: bool = False


class PromiseRequest(BaseModel):
    has_promise: bool


class CloseLeadRequest(BaseModel):
    reason: str = Field(..., min_length=2)


class ReassignRequest(BaseModel):
    new_owner_user_id: uuid.UUID


class ChangeStatusRequest(BaseModel):
    """Manual lead-status change (V&R Option C).

    Only in-flight statuses are settable here — `new`, `attempting_contact`,
    `engaged`. Terminal states (qualified / converted / disqualified) must
    flow through their dedicated endpoints which carry side effects.
    """

    new_status: LeadStatus
    reason: str | None = Field(default=None, max_length=500)


class LeadFromEmailRequest(BaseModel):
    """H-2 closure. Spec: FR-L-03 email-inbound lead capture.

    The SMTP gateway / webhook forwarder POSTs this body. The endpoint is
    protected by a shared-secret header (`X-Email-Inbound-Token`) plus
    server-side org resolution (the org is identified by the recipient
    address — `leads+{org_slug}@pinacca.com`).
    """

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
    """V&R §3.2 SC #3 — Teams-bot lead capture.

    The Teams bot POSTs this body after the user confirms the adaptive
    card produced by AGT-02. The endpoint stamps the lead's
    `capture_duration_ms` from request-start to row-persist; the SLA
    target is <30s, surfaced on the sales-leader dashboard.

    Enrichment (account match, MQL score) runs asynchronously after the
    row commits — the synchronous critical path persists only the
    minimal fields below.
    """

    subject: str = Field(..., min_length=1, max_length=500)
    teams_user_id: str = Field(..., max_length=200)
    teams_channel_id: str | None = Field(default=None, max_length=200)
    notes: str | None = Field(default=None, max_length=5000)
    account_id: uuid.UUID | None = None
