
from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, Field


class OrgCounts(BaseModel):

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
    enabled_divisions: list[str] = Field(default_factory=lambda: ["services", "staffing"])


class PlatformOrgList(BaseModel):
    items: list[PlatformOrgSummary]
    total: int
    limit: int
    offset: int


class PlatformOrgMember(BaseModel):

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

    name: str | None = Field(default=None, min_length=1, max_length=255)
    subscription_plan: str | None = None
    ai_budget_usd: float | None = Field(default=None, ge=0)
    sso_enforced: bool | None = None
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

    id: uuid.UUID
    domain: str
    is_primary: bool
    is_verified: bool
    created_at: datetime


class PlatformOrgDomainList(BaseModel):
    items: list[PlatformOrgDomain]


class PlatformOrgDomainCreate(BaseModel):

    domain: str = Field(min_length=3, max_length=255)
    is_primary: bool = False
