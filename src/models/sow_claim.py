"""SOW reference + Claim surface cache. Spec: §03.6.

Iron Rule 2: Claim is source of truth — StaffMind caches read-only state.
"""

from __future__ import annotations

import enum
import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import DateTime, ForeignKey, String, Text
from sqlalchemy.dialects.postgresql import ENUM, JSONB, NUMERIC, UUID
from sqlalchemy.orm import Mapped, mapped_column

from src.db.base import Base, IdMixin, TenantMixin, TimestampMixin


class ClaimArtefactStatus(str, enum.Enum):
    NOT_STARTED = "not_started"
    IN_DRAFT = "in_draft"
    SENT_TO_CUSTOMER = "sent_to_customer"
    IN_REDLINE = "in_redline"
    COUNTERSIGNED = "countersigned"
    CANCELLED = "cancelled"


class ClaimRedlineState(str, enum.Enum):
    NONE = "none"
    WITH_LEGAL = "with_legal"
    WITH_CUSTOMER = "with_customer"
    RESOLVED = "resolved"


class SowReference(Base, IdMixin, TenantMixin, TimestampMixin):
    __tablename__ = "sow_references"

    opportunity_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("opportunities.id", ondelete="CASCADE"), nullable=False, index=True
    )
    claim_sow_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    docusign_envelope_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    file_object_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    signed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    total_amount: Mapped[Decimal] = mapped_column(NUMERIC(14, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    payment_terms: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)


class ClaimStatusSurface(Base, IdMixin, TenantMixin, TimestampMixin):
    __tablename__ = "claim_status_surface"

    opportunity_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("opportunities.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    nda_status: Mapped[ClaimArtefactStatus | None] = mapped_column(
        ENUM(ClaimArtefactStatus, values_callable=lambda x: [e.value for e in x], name="claim_artefact_status_enum", create_type=True), nullable=True
    )
    msa_status: Mapped[ClaimArtefactStatus | None] = mapped_column(
        ENUM(ClaimArtefactStatus, values_callable=lambda x: [e.value for e in x], name="claim_artefact_status_enum", create_type=False), nullable=True
    )
    sow_status: Mapped[ClaimArtefactStatus | None] = mapped_column(
        ENUM(ClaimArtefactStatus, values_callable=lambda x: [e.value for e in x], name="claim_artefact_status_enum", create_type=False), nullable=True
    )
    redline_state: Mapped[ClaimRedlineState | None] = mapped_column(
        ENUM(ClaimRedlineState, values_callable=lambda x: [e.value for e in x], name="claim_redline_state_enum", create_type=True), nullable=True
    )
    last_synced_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    claim_object_ids: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
