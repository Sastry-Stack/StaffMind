"""Auth-related Pydantic schemas. Spec: §04.1."""

from __future__ import annotations

import uuid

from pydantic import BaseModel, EmailStr, Field


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in_seconds: int


class SsoStartRequest(BaseModel):
    """The email whose DOMAIN selects the organization to sign in against.

    Required since per-org Entra app registrations (Phase 8): the authority
    and client id differ per organization, so we cannot build a redirect
    until we know which one. It is a routing hint, not a credential — nothing
    is trusted about the address beyond its domain, and the directory still
    decides who the person is.
    """

    email: EmailStr = Field(..., max_length=255)


class SsoStartResponse(BaseModel):
    authorize_url: str
    state: str


class RefreshRequest(BaseModel):
    refresh_token: str = Field(..., min_length=20)


class UserMe(BaseModel):
    id: uuid.UUID
    email: EmailStr
    first_name: str
    last_name: str
    role: str
    org_id: uuid.UUID
    region_id: uuid.UUID
    is_restricted_partner: bool
    is_active: bool
    # IANA timezone preference (NULL = not set → client auto-detects the device
    # zone, server falls back to UTC). Display/input preference only.
    timezone: str | None = None
    #: Whether this principal may reach the platform control plane. Computed
    #: server-side from role AND the org's `is_platform` flag — never inferred
    #: client-side from the role alone, which would let a customer's own
    #: super_admin render a Platform section they cannot use (SEC-15: the UI
    #: mirrors authorization; the server enforces it).
    is_platform_admin: bool = False
    #: `approved` / `pending` / `rejected`. The frontend renders the
    #: "ask your administrator for a role" wall on anything but `approved`,
    #: and this endpoint is one of only two that answer an unapproved caller
    #: at all — without it the app could not tell an unapproved session apart
    #: from a broken one.
    approval_status: str = "approved"
    #: What this person ASKED to be, or None if they never did. Never an
    #: authority — `role` above is that. The wall shows it back so somebody
    #: can see (and change) what they already requested.
    requested_role: str | None = None
    #: The person's HOME division — `services` | `staffing`. The app renders
    #: the Staffing StaffMind for `staffing`. An administrator may VIEW the other
    #: division (X-StaffMind-Division); this field is still their home one.
    division: str = "services"
    #: The divisions the person's ORGANISATION has (migration 0112): "services",
    #: "staffing", or both. The app offers the division switcher, and the
    #: Users screen offers a division, only among these.
    enabled_divisions: list[str] = ["services", "staffing"]


class RoleRequestBody(BaseModel):
    """What a person waiting for access says they need.

    BOTH FIELDS OPTIONAL, deliberately. The picker on the wall is optional
    because a guess made to get past a required form is worse than a blank:
    it reaches the administrator looking like information. Sending neither
    clears any previous request.
    """

    requested_role: str | None = None
    note: str | None = None


class UpdateMeRequest(BaseModel):
    """Self-service preference update for the logged-in user. Timezone only for
    now (the Core Timezone Capability). `timezone=None` CLEARS the preference
    (revert to device auto-detect); a value is validated as an IANA zone."""

    timezone: str | None = None
