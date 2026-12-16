"""User directory + management + self-serve registration schemas.

``UserDirectoryItem`` (V&R Closure #2 / FR-T-03 Must) — compact response
shape for the /users directory used by Settings → Sales Pairings pickers.

``UserDetail``, ``UserCreate``, ``UserUpdate`` — admin-side user management
shapes used by the Settings → Users tab. Distinct from ``UserMe`` (auth
context) because directory/management callers don't need to authenticate-as
the listed users.

``UserRegister``, ``ForgotPasswordRequest``, ``ResetPasswordRequest`` —
self-serve auth shapes consumed by the auth router endpoints. All three
enforce the Pinacca email-domain rule.

``UserApprovalDecision`` — admin action body for approve/reject of users
in the pending approval queue.
"""

from __future__ import annotations

import re
import uuid
from datetime import date

from pydantic import BaseModel, EmailStr, Field, field_validator, model_validator

# --- Email normalisation --------------------------------------------------
#
# This used to be a DOMAIN ALLOW-LIST — `_ALLOWED_EMAIL_DOMAINS = {"pinacca.com"}`
# — refusing any address that was not Pinacca's. It had to be a constant,
# because a pydantic field validator runs before anything knows which
# organization a request concerns, so it could never have asked.
#
# That made it one of the three hard stops against a second tenant: AppsTek's
# staff could not register or sign in at all, and the error even named the
# permitted domain, which told an outsider whose product this is.
#
# Domain is now a TENANT-RESOLUTION signal rather than a gate:
# `services/tenant_resolution.py` maps a domain to its organization via
# `org_email_domains`, in the request path where the org can actually be
# determined. An unclaimed domain is refused there, with a message that reveals
# nothing (IAM-14).
#
# What remains here is normalisation and shape — the things a validator CAN
# legitimately know without context.


def _normalize_email(email: str) -> str:
    """Lower-case for canonical storage; reject anything that isn't an address.

    Deliberately NOT a domain check. Whether a domain is permitted depends on
    which organization owns it, which is not knowable at validation time.
    """
    normalized = (email or "").strip().lower()
    if "@" not in normalized:
        raise ValueError("Email must contain '@'.")
    local, _, domain = normalized.partition("@")
    if not local or not domain or "." not in domain:
        raise ValueError("Email must be a valid address.")
    return normalized


# Password rules: at least 12 chars, mix of letters, digits, and a symbol.
# Server-side enforcement only — the frontend should mirror these but never
# be the only line of defence.
_PASSWORD_MIN_LEN = 12
# Regex (kept as a raw triple-quoted f-string so the literal symbol class
# `!@#$%^&*…` is not interpreted as a printf format spec).
_PASSWORD_RULE = re.compile(
    rf"""^(?=.*[A-Za-z])(?=.*\d)(?=.*[!@#$%^&*()_+\-=\[\]{{}};:'\",.<>/?\\|`~]).{{{_PASSWORD_MIN_LEN},}}$"""
)


def _validate_password_strength(pw: str) -> str:
    if not _PASSWORD_RULE.match(pw):
        raise ValueError(
            f"Password must be at least {_PASSWORD_MIN_LEN} characters and include "
            "at least one letter, one digit, and one special character."
        )
    return pw


# ============================================================================
# Directory + management (existing)
# ============================================================================

class UserDirectoryItem(BaseModel):
    id: uuid.UUID
    email: EmailStr
    first_name: str
    last_name: str
    full_name: str
    role: str
    region_id: uuid.UUID
    is_active: bool
    # Surfaced so the Users tab can group pending registrations into a
    # separate sub-tab without an extra round-trip.
    approval_status: str = "approved"
    #: PER-USER DATA ACCESS, enough to render the roster chip without a second
    #: request. `access_region_count` 0 means EVERY region — the roster must say
    #: so in words rather than printing "0 regions", which reads as a lockout.
    #:
    #: Both carry the unrestricted default, which makes them the same trap as
    #: `approval_status` directly above: omit them at the call site and the
    #: roster does not go blank, it confidently reports everybody as
    #: organisation-wide. Pass them explicitly.
    data_scope: str = "organization"
    access_region_count: int = 0
    #: Business division — `services` | `staffing` (core/division.py).
    division: str = "services"
    #: AE ramp (0113): tenure/cohort come from the hire date; reports-to is
    #: the scorecard's "My team".
    hire_date: date | None = None
    reports_to_user_id: uuid.UUID | None = None


