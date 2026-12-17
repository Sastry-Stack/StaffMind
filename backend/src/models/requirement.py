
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
    division: Mapped[str] = mapped_column(String(16), nullable=False, server_default="staffing")

    __tablename__ = "requirements"

    short_id: Mapped[str] = mapped_column(String(20), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    staffing_type: Mapped[str] = mapped_column(String(30), nullable=False)

    account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("accounts.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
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
    work_mode: Mapped[str | None] = mapped_column(String(20), nullable=True)
    skills: Mapped[str | None] = mapped_column(Text, nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    start_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    duration_months: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(10), nullable=False, server_default="open")
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    stage: Mapped[str] = mapped_column(String(20), nullable=False, server_default="open")

    bill_rate: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    pay_rate: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    vms_fee_pct: Mapped[Decimal | None] = mapped_column(Numeric(5, 2), nullable=True)
    salary: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    fee_pct: Mapped[Decimal | None] = mapped_column(Numeric(5, 2), nullable=True)
    project_value: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    project_cost: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)

    __table_args__ = (UniqueConstraint("org_id", "short_id", name="uq_requirements_org_short_id"),)


class RequirementRole(Base, IdMixin, TenantMixin, TimestampMixin, DivisionMixin):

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
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    staffing_type: Mapped[str] = mapped_column(String(30), nullable=False)
    stage: Mapped[str] = mapped_column(String(20), nullable=False, server_default="open")
    status: Mapped[str] = mapped_column(String(10), nullable=False, server_default="open")
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    start_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    duration_months: Mapped[int | None] = mapped_column(Integer, nullable=True)
    skills: Mapped[str | None] = mapped_column(Text, nullable=True)
    work_mode: Mapped[str | None] = mapped_column(String(20), nullable=True)
    location: Mapped[str | None] = mapped_column(String(150), nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)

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

    __tablename__ = "requirement_positions"

    requirement_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("requirements.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    role_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("requirement_roles.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    outcome: Mapped[str] = mapped_column(String(10), nullable=False, server_default="open")
    outcome_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    decided_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    start_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    end_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    loss_reason: Mapped[str | None] = mapped_column(String(20), nullable=True)

    __table_args__ = (
        UniqueConstraint("requirement_id", "seq", name="uq_requirement_positions_seq"),
    )


class RequirementRoleEvent(Base, IdMixin, TenantMixin, TimestampMixin, DivisionMixin):

    __tablename__ = "requirement_role_events"

    division: Mapped[str] = mapped_column(String(16), nullable=False, server_default="staffing")
    requirement_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    role_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    position_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    kind: Mapped[str] = mapped_column(String(30), nullable=False)
    occurred_on: Mapped[date] = mapped_column(Date, nullable=False)
    candidates: Mapped[int] = mapped_column(Integer, nullable=False)
    interview_round: Mapped[str | None] = mapped_column(String(20), nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    logged_by_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)


class StaffingBenchmark(Base, IdMixin, TenantMixin, TimestampMixin):

    __tablename__ = "staffing_benchmarks"

    config: Mapped[dict] = mapped_column(JSONB, nullable=False)
    updated_by_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)


class RoleAssignment(Base, IdMixin, TenantMixin, TimestampMixin, DivisionMixin):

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
