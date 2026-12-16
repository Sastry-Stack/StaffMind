"""User — represents a person with role + region + optional restricted-partner scope.

Spec: docs/03-data-model.md §3.1 users, docs/08-personas-rbac-raci.md.
"""

from __future__ import annotations

import datetime as _dt
import enum
import uuid

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import ENUM, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from src.db.base import Base, IdMixin, SoftDeleteMixin, TenantMixin, TimestampMixin


class ApprovalStatus(str, enum.Enum):
    """Workflow state for self-registered users.

    SSO + seeded users land at APPROVED automatically (server_default).
    Users created via POST /auth/register land at PENDING until an
    org_admin / super_admin approves them.
    """
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


class UserRole(str, enum.Enum):
    SALES_REP = "sales_rep"
    PRE_SALES = "pre_sales"
    MARKETING_LEAD = "marketing_lead"
    SALES_OPS = "sales_ops"
    SALES_MANAGER = "sales_manager"
    EXEC = "exec"
    RESTRICTED_PARTNER = "restricted_partner"
    ORG_ADMIN = "org_admin"
    SUPER_ADMIN = "super_admin"
    # Human Delivery PMO operator — owns the BoB upload + delivery hand-off
    # surfaces in the UI. Distinct from DELIVERY_PMO_SYSTEM (machine actor).
    DELIVERY_PMO_USER = "delivery_pmo_user"
    # Reserved system actor for the Delivery PMO BoB feed integration (FR-T-04)
    DELIVERY_PMO_SYSTEM = "delivery_pmo_system"
    # The VENDOR's operator. Belongs to the platform organization, which holds
    # no business data, and administers TENANTS rather than records: create an
    # org, suspend one, see who is enrolled where.
    #
    # Deliberately a NEW role rather than a repurposed `super_admin`. That one
    # appears ~196 times in the backend and ~111 in the frontend meaning
    # "org_admin or above, INSIDE a tenant"; changing what it means would have
    # required getting every one of those right, and a miss in either direction
    # is silent — a customer's admin gaining reach, or one of ours losing it.
    # A new role is additive, so nothing that works today stops working, and it
    # can be made ungrantable-from-a-tenant by construction (IAM-04).
    PLATFORM_ADMIN = "platform_admin"
    # Staffing division (0098). Staffing-only roles: each is in NO Services
    # permission set, so none can inherit a Services power by accident. See
    # src/core/division.py.
    STAFFING_HEAD = "staffing_head"
    ACCOUNT_MANAGER = "account_manager"
    RECRUITER = "recruiter"


