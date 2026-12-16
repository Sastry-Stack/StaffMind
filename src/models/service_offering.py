"""Service Offering — Pinacca taxonomy (Integration, Artchestra, Cloud, ...).

Spec: docs/03-data-model.md §3.1 service_offerings.
Per Kannan's May 7 review: targets are apportioned per service offering.
Stable IDs — names may change.
"""

from __future__ import annotations

import uuid

from sqlalchemy import Boolean, ForeignKey, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from src.db.base import Base, IdMixin, TenantMixin, TimestampMixin


class ServiceOffering(Base, IdMixin, TenantMixin, TimestampMixin):
    __tablename__ = "service_offerings"

    name: Mapped[str] = mapped_column(String(100), nullable=False)
    code: Mapped[str] = mapped_column(String(50), nullable=False)
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("service_offerings.id", ondelete="SET NULL"),
        nullable=True,
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default="true",
        default=True,
    )

    __table_args__ = (UniqueConstraint("org_id", "code", name="org_code_unique"),)

    def __repr__(self) -> str:
        return f"<ServiceOffering {self.code}>"
