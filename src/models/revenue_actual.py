"""Ledger 4 — Actuals (realized revenue). RD §H.

The fourth Book-of-Business ledger, kept SEPARATE from Targets / Forecast /
BoB-snapshot (never mixed into one table or one formula). Actuals are keyed
by opportunity x fiscal period (RD §H) and represent delivered/recognized
revenue back-flowing from Delivery/PMO.

Append-only, signed corrections (accounting-ledger style): a correction is a
new row with a positive or negative amount and its own source_reference — the
read sums all rows for a period, so history and audit are never lost. The
unique constraint makes the automated feed idempotent (re-delivery safe)
while still allowing distinct manual corrections.

Dual-path by design: `source` is `manual` (a real operator entry, gated to
delivery_pmo_user / org_admin / super_admin) or `pmo_feed` (the automated
Delivery→StaffMind return path under the system actor). Both are real — no mock.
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
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import NUMERIC, UUID
from sqlalchemy.orm import Mapped, mapped_column

from src.db.base import Base, IdMixin, TenantMixin, TimestampMixin


class RevenueActual(Base, IdMixin, TenantMixin, TimestampMixin):
    __tablename__ = "revenue_actuals"

    opportunity_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("opportunities.id", ondelete="RESTRICT"),
        nullable=False,
    )
    # Derived from recognized_at + org fiscal_year_start_month (RD §H key).
    fiscal_year: Mapped[int] = mapped_column(Integer, nullable=False)
    fiscal_period: Mapped[int] = mapped_column(Integer, nullable=False)  # month 1..12
    period_start: Mapped[date] = mapped_column(Date, nullable=False)
    period_end: Mapped[date] = mapped_column(Date, nullable=False)
    # Signed: positive recognition, negative correction (append-only).
    amount: Mapped[Decimal] = mapped_column(NUMERIC(14, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    source: Mapped[str] = mapped_column(String(20), nullable=False)  # manual | pmo_feed
    source_reference: Mapped[str | None] = mapped_column(String(200), nullable=True)
    recognized_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    entered_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    note: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        # Idempotent feed (re-delivery safe) while allowing multiple manual
        # corrections that carry distinct references.
        UniqueConstraint(
            "org_id",
            "opportunity_id",
            "fiscal_year",
            "fiscal_period",
            "source_reference",
            name="uq_revenue_actuals_idem",
        ),
    )
