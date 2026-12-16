"""Organization — top-level tenant.

Spec: docs/03-data-model.md §3.1 organizations.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, String, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, NUMERIC, UUID
from sqlalchemy.orm import Mapped, mapped_column

from src.db.base import Base, IdMixin, TimestampMixin

#: The tenant lifecycle (LIF-05). A tenant's status governs every path that
#: touches its data, not just the login screen.
#:
#:   provisioning — the row exists and catalogues are seeding. NO sign-in, no
#:       token issuance, no background job. This state exists so a half-finished
#:       provisioning run can never admit a user: a crash leaves an org that a
#:       platform admin can see and nobody can enter.
#:   active       — normal operation.
#:   suspended    — reversible. No authentication, and existing access tokens
#:       stop working within the documented bound. Data is retained untouched;
#:       jobs skip the org deliberately, counted and logged.
#:   archived     — terminal by intent, still reversible by a platform admin.
#:       Nothing is destroyed (rule 13 is soft-delete-only, and that applies to
#:       a tenant as much as to a record). Excluded from every enumeration.
ORG_STATUSES = ("provisioning", "active", "suspended", "archived")

#: Statuses whose users may hold a session. Everything else is refused at the
#: trust boundary, not at the login form.
ORG_STATUSES_ADMITTING_USERS = frozenset({"active"})


class Organization(Base, IdMixin, TimestampMixin):
    __tablename__ = "organizations"

    name: Mapped[str] = mapped_column(String(255), nullable=False)
    slug: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    domain: Mapped[str | None] = mapped_column(String(255), nullable=True)
    logo_url: Mapped[str | None] = mapped_column(String(2048), nullable=True)

    # --- Lifecycle (TEN-01, LIF-04, LIF-05, LIF-13) -------------------------
    # `id` is the immutable identifier and `slug` the mutable-in-principle
    # alias; what was missing is a STATUS, without which nothing can be
    # suspended. Before this column there was no point in the request path
    # where an active check could even run — `get_current_actor` never loaded
    # the Organization row at all.
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default="active", default="active", index=True
    )
    status_reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
    status_changed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    status_changed_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    #: The vendor's own organization. Marks the ONE org whose `super_admin`
    #: users may reach platform routes.
    #:
    #: This exists because `super_admin` is an ordinary role on an ordinary
    #: user row inside some org. Gating platform APIs on the role alone would
    #: let a customer promote their own admin to `super_admin` inside their own
    #: tenant and reach every other tenant's control plane (IAM-04). No API
    #: sets this column; it is set by migration only, and a partial unique
    #: index allows exactly one org to carry it.
    is_platform: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false", default=False
    )

    #: When true, this org's users may only authenticate through their identity
    #: provider — the local email/password path is refused for them. A customer
    #: federating their own directory generally wants this on, so that
    #: offboarding in their IdP is offboarding here too.
    sso_enforced: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false", default=False
    )

    #: Which divisions this organisation has — `services`, `staffing`, or both
    #: (migration 0112). Set by the Platform Admin only. Every request refuses
    #: a division not listed here, so an org that bought only one StaffMind cannot
    #: see or reach the other. Never empty (CHECK); turning one off hides its
    #: data and deletes nothing.
    enabled_divisions: Mapped[list[str]] = mapped_column(
        ARRAY(String(16)),
        nullable=False,
        server_default=text("ARRAY['services','staffing']::varchar(16)[]"),
        default=lambda: ["services", "staffing"],
    )

    settings: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        server_default="{}",
        default=dict,
    )

    subscription_plan: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
        server_default="internal",
        default="internal",
    )

    # AI budget guardrails per docs/21-cost-model.md
    ai_budget_usd: Mapped[Decimal] = mapped_column(
        NUMERIC(10, 2),
        nullable=False,
        server_default="500.00",
        default=Decimal("500.00"),
    )
    ai_spent_usd: Mapped[Decimal] = mapped_column(
        NUMERIC(10, 2),
        nullable=False,
        server_default="0.00",
        default=Decimal("0.00"),
    )

    __table_args__ = (
        CheckConstraint("slug ~ '^[a-z0-9-]+$'", name="slug_format"),
        CheckConstraint("ai_budget_usd >= 0", name="ai_budget_non_negative"),
        CheckConstraint("ai_spent_usd >= 0", name="ai_spent_non_negative"),
        # The status set is enforced by the STORE, not only by application code
        # (LIF-03). A typo'd status that reached the database would silently
        # lock a tenant out, because every gate below tests for "active".
        CheckConstraint(
            "status IN ('provisioning', 'active', 'suspended', 'archived')",
            name="org_status_valid",
        ),
        # Known divisions only, and never none (migration 0112).
        CheckConstraint(
            "cardinality(enabled_divisions) >= 1 "
            "AND enabled_divisions <@ ARRAY['services','staffing']::varchar(16)[]",
            name="enabled_divisions_valid",
        ),
    )

    @property
    def admits_users(self) -> bool:
        """Whether this org's users may hold a session right now (LIF-04)."""
        return self.status in ORG_STATUSES_ADMITTING_USERS

    def __repr__(self) -> str:
        return f"<Organization {self.slug}>"