class User(Base, IdMixin, TenantMixin, TimestampMixin, SoftDeleteMixin):
    __tablename__ = "users"

    email: Mapped[str] = mapped_column(String(255), nullable=False)
    entra_object_id: Mapped[str | None] = mapped_column(String(64), nullable=True, unique=True)

    first_name: Mapped[str] = mapped_column(String(100), nullable=False)
    last_name: Mapped[str] = mapped_column(String(100), nullable=False)

    role: Mapped[UserRole] = mapped_column(
        ENUM(UserRole, values_callable=lambda x: [e.value for e in x], name="role_enum", create_type=True),
        nullable=False,
    )

    avatar_url: Mapped[str | None] = mapped_column(String(2048), nullable=True)

    region_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("regions.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )

    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true", default=True)
    is_locked: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false", default=False)
    failed_login_attempts: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default="0",
        default=0,
    )

    # AUTH-03 — MFA enforcement. Required for org_admin / super_admin /
    # sales_manager / exec roles. `mfa_secret_encrypted` is the TOTP secret
    # wrapped with the app's data-key (never stored plaintext).
    mfa_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false", default=False,
    )
    mfa_secret_encrypted: Mapped[str | None] = mapped_column(String(255), nullable=True)
    mfa_enrolled_at: Mapped[_dt.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True,
    )

    # Restricted-partner overlay (FR-RC-03, App-Stack pattern)
    is_restricted_partner: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false", default=False
    )

    # DEPRECATED — see sales_pairings table (V&R Closure #2, FR-T-03).
    #
    # This single-column pairing cannot express per-service-offering pairings
    # required by V&R Table 9 row 3 (Must). It is preserved (non-NULL never
    # backfilled, never read by any service layer) only to keep historical
    # data intact and avoid a destructive migration. New code MUST use
    # `SalesPairing` (src/models/sales_pairing.py) and the service in
    # `src/services/sales_pairing_service.py`.
    pre_sales_pair_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    # ── Self-serve auth fields (added in migration 0009) ──────────────────
    # bcrypt hash; NULL for SSO-only users whose password lives in Entra.
    password_hash: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # Unique within org when present (partial index). NULL allowed so old
    # rows + SSO-provisioned rows don't need a backfilled username.
    username: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # Profile fields collected at registration time. All optional so existing
    # users continue to work without backfill.
    mobile_number: Mapped[str | None] = mapped_column(String(32), nullable=True)
    department: Mapped[str | None] = mapped_column(String(100), nullable=True)
    job_title: Mapped[str | None] = mapped_column(String(100), nullable=True)
    work_location: Mapped[str | None] = mapped_column(String(100), nullable=True)
    # User Timezone Capability: IANA zone name (e.g. 'America/New_York').
    # NULL = not set -> client auto-detects the device zone, server falls back
    # to UTC. A DISPLAY/INPUT preference only; storage stays UTC everywhere.
    # Additive + nullable -> zero backfill.
    timezone: Mapped[str | None] = mapped_column(String(64), nullable=True)

    # Approval gate. Self-registered users land 'pending' and CANNOT log in
    # until an admin flips this to 'approved'. SSO/seeded users default to
    # 'approved' via server_default so they keep working unchanged.
    approval_status: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        server_default="approved",
        default="approved",
    )
    # What this person ASKED to be — never what they may do. `role` above is
    # the authority; this is a request, and NULL ("never asked") is the common
    # case for a directory sign-in.
    #
    # It exists because the approval queue's "Requested Role" column used to
    # render `role`, which for a directory user is the placeholder the app
    # picked — so an admin was shown a request nobody had made, next to an
    # Approve button that grants org-wide access. See migration 0094.
    #
    # Deliberately a plain string, not the role enum: a request may name a role
    # that was renamed or is not grantable, and that must not make the row
    # unreadable. The grant path validates; this only records.
    requested_role: Mapped[str | None] = mapped_column(String(32), nullable=True)
    #: Free text from the person — "joining the APAC pre-sales team". Carries
    #: what a role name on its own cannot.
    requested_role_note: Mapped[str | None] = mapped_column(Text, nullable=True)

    #: PER-USER DATA ACCESS, layer 1 of 2 — see `UserRegion` below for layer 2.
    #:
    #: `organization` (the default, and what every pre-existing row holds) means
    #: this person reads whatever their role and region already allow.
    #: `own` narrows every LIST read of accounts / contacts / leads /
    #: opportunities — and everything derived from them: search, exports,
    #: reports, KPIs, revenue, Today — to rows where `owner_user_id` is them.
    #:
    #: OWNERSHIP, NOT AUTHORSHIP. There is no creator column on any of the four
    #: tables; `owner_user_id` is set to the creator at create time and moves on
    #: reassignment. So a record handed to this person becomes visible and one
    #: taken away stops being — which is the behaviour a sales org actually
    #: wants, and the only one the schema can honour without inventing history.
    #:
    #: Deliberately `varchar`, not a PG enum, for the reason migration 0094 gives
    #: about `requested_role`: a third scope must not need a type migration.
    #: The resolver treats any unrecognised value as the restrictive one.
    data_scope: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        server_default="organization",
        default="organization",
    )

    #: Business division — `services` (default) or `staffing` (0098). Chosen by
    #: an administrator in Settings → Users and resolved PER REQUEST (never a
    #: token claim), so a move takes effect on the person's next call. It
    #: decides which partition of the org's data they read and write; see
    #: `src/core/division.py`. varchar for the same reason as `data_scope`.
    division: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        server_default="services",
        default="services",
    )

    #: AE ramp (0113). Tenure and cohort are DERIVED from this — never typed —
    #: in `services/staffing_ramp_rules.py`. NULL = not set; the scorecard then
    #: says "Cohort: not set" rather than guessing.
    hire_date: Mapped[_dt.date | None] = mapped_column(Date, nullable=True)
    #: The manager this person reports to (0113): the scorecard's "My team".
    #: Same-org by a composite FK; deleting the manager only clears the line.
    reports_to_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)

    approval_decided_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    approval_decided_at: Mapped[_dt.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True,
    )
    approval_notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (UniqueConstraint("org_id", "email", name="org_email_unique"),)

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}".strip()

    def __repr__(self) -> str:
        return f"<User {self.email}>"