class UserDetail(BaseModel):
    """Fuller representation returned by management endpoints."""

    id: uuid.UUID
    email: EmailStr
    first_name: str
    last_name: str
    full_name: str
    role: str
    region_id: uuid.UUID
    is_active: bool
    is_locked: bool
    is_restricted_partner: bool
    # Self-serve fields (all optional — old rows return None).
    username: str | None = None
    mobile_number: str | None = None
    department: str | None = None
    job_title: str | None = None
    work_location: str | None = None
    approval_status: str = "approved"
    approval_notes: str | None = None
    #: What this person ASKED to be, and why — NOT what they may do.
    #: None means they never asked, which the queue must render honestly
    #: ("Not specified") rather than falling back to `role`, which for a
    #: directory sign-in is a placeholder the application chose.
    requested_role: str | None = None
    requested_role_note: str | None = None
    #: PER-USER DATA ACCESS. `data_scope` is "organization" or "own";
    #: `access_region_ids` EMPTY means every region, not none — see
    #: `core/access_policy.py`. Both default to the unrestricted answer, which
    #: is what every user held before this feature existed.
    data_scope: str = "organization"
    access_region_ids: list[uuid.UUID] = Field(default_factory=list)
    division: str = "services"
    hire_date: date | None = None
    reports_to_user_id: uuid.UUID | None = None


class UserCreate(BaseModel):
    """Admin-driven user creation.

    Aligned with the public registration form (Login → Register view) so
    admins capture the same profile shape: full name + email + username +
    contact + role + location. All profile fields beyond the original
    first/last/email/role/region are optional — old admin callers that
    don't send them still work.

    Admin-created users are auto-approved on insert (no pending state).
    They will need to set a password via Forgot-Password OR sign in via SSO.
    """
    email: EmailStr
    first_name: str = Field(min_length=1, max_length=100)
    last_name: str = Field(min_length=1, max_length=100)
    role: str = Field(
        description=(
            "One of the UserRole enum values: sales_rep, pre_sales, "
            "marketing_lead, sales_ops, sales_manager, exec, "
            "restricted_partner, org_admin, super_admin, "
            "delivery_pmo_user, delivery_pmo_system."
        ),
    )
    region_id: uuid.UUID
    is_restricted_partner: bool = False
    #: PER-USER DATA ACCESS at create time. The defaults are the unrestricted
    #: answer, so an administrator who does not touch these controls creates the
    #: same user they always did.
    data_scope: str = "organization"
    access_region_ids: list[uuid.UUID] = Field(default_factory=list)
    #: Business division (2026-11-25). Services unless the administrator picks
    #: Staffing — so a caller that does not send it creates the same user as
    #: before. Validated against the role in UserManagementService.
    division: str = "services"
    #: AE ramp (0113). Optional; set for Talent Solutions Account Executives.
    hire_date: date | None = None
    reports_to_user_id: uuid.UUID | None = None
    # Profile fields — mirror UserRegister so the admin form can collect
    # the same shape as self-serve registration.
    username: str | None = Field(
        default=None, min_length=3, max_length=64, pattern=r"^[a-zA-Z0-9._\-]+$",
    )
    mobile_number: str | None = Field(default=None, max_length=32)
    department: str | None = Field(default=None, max_length=100)
    job_title: str | None = Field(default=None, max_length=100)
    work_location: str | None = Field(default=None, max_length=100)
    # Optional initial password set by the admin at creation time. If left
    # blank the user has no password_hash and must use Forgot-Password (or
    # SSO) to set one before they can sign in. Same strength rule as
    # UserRegister so the two paths feel identical to the user.
    password: str | None = Field(default=None)
    confirm_password: str | None = Field(default=None)

    @field_validator("password")
    @classmethod
    def _password_strong(cls, v: str | None) -> str | None:
        # Only run the strength rule when the admin actually typed a password.
        # None / empty string both mean "skip — user will reset later".
        return _validate_password_strength(v) if v else v

    @model_validator(mode="after")
    def _confirm_matches(self) -> UserCreate:
        # If the admin filled either field, both must match. If both are
        # empty/None we treat it as "no password provided" — that's valid.
        if (self.password or self.confirm_password) and self.password != self.confirm_password:
            raise ValueError("Passwords do not match.")
        return self


