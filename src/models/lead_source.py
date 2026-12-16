"""LeadSource — admin-managed display attributes for the backend
SourceChannel enum.

Phase 1 (slice 2) of the Leads redesign. The `code` column is locked to
a value from `src.models.lead.SourceChannel` — admins can edit label /
icon / sort / activate-deactivate but cannot add or remove codes
(adding new sources would require the SourceChannel enum to become a
FK, which is the larger Phase 2 refactor flagged in the redesign plan).

Spec: docs/lead-redesign.md §3 (config foundation).
"""

from __future__ import annotations

from sqlalchemy import Boolean, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from src.db.base import Base, IdMixin, TenantMixin, TimestampMixin


class LeadSource(Base, IdMixin, TenantMixin, TimestampMixin):
    __tablename__ = "lead_sources"

    # Mirrors src/models/lead.py::SourceChannel values.
    code: Mapped[str] = mapped_column(String(40), nullable=False)
    label: Mapped[str] = mapped_column(String(100), nullable=False)
    # Optional emoji or icon shortcode shown next to the label.
    icon: Mapped[str | None] = mapped_column(String(40), nullable=True)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0", default=0)
    # is_active=false hides the source from the Create Lead dropdown but
    # keeps it readable for leads that already have the code (Iron Rule:
    # never break referential reads).
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="true", default=True
    )
    # Locked codes (seeded from the SourceChannel enum) cannot be hard-
    # deleted; admins can only toggle is_active. Reserved for a future
    # slice where admins can register *new* sources beyond the enum.
    is_system: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="true", default=True
    )

    __table_args__ = (
        UniqueConstraint("org_id", "code", name="uq_lead_sources_org_code"),
    )

    def __repr__(self) -> str:
        return f"<LeadSource {self.code} ({self.label})>"
