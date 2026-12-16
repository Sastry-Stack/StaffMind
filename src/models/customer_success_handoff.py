"""CustomerSuccessHandoff — the sales→CS handoff created when a deal is won
and the account activates (MVP-1).

Distinct from the salesperson ownership hand-off (`handoff.py`) and the
Delivery/PMO engagement hand-off (`delivery_pmo_handoff_service.py`): this
is the customer-success onboarding brief. It is an agent-composed work
product created through the Action Execution Engine (`create_cs_handoff`),
so it is auditable and surfaces on Today's AI-completed feed.
"""

from __future__ import annotations

import enum
import uuid
from typing import Any

from sqlalchemy import ForeignKey, Text
from sqlalchemy.dialects.postgresql import ENUM, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from src.db.base import Base, IdMixin, TenantMixin, TimestampMixin


class CsHandoffStatus(str, enum.Enum):
    PENDING = "pending"        # created, awaiting CS acknowledgement
    ACKNOWLEDGED = "acknowledged"


class CustomerSuccessHandoff(Base, IdMixin, TenantMixin, TimestampMixin):
    __tablename__ = "customer_success_handoffs"

    opportunity_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("opportunities.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("accounts.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    # The seller the handoff comes FROM (deal owner). CS-side ownership is
    # assigned later; there is no CS role model yet, so recipient routing
    # is via Today + notification to the seller until one exists.
    from_owner_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    status: Mapped[CsHandoffStatus] = mapped_column(
        ENUM(
            CsHandoffStatus,
            values_callable=lambda x: [e.value for e in x],
            name="cs_handoff_status_enum",
            create_type=True,
        ),
        nullable=False,
        server_default=CsHandoffStatus.PENDING.value,
        default=CsHandoffStatus.PENDING,
    )
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    evidence_refs: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)
    # Which engine intent created it (governance chain).
    source_intent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
