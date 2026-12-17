
from __future__ import annotations

from sqlalchemy import Boolean, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from src.db.base import Base, IdMixin, TenantMixin, TimestampMixin


class LeadStatusDisplay(Base, IdMixin, TenantMixin, TimestampMixin):
    __tablename__ = "lead_statuses_display"

    code: Mapped[str] = mapped_column(String(40), nullable=False)
    label: Mapped[str] = mapped_column(String(100), nullable=False)
    color: Mapped[str] = mapped_column(String(40), nullable=False, server_default="muted")
    icon: Mapped[str | None] = mapped_column(String(40), nullable=True)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0", default=0)
    show_as_kpi_card: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false", default=False
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="true", default=True
    )

    __table_args__ = (
        UniqueConstraint("org_id", "code", name="uq_lead_statuses_display_org_code"),
    )

    def __repr__(self) -> str:
        return f"<LeadStatusDisplay {self.code} ({self.label})>"
