"""Account schemas. Spec: §04.2, §05.02."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field

from src.models.account import RevenueBand


# Account fundamentals (migration 0044) — the enterprise field set a real user
# expects. Grouped as a mixin so Create + Update share the exact same optional
# fields (never drift). Only `name` + `region_id` are required (on Create).
class _AccountFundamentals(BaseModel):
    domain: str | None = None
    website: str | None = Field(default=None, max_length=255)
    phone: str | None = Field(default=None, max_length=50)
    #: A country NAME or an alpha-2 code or a known alias — all three are
    #: accepted and normalised to the canonical name (0074). 100 is the
    #: column width; an unrecognised value is kept as given rather than
    #: refused, so nothing is lost over a spelling.
    country: str | None = Field(default=None, max_length=100)
    # UAT fix 2026-08-25: was a free-text `industry: str`; is now the catalog
    # FK. The response keeps the field named `industry` as the RESOLVED
    # display name (see AccountResponse below) so every existing reader
    # (grid, export, search, account detail) needs no change — only the
    # write side moves to picking an id.
    industry_type_id: uuid.UUID | None = None
    ownership: str | None = Field(default=None, max_length=30)
    # Firmographics we already store but never surfaced for capture until now.
    employee_count: int | None = Field(default=None, ge=0)
    # Bounded to the NUMERIC(18,2) column (max 16 integer digits): without this,
    # an out-of-range revenue overflowed at the DB and surfaced as an HTTP 500 on
    # Edit Account. max_digits/decimal_places make it a clean 422 instead.
    public_revenue_usd: Decimal | None = Field(
        default=None, ge=0, max_digits=18, decimal_places=2
    )
    # Typed to the enum (not a bare str) so Pydantic coerces the incoming value
    # to a RevenueBand MEMBER and rejects unknown bands with a clean 422. This
    # also guarantees the model attribute is a real enum after a write — a bare
    # string reached `_to_response`, which does `.value`, and 500'd (same class
    # of bug as the public_revenue_usd bound above).
    revenue_band: RevenueBand | None = None
    parent_account_id: uuid.UUID | None = None
    primary_contact_id: uuid.UUID | None = None
    # One mailing address (no dual billing/shipping — that's an ERP concern).
    address_street1: str | None = Field(default=None, max_length=255)
    address_street2: str | None = Field(default=None, max_length=255)
    address_city: str | None = Field(default=None, max_length=120)
    address_state: str | None = Field(default=None, max_length=120)
    address_postal_code: str | None = Field(default=None, max_length=20)
    description: str | None = Field(default=None, max_length=4000)
    # Staffing (0098): signed staffing agreement with the client. Shown and
    # written only by the Staffing screens; NULL on a Services account.
    agreement_status: Literal["none", "msa_active", "previously_pursued", "personal_connect"] | None = None
    agreement_date: date | None = None
    agreement_end_date: date | None = None


class AccountCreate(_AccountFundamentals):
    name: str = Field(..., min_length=1, max_length=255)
    #: OPTIONAL IN THE TYPE, REQUIRED OF A HUMAN — and the split is forced,
    #: not chosen. Unlike leads and contacts, whose importer calls the service
    #: with keyword arguments, an account is created by passing THIS payload,
    #: so a type that cannot express "no region" makes a blank one impossible
    #: for the importer too (0077: an imported account whose file states no
    #: territory carries none rather than the admin's).
    #:
    #: The requirement therefore lives at the human door — `create_account`
    #: refuses a missing region with a field-level message — and
    #: `tests/integration/test_account_region_optional_live.py` holds both
    #: halves: the route refuses it, the importer allows it.
    region_id: uuid.UUID | None = None


class AccountUpdate(_AccountFundamentals):
    """PATCH body — every field optional, only present fields are changed.

    Mirrors the per-field-mutation pattern used by LeadUpdate and
    OpportunityDetailsUpdate. `owner_user_id`, `account_status`,
    `is_sister_company` have their own dedicated mutation endpoints and are
    NOT settable through this generic patch.
    """
    name: str | None = Field(default=None, min_length=1, max_length=255)
    region_id: uuid.UUID | None = None


class AccountResponse(BaseModel):
    id: uuid.UUID
    name: str
    normalized_name: str
    domain: str | None
    country: str | None
    #: None for an IMPORTED account whose territory the file did not state
    #: (0077). Required on `AccountCreate` — a human creating an account picks
    #: the region. Optional HERE is the half that matters: the same relaxation
    #: on `leads.source_channel` skipped the response model and one row 500'd
    #: the entire Leads page.
    region_id: uuid.UUID | None
    # RESOLVED display name (batch-joined server-side, mirrors region_name) —
    # NOT the raw column; see _AccountFundamentals.industry_type_id above.
    industry: str | None
    industry_type_id: uuid.UUID | None = None
    account_status: str
    is_sister_company: bool
    owner_user_id: uuid.UUID | None
    # FIX-Pass2 B2 (FM-026 / FM-027): aggregations populated server-side so
    # the /accounts page stops enriching from baseDemoAccounts by name match.
    revenue_band: str | None = None
    region_name: str | None = None
    contacts_count: int = 0
    open_opportunities: int = 0
    # Closed history (2026-08-04) — "how many won/lost on this account" is a
    # first-class question; open-only aggregates hid the migrated book.
    won_opportunities: int = 0
    lost_opportunities: int = 0
    total_open_tcv: str = "0"
    last_activity_at: str | None = None
    created_at: str | None = None
    # Account fundamentals (migration 0044).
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
    # Staffing (0098).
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
