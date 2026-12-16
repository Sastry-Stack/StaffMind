"""Target + BoB + SalesForecast + DownSize. Spec: §03.5 (THE differentiator)."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Date, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import ENUM, NUMERIC, UUID
from sqlalchemy.orm import Mapped, mapped_column

from src.db.base import Base, IdMixin, TenantMixin, TimestampMixin
from src.models.opportunity import OppStage


class GtmTarget(Base, IdMixin, TenantMixin, TimestampMixin):
    __tablename__ = "gtm_targets"

    fiscal_year: Mapped[int] = mapped_column(Integer, nullable=False)
    # quarter: 1..4 for a quarter-specific target, or NULL for an annual
    # target (the historical behaviour). Both can coexist for the same
    # offering/salesperson — the annual row is the plan, the quarterly
    # rows are the phased breakdown. Read-time slicing prefers real
    # quarterly rows and falls back to annual/4 when none exist.
    quarter: Mapped[int | None] = mapped_column(Integer, nullable=True)
    service_offering_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("service_offerings.id", ondelete="RESTRICT"), nullable=False
    )
    salesperson_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    # region_id: set a target for a whole region directly (not tied to a
    # single salesperson). NULL = not region-scoped (org-wide or
    # per-salesperson depending on salesperson_user_id).
    region_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("regions.id", ondelete="SET NULL"), nullable=True
    )
    target_amount: Mapped[Decimal] = mapped_column(NUMERIC(14, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1", default=1)
    version_label: Mapped[str | None] = mapped_column(String(100), nullable=True)

    __table_args__ = (
        UniqueConstraint(
            "org_id", "fiscal_year", "quarter", "service_offering_id",
            "salesperson_user_id", "region_id", "version",
            name="uq_gtm_targets_unique",
        ),
    )


class BobSnapshot(Base, IdMixin, TenantMixin, TimestampMixin):
    """Delivery-published BoB. **WRITE PATH RESTRICTED to delivery_pmo_system role.**

    Iron Rule 3. Enforced at the API + service layer.
    """

    __tablename__ = "bob_snapshots"

    snapshot_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    period_start: Mapped[date] = mapped_column(Date, nullable=False)
    period_end: Mapped[date] = mapped_column(Date, nullable=False)
    salesperson_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    service_offering_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("service_offerings.id", ondelete="SET NULL"), nullable=True
    )
    bob_amount: Mapped[Decimal] = mapped_column(NUMERIC(14, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    source_system: Mapped[str] = mapped_column(String(50), nullable=False)
    source_reference: Mapped[str | None] = mapped_column(String(200), nullable=True)


class SalesForecast(Base, IdMixin, TenantMixin, TimestampMixin):
    """StaffMind-computed; materialized for fast dashboard reads. Spec: §05.09."""

    __tablename__ = "sales_forecasts"

    opportunity_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("opportunities.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    tcv_amount: Mapped[Decimal] = mapped_column(NUMERIC(14, 2), nullable=False)
    tcv_currency: Mapped[str] = mapped_column(String(3), nullable=False)
    probability_pct: Mapped[int] = mapped_column(Integer, nullable=False)
    expected_close_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    stage: Mapped[OppStage] = mapped_column(
        ENUM(OppStage, values_callable=lambda x: [e.value for e in x], name="opp_stage_enum", create_type=False), nullable=False
    )
    has_promise: Mapped[bool] = mapped_column(nullable=False)
    forecast_amount: Mapped[Decimal] = mapped_column(NUMERIC(14, 2), nullable=False)
    forecast_currency: Mapped[str] = mapped_column(String(3), nullable=False)
    recomputed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class DownSizeEvent(Base, IdMixin, TenantMixin, TimestampMixin):
    """FR-OC-07. Append-only event log of scope reductions."""

    __tablename__ = "down_size_events"

    opportunity_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("opportunities.id", ondelete="CASCADE"), nullable=False, index=True
    )
    applied_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    applied_by_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    original_tcv: Mapped[Decimal] = mapped_column(NUMERIC(14, 2), nullable=False)
    new_tcv: Mapped[Decimal] = mapped_column(NUMERIC(14, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    original_end_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    new_end_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    supporting_email_ref: Mapped[str | None] = mapped_column(Text, nullable=True)
