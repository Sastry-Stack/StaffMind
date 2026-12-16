"""Wire shapes for the platform control plane.

The important design decision here is what these shapes DO NOT carry.

ADM-02: platform administrators see aggregates and metadata by default, never
tenant content. "Content" means records, documents, messages, titles, file
contents and model inputs or outputs — so an org summary may say *how many*
accounts a tenant has and may not say what any of them is called. Reaching
actual content is break-glass, which is a separate, audited, time-boxed
mechanism and not something an ordinary list endpoint backs into by returning
"just the top five account names for context".

The user listing is the same rule applied to people: who is enrolled, in what
role, active or not. Not their pipeline, not their deals, not their activity.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, Field


class OrgCounts(BaseModel):
    """Per-tenant volumes. Numbers only — this is the ADM-02 line.

    Deliberately not extended with "most recent account" or "largest deal":
    each of those is content, and each would be an easy, reasonable-sounding
    request that quietly turns an aggregate view into a content view.
    """

    users: int
    accounts: int
    contacts: int
    leads: int
    opportunities: int


class PlatformOrgSummary(BaseModel):
    id: uuid.UUID
    name: str
    slug: str
    domain: str | None = None
    status: str
    status_reason: str | None = None
    status_changed_at: datetime | None = None
    is_platform: bool
    sso_enforced: bool
    subscription_plan: str
    ai_budget_usd: float
    ai_spent_usd: float
    created_at: datetime
    counts: OrgCounts
    #: Which divisions this org has: "services", "staffing", or both (0112).
    enabled_divisions: list[str] = Field(default_factory=lambda: ["services", "staffing"])


class PlatformOrgList(BaseModel):
    items: list[PlatformOrgSummary]
    total: int
    limit: int
    offset: int


class PlatformOrgMember(BaseModel):
    """Membership metadata. Answers "who is enrolled, and as what"."""

    id: uuid.UUID
    email: str
    first_name: str
    last_name: str
    role: str
    is_active: bool
    is_locked: bool
    approval_status: str
    last_login_at: datetime | None = None
    created_at: datetime


class PlatformOrgMemberList(BaseModel):
    items: list[PlatformOrgMember]
    total: int
    limit: int
    offset: int


class PlatformOrgCreate(BaseModel):
    """Everything needed to stand a tenant up, and nothing that can be changed
    later by other means."""

    slug: str = Field(
        ...,
        description=(
            "The tenant's immutable alias. Lowercase letters, digits and single "
            "hyphens. Reserved names are refused."
        ),
    )
    name: str = Field(..., min_length=1, max_length=255)
    domain: str = ""
    admin_email: str = Field(
        ...,
        description=(
            "The first administrator. Created WITHOUT a password — they are "
            "linked to their identity provider on first sign-in, so no local "
            "credential exists to leak or to forget to remove."
        ),
    )
    admin_first_name: str = ""
    admin_last_name: str = ""
    admin_region_code: str = "US"


class PlatformOrgUpdate(BaseModel):
    """What a platform admin may change after creation.

    Conspicuously absent: `slug`, `id` and `status`. The id is immutable
    (TEN-01) and the alias is treated the same way, because both are quoted in
    webhook payloads, support tickets and the customer's own integrations —
    changing one silently breaks things nobody is watching. Status moves only
    through the lifecycle routes, which demand a reason and write an audit row.

    `domain` was REMOVED 2026-11-17. It wrote `Organization.domain`, a column
    no sign-in path has read since Phase 6 — a login's tenant is resolved from
    `org_email_domains`, and nothing else. So the field saved, echoed back in
    the summary, and changed nothing about who could sign in; it also wrote no
    audit row. It is replaced by the `/domains` routes below, which claim
    against the table login actually reads. Removing it rather than leaving it
    is deliberate: two ways to "set the domain" where one is a decoy is how an
    operator spends an afternoon proving the product is broken.
    """

    name: str | None = Field(default=None, min_length=1, max_length=255)
    subscription_plan: str | None = None
    ai_budget_usd: float | None = Field(default=None, ge=0)
    sso_enforced: bool | None = None
    #: The divisions the org has (0112) — the WHOLE set, never a delta: ["services"],
    #: ["staffing"] or both. At least one. Turning one off is refused while
    #: people still work in it, so nobody is locked out by a checkbox.
    enabled_divisions: list[str] | None = Field(default=None, min_length=1, max_length=2)


class PlatformOrgStatusChange(BaseModel):
    reason: str = Field(
        ...,
        min_length=1,
        description=(
            "Required. A tenant locked out with no recorded reason cannot be "
            "explained to the customer six months later (ADM-07)."
        ),
    )


class PlatformOrgDomain(BaseModel):
    """One email domain an organization owns.

    `is_primary` is the domain shown to a user as "your organization's"; it is
    presentation only. `is_verified` is reserved for the federation work and is
    carried here rather than hidden, so an operator can see that nothing has
    been proven yet — the model's own docstring is explicit that a claimed
    domain is a routing hint and a verified one is a claim, and that nothing
    reads the flag yet.
    """

    id: uuid.UUID
    domain: str
    is_primary: bool
    is_verified: bool
    created_at: datetime


class PlatformOrgDomainList(BaseModel):
    items: list[PlatformOrgDomain]


class PlatformOrgDomainCreate(BaseModel):
    """A domain to claim for this organization.

    Normalisation happens in the route rather than here, because a validator
    cannot tell the operator WHAT it changed — and "I typed `@Pinacca.in` and
    it saved something else" is worth one clear message rather than a silent
    rewrite.
    """

    domain: str = Field(min_length=3, max_length=255)
    is_primary: bool = False
