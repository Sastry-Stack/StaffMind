"""LeadStatusDisplay — admin-managed display attributes for the backend
LeadStatus enum.

Phase 1 thin-slice of the Leads redesign. The `code` column is locked to a
value from `src.models.lead.LeadStatus` (the workflow state machine, owned
by code) — admins can edit label / color / icon / sort / KPI visibility,
but they cannot add or remove status codes.

Spec: docs/lead-redesign.md §3 (config foundation).
"""

from __future__ import annotations

from sqlalchemy import Boolean, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from src.db.base import Base, IdMixin, TenantMixin, TimestampMixin


class LeadStatusDisplay(Base, IdMixin, TenantMixin, TimestampMixin):
    __tablename__ = "lead_statuses_display"

    # Mirrors src/models/lead.py::LeadStatus values.
    code: Mapped[str] = mapped_column(String(40), nullable=False)
    label: Mapped[str] = mapped_column(String(100), nullable=False)
    # Token name keyed to the frontend theme (info / warning / success /
    # destructive / primary / muted). Free-form to avoid lock-step coupling
    # with the design tokens; the UI falls back to muted for unknown tokens.
    color: Mapped[str] = mapped_column(String(40), nullable=False, server_default="muted")
    # Optional emoji or icon shortcode shown next to the label.
    icon: Mapped[str | None] = mapped_column(String(40), nullable=True)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0", default=0)
    # When true, this status renders as a KPI card on the Leads page.
    show_as_kpi_card: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false", default=False
    )
    # is_active=false hides the status from filters/dropdowns but keeps it
    # selectable on leads that already have the code (data preservation).
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="true", default=True
    )

    __table_args__ = (
        UniqueConstraint("org_id", "code", name="uq_lead_statuses_display_org_code"),
    )

    def __repr__(self) -> str:
        return f"<LeadStatusDisplay {self.code} ({self.label})>"