class UserRegion(Base, IdMixin, TenantMixin, TimestampMixin):
    """PER-USER DATA ACCESS, layer 2 — the regions one person may reach.

    `users.region_id` is a different fact and stays where it is: it is the
    person's HOME region, it rides the access token, and it seeds the region on
    records they create. It answers "where does this person sit". This table
    answers "what may they see", and the two are only the same by coincidence.

    EMPTY MEANS ALL, AND THAT IS THE DEFAULT
    ----------------------------------------
    No rows for a user = no per-user region restriction = their role decides, as
    it did before this table existed. That is what makes the migration a no-op
    for every user already in the system: the restriction is something an
    administrator adds, never something they must remember to remove.

    The inverse — "no rows means nothing" — was rejected. It would have made the
    migration itself a mass lockout, and it is the failure mode the
    restricted-partner overlay already demonstrates: `is_restricted_partner`
    with no allow-list row shows the user an empty product with no way out
    (CTO-REVIEW-V1 L-3). One of those in the codebase is enough.

    WHY region_id IS RESTRICT AND NOT CASCADE
    -----------------------------------------
    CASCADE here would be a silent privilege escalation. Deleting a region would
    drop the grant rows that mention it, and a user who had been narrowed to
    exactly that one region would come back as "no rows" — which this table
    defines as *every* region. An administrator tidying the catalogue would have
    widened somebody's access without being asked and without being told.

    So the reference is RESTRICT, and `routers/regions.py` counts these grants in
    the in-use guard it already runs over accounts, leads, opportunities and
    users. A region somebody is granted cannot be deleted until that grant is
    removed, which is a decision an administrator makes on purpose.
    """

    __tablename__ = "user_regions"

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    region_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("regions.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )

    __table_args__ = (
        UniqueConstraint("user_id", "region_id", name="uq_user_regions_user_region"),
        # Tenancy at the database, matching the composite keys migration 0086
        # put on every other `region_id` column. `regions` already carries
        # `uq_regions_org_id_id`, so this is available today. The mirror-image
        # key on `users` is NOT added here: migration 0093 deliberately defers
        # `uq_users_org_id_id` ("52 inbound foreign keys, it goes last, on its
        # own"), and this table is not the place to pre-empt that decision.
        ForeignKeyConstraint(
            ["org_id", "region_id"],
            ["regions.org_id", "regions.id"],
            name="fk_user_regions_region_same_org",
            ondelete="RESTRICT",
        ),
    )

    def __repr__(self) -> str:
        return f"<UserRegion user={self.user_id} region={self.region_id}>"


class PasswordResetToken(Base, IdMixin):
    """One-shot password-reset token.

    `token_hash` is the SHA-256 hex of the raw token — the raw token is
    emailed once and never persisted. Tokens are single-use: `used_at` is
    set the moment the token successfully redeems against the reset
    endpoint; subsequent attempts reject.

    Issued by POST /auth/forgot-password, consumed by POST /auth/reset-password.
    """
    __tablename__ = "password_reset_tokens"

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    expires_at: Mapped[_dt.datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used_at: Mapped[_dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[_dt.datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default="now()",
    )


class UserAccessLog(Base, IdMixin):
    """Append-only audit log of authentication + access decisions.

    Written by the auth router + admin actions. Never updated, never deleted
    (downgrade is not part of normal ops). org_id is NULL for failed logins
    that occur before we know which org the credentials belong to.
    """
    __tablename__ = "user_access_logs"

    org_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=True,
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    # auth.register | auth.login.success | auth.login.fail |
    # auth.password_reset.request | auth.password_reset.complete |
    # admin.user.approve | admin.user.reject | admin.user.deactivate | …
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    ip: Mapped[str | None] = mapped_column(String(45), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(512), nullable=True)
    success: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    # Free-form jsonb for context (target_user_id, reason, etc.).
    details: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[_dt.datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default="now()",
    )
