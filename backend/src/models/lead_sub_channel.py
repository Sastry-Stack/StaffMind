
from __future__ import annotations

from sqlalchemy import Boolean, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from src.db.base import Base, IdMixin, TenantMixin, TimestampMixin


class LeadSubChannel(Base, IdMixin, TenantMixin, TimestampMixin):
    __tablename__ = "lead_sub_channels"

    source_channel: Mapped[str] = mapped_column(String(40), nullable=False)
    label: Mapped[str] = mapped_column(String(100), nullable=False)
    icon: Mapped[str | None] = mapped_column(String(40), nullable=True)
    sort_order: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default="0", default=0
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="true", default=True
    )

    __table_args__ = (
        UniqueConstraint(
            "org_id", "source_channel", "label",
            name="uq_lead_sub_channels_org_channel_label",
        ),
    )

    def __repr__(self) -> str:
        return f"<LeadSubChannel {self.source_channel}::{self.label}>"
