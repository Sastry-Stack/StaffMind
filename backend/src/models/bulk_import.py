
from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from src.db.base import Base, IdMixin, TenantMixin, TimestampMixin

JOB_ENTITY_TYPES = ("account", "contact", "lead", "opportunity")
JOB_STATUSES     = ("uploaded", "ready_for_review", "committing", "committed", "failed")
ROW_STATUSES     = ("pending_review", "accepted", "rejected", "committed", "failed", "duplicate")


class BulkImportJob(Base, IdMixin, TenantMixin, TimestampMixin):
    __tablename__ = "bulk_import_jobs"

    entity_type: Mapped[str] = mapped_column(String(20), nullable=False)
    file_name: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="uploaded")

    uploaded_by_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    total_rows:          Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rows_pending_review: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rows_accepted:       Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rows_rejected:       Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rows_committed:      Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rows_failed:         Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    committed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    promise_open_deals: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false"), default=False,
    )


class BulkImportRow(Base, IdMixin, TenantMixin, TimestampMixin):
    __tablename__ = "bulk_import_rows"
    __table_args__ = (
        UniqueConstraint("job_id", "row_number", name="uq_bulk_import_rows_job_row"),
    )

    job_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("bulk_import_jobs.id", ondelete="CASCADE"),
        nullable=False,
    )
    row_number: Mapped[int] = mapped_column(Integer, nullable=False)
    raw_data: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending_review")

    matched_entity_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True,
    )
    dedup_similarity: Mapped[Decimal | None] = mapped_column(Numeric(5, 3), nullable=True)
    validation_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    committed_entity_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True,
    )