class UserUpdate(BaseModel):
    """All fields optional — only the fields you send are changed."""

    first_name: str | None = Field(default=None, min_length=1, max_length=100)
    last_name: str | None = Field(default=None, min_length=1, max_length=100)
    # The SIGN-IN address. Editable by admins from 2026-08-17: it was previously
    # immutable through this endpoint, which left no in-app way to correct a
    # typo'd or outdated address — the only recourse was a direct database
    # UPDATE. EmailStr matches UserCreate so create and edit validate alike.
    email: EmailStr | None = None
    role: str | None = None
    region_id: uuid.UUID | None = None
    is_active: bool | None = None
    is_locked: bool | None = None
    is_restricted_partner: bool | None = None
    #: PER-USER DATA ACCESS. `None` means "leave alone", as everywhere else on
    #: this model. An EMPTY LIST is not the same thing — it is the instruction
    #: "remove every region restriction", which is how an administrator undoes
    #: one. Collapsing the two would make the restriction unremovable.
    data_scope: str | None = None
    access_region_ids: list[uuid.UUID] | None = None
    division: str | None = None
    #: AE ramp (0113). Unlike the fields above, an explicit null CLEARS these
    #: (the router reads which fields were sent), so a hire date entered by
    #: mistake or a manager who left can be removed.
    hire_date: date | None = None
    reports_to_user_id: uuid.UUID | None = None
    # Profile fields editable by admins after registration.
    mobile_number: str | None = None
    department: str | None = None
    job_title: str | None = None
    work_location: str | None = None
    # Admin-initiated password reset. Both fields empty/None → password
    # left unchanged. Both fields supplied + matching + strong → bcrypt
    # hash is written into password_hash, effectively resetting the
    # user's password. Same rules as UserCreate.
    password: str | None = Field(default=None)
    confirm_password: str | None = Field(default=None)

    @field_validator("password")
    @classmethod
    def _password_strong(cls, v: str | None) -> str | None:
        return _validate_password_strength(v) if v else v

    @model_validator(mode="after")
    def _confirm_matches(self) -> UserUpdate:
        if (self.password or self.confirm_password) and self.password != self.confirm_password:
            raise ValueError("Passwords do not match.")
        return self


# ============================================================================
# Self-serve auth (new)
# ============================================================================

class UserRegister(BaseModel):
    """POST /api/v1/auth/register body.

    Lands the user in `approval_status='pending'` and `is_active=False`. An
    org_admin / super_admin then approves via /users/{id}/approve.

    Role is REQUESTED by the registrant but NOT honoured automatically —
    super_admin / delivery_pmo_system are silently downgraded to sales_rep
    on the server, regardless of what was submitted, to prevent privilege
    escalation by self-registration.
    """
    full_name: str = Field(min_length=1, max_length=200)
    email: EmailStr
    username: str = Field(min_length=3, max_length=64, pattern=r"^[a-zA-Z0-9._\-]+$")
    password: str
    confirm_password: str
    mobile_number: str | None = Field(default=None, max_length=32)
    department: str | None = Field(default=None, max_length=100)
    job_title: str | None = Field(default=None, max_length=100)
    requested_role: str = Field(
        default="sales_rep",
        description="Role the user is requesting. Server downgrades super_admin / delivery_pmo_system to sales_rep.",
    )
    work_location: str | None = Field(default=None, max_length=100)

    @field_validator("email")
    @classmethod
    def _email_domain(cls, v: str) -> str:
        return _normalize_email(v)

    @field_validator("password")
    @classmethod
    def _password_strong(cls, v: str) -> str:
        return _validate_password_strength(v)

    def confirm_matches(self) -> bool:
        return self.password == self.confirm_password


class ForgotPasswordRequest(BaseModel):
    """POST /api/v1/auth/forgot-password body.

    Always returns 202 to the caller (never reveal whether the email exists)
    — server side may or may not actually send a token.
    """
    email: EmailStr

    @field_validator("email")
    @classmethod
    def _email_domain(cls, v: str) -> str:
        return _normalize_email(v)


class ResetPasswordRequest(BaseModel):
    """POST /api/v1/auth/reset-password body."""
    token: str = Field(min_length=20, max_length=128)
    new_password: str
    confirm_password: str

    @field_validator("new_password")
    @classmethod
    def _password_strong(cls, v: str) -> str:
        return _validate_password_strength(v)

    def confirm_matches(self) -> bool:
        return self.new_password == self.confirm_password


class UserApprovalDecision(BaseModel):
    """POST /api/v1/users/{id}/approve | /reject body.

    Admin captures an optional note (especially useful on rejection so the
    user knows why). On approve, the admin may also assign role + region in
    one step instead of editing afterward.
    """
    notes: str | None = Field(default=None, max_length=2000)
    # Only honoured on approve; ignored on reject.
    role: str | None = Field(
        default=None,
        description="Override the registrant's requested_role. Optional.",
    )
    region_id: uuid.UUID | None = Field(
        default=None,
        description="Assign or override region. Optional.",
    )


class RegistrationResponse(BaseModel):
    """Response from POST /auth/register — no token issued.

    User is parked in `pending` and cannot log in until an admin approves.
    Frontend shows a "Thanks — you'll be notified when your account is
    approved" screen.
    """
    id: uuid.UUID
    email: EmailStr
    approval_status: str
    message: str
