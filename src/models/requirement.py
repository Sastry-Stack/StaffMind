"""Requirement — a Staffing client's confirmed need for ONE role.

Staffing's equivalent of an Opportunity, and deliberately NOT an Opportunity:
an opportunity is one deal with a value that is won or lost as a whole, while a
requirement is one role ("Mainframe Developer") with a number of seats, each of
which is filled by us (WON) or not (LOST) on its own. One Staffing lead usually
becomes several requirements — one per role, each with its own type.

THE POSITION IS THE UNIT OF OUTCOME. `requirement_positions` holds one row per
seat. The requirement's status is DERIVED from them (any seat open ⇒ Open,
none ⇒ Closed) and is never typed in by a person, so it cannot disagree with
the seats beneath it. Reopening never rewrites history: it adds a seat, or
returns one decided seat to open, and the audit log records which and why.

Out of scope here, by the org's decision (2026-11): candidates and submissions
live in the recruiting system. A won seat records THAT we filled it, not who.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    Date,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from src.db.base import Base, DivisionMixin, IdMixin, SoftDeleteMixin, TenantMixin, TimestampMixin


class Requirement(Base, IdMixin, TenantMixin, TimestampMixin, SoftDeleteMixin, DivisionMixin):
    # Overrides DivisionMixin's 'services' default, to agree with 0098. A
    # requirement is a Staffing record — there is no Services requirement — so
    # a raw INSERT that omits the column should land where its people can see
    # it. The ORM never relies on this: `db/division_scope.py` stamps every
    # insert from the session. Autogenerate compares against the model, which
    # is why the two have to say the same thing. See 0102's note.
    division: Mapped[str] = mapped_column(String(16), nullable=False, server_default="staffing")

    __tablename__ = "requirements"

    #: Human reference, "REQ-0151". Unique per org.
    short_id: Mapped[str] = mapped_column(String(20), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    staffing_type: Mapped[str] = mapped_column(String(30), nullable=False)

    account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("accounts.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    #: The lead this requirement was converted from. NULL when raised directly
    #: against an account.
    lead_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("leads.id", ondelete="SET NULL"), nullable=True, index=True
    )
    hiring_manager_contact_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("contacts.id", ondelete="SET NULL"), nullable=True
    )
    owner_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    region_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("regions.id", ondelete="RESTRICT"), nullable=True
    )
    location: Mapped[str | None] = mapped_column(String(150), nullable=True)
    #: Work arrangement: onsite | hybrid | remote.
    work_mode: Mapped[str | None] = mapped_column(String(20), nullable=True)
    skills: Mapped[str | None] = mapped_column(Text, nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: When the people are needed, and for how long (0099).
    start_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    duration_months: Mapped[int | None] = mapped_column(Integer, nullable=True)
    #: Derived from the seats (open | closed); stored for listing and filtering,
    #: rewritten by the service every time a seat changes — never by a person.
    status: Mapped[str] = mapped_column(String(10), nullable=False, server_default="open")
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    #: Where the requirement is, set by its owner (0101): open | sourcing |
    #: submitted | interviewing | offer. "Closed" is NOT a stage anyone sets —
    #: it is `status`, derived from the positions (staffing_rules
    #: .effective_stage).
    stage: Mapped[str] = mapped_column(String(20), nullable=False, server_default="open")

    #: Money (0101). Which fields apply depends on the TYPE
    #: (staffing_rules.TYPE_MONEY_FIELDS); the arithmetic lives only in
    #: revenue_formulas. Blank = not entered yet, never $0.
    bill_rate: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    pay_rate: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    vms_fee_pct: Mapped[Decimal | None] = mapped_column(Numeric(5, 2), nullable=True)
    salary: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    fee_pct: Mapped[Decimal | None] = mapped_column(Numeric(5, 2), nullable=True)
    project_value: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    project_cost: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)

    __table_args__ = (UniqueConstraint("org_id", "short_id", name="uq_requirements_org_short_id"),)


class RequirementRole(Base, IdMixin, TenantMixin, TimestampMixin, DivisionMixin):
    """One ROLE inside a requirement — "Mainframe Developer" — and its seats.

    Srikanth, 2026-11-30: "Roles are below requirements. One requirement deals
    with multiple roles... and each one may deal with a different level of
    stages."

    The requirement is the engagement ("Mainframe modernization") and holds
    the things true of all of it: the account, the lead, the hiring manager,
    the owner. A role holds everything that varies between the people being
    hired — the title, the TYPE, the rates (a program manager does not cost
    what a QA costs), the dates, and its own `stage`, so four roles on one
    requirement can sit at sourcing, submitted, interviewing and offer at the
    same time. The old shape could not say that.
    """

    __tablename__ = "requirement_roles"

    division: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default="staffing"
    )

    requirement_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("requirements.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    #: 1..n within the requirement, for a stable order on screen.
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    staffing_type: Mapped[str] = mapped_column(String(30), nullable=False)
    #: Per ROLE. Set by the owner; "Closed" is never typed — that is `status`,
    #: derived from this role's own seats.
    stage: Mapped[str] = mapped_column(String(20), nullable=False, server_default="open")
    #: Derived from the seats, exactly as a requirement's is derived from its
    #: roles. Written only by the service's refresh, never by a person.
    status: Mapped[str] = mapped_column(String(10), nullable=False, server_default="open")
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    start_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    duration_months: Mapped[int | None] = mapped_column(Integer, nullable=True)
    skills: Mapped[str | None] = mapped_column(Text, nullable=True)
    work_mode: Mapped[str | None] = mapped_column(String(20), nullable=True)
    location: Mapped[str | None] = mapped_column(String(150), nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)

    #: Money (0104). Which fields apply depends on THIS ROLE's type
    #: (staffing_rules.TYPE_MONEY_FIELDS); the arithmetic lives only in
    #: revenue_formulas. Blank = not entered yet, never $0.
    bill_rate: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    pay_rate: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    vms_fee_pct: Mapped[Decimal | None] = mapped_column(Numeric(5, 2), nullable=True)
    salary: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    fee_pct: Mapped[Decimal | None] = mapped_column(Numeric(5, 2), nullable=True)
    project_value: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    project_cost: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)

    __table_args__ = (
        UniqueConstraint("requirement_id", "seq", name="uq_requirement_roles_seq"),
    )


class RequirementPosition(Base, IdMixin, TenantMixin, TimestampMixin):
    """One seat of a requirement. `outcome`: open | won | lost."""

    __tablename__ = "requirement_positions"

    requirement_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("requirements.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    #: The ROLE this seat fills (0104). `requirement_id` above is kept
    #: alongside it for query convenience, and the two CANNOT disagree: the
    #: database carries a three-column key `(org_id, requirement_id, role_id)`
    #: back to the role, so a denormalised parent is not a second truth.
    role_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("requirement_roles.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    #: 1..n within the requirement — "Position 3 of 4".
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    outcome: Mapped[str] = mapped_column(String(10), nullable=False, server_default="open")
    outcome_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    decided_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    #: A WON seat's dates (0113). Start drives the weekly GP run-rate; end
    #: drives the roll-off alert. Full-Time has a start and never an end.
    start_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    end_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    #: A LOST seat's countable reason (0113): rate | competitor | client_hold |
    #: other. `outcome_reason` stays as the optional explanation.
    loss_reason: Mapped[str | None] = mapped_column(String(20), nullable=True)

    __table_args__ = (
        UniqueConstraint("requirement_id", "seq", name="uq_requirement_positions_seq"),
    )


class RequirementRoleEvent(Base, IdMixin, TenantMixin, TimestampMixin, DivisionMixin):
    """A submittal or a client interview on a ROLE (0113) — counts and dates.

    The client's Stage 3 → 4 ("submittals sent; client interview
    timestamped"). Candidates stay in the recruiting system (the decision that
    made Staffing), so this records THAT three profiles went out on Dec 2,
    never whose. Last-interview dates, interview counts, role aging and the
    feedback-stall alert are all read from these rows — nothing else stores
    them.
    """

    __tablename__ = "requirement_role_events"

    division: Mapped[str] = mapped_column(String(16), nullable=False, server_default="staffing")
    requirement_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    role_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    #: The SEAT this entry is about (0114), or None for one covering the whole
    #: role ("3 profiles sent for these 10 positions"). Same requirement by key.
    position_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    #: submittal | interview_scheduled | interview_completed
    kind: Mapped[str] = mapped_column(String(30), nullable=False)
    occurred_on: Mapped[date] = mapped_column(Date, nullable=False)
    candidates: Mapped[int] = mapped_column(Integer, nullable=False)
    #: first | second | final | other — interviews only.
    interview_round: Mapped[str | None] = mapped_column(String(20), nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    logged_by_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)


class StaffingBenchmark(Base, IdMixin, TenantMixin, TimestampMixin):
    """The org's AE-ramp benchmarks (0113): cohort targets, red-flag limits,
    stage win %, alert limits — one JSON row per org, validated and defaulted
    by `services/staffing_ramp_rules.py`. No row = the client's defaults."""

    __tablename__ = "staffing_benchmarks"

    config: Mapped[dict] = mapped_column(JSONB, nullable=False)
    updated_by_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)


class RoleAssignment(Base, IdMixin, TenantMixin, TimestampMixin, DivisionMixin):
    """A recruiter put on a ROLE (0105).

    Srikanth, 2026-11-30: "the recruiters get assigned roles, not the whole
    requirement... one position gets assigned to multiple recruiters."

    Many-to-many on purpose: several recruiters work one role, and one
    recruiter carries several. Assigning somebody "the whole requirement" is
    assigning them each of its roles — a convenience over this table, not a
    second shape to store.

    This is NOT who closed a seat. `RequirementPosition.decided_by_user_id` is
    that, and the two are different facts: assignment says "you are on this",
    the decision says "you closed this". Keeping them apart is what makes
    "put on three roles, closed nothing" a question anybody can answer.
    """

    __tablename__ = "role_assignments"

    division: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default="staffing"
    )
    role_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("requirement_roles.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    assigned_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    __table_args__ = (
        UniqueConstraint("role_id", "user_id", name="uq_role_assignments_role_user"),
    )
