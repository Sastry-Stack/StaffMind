"""Sales + Pre-Sales pairing — V&R Closure #2 (FR-T-03 Must).

Spec: V&R Table 9 row 3 — "A pre-sales person can be paired to a salesperson
at the service-offering level. The pairing is for visibility, attribution,
and credit-sharing in reporting; the underlying target is held against the
salesperson per service offering."

This replaces the (now-deprecated) single-column `users.pre_sales_pair_user_id`
which couldn't express per-service-offering pairings. The column on `users`
is preserved for backward-compat; see `docstring` there.
"""

from __future__ import annotations

import uuid

from sqlalchemy import Boolean, ForeignKey, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from src.db.base import Base, IdMixin, TenantMixin, TimestampMixin


class SalesPairing(Base, IdMixin, TenantMixin, TimestampMixin):
    """Join table — (salesperson, pre-sales, service-offering) triple.

    Iron Rule 4: every row is org-scoped via TenantMixin. Soft-deactivation
    via `is_active` so historical pairings remain auditable.
    """

    __tablename__ = "sales_pairings"

    sales_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    pre_sales_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    service_offering_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("service_offerings.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default="true",
        default=True,
    )

    __table_args__ = (
        UniqueConstraint(
            "org_id",
            "sales_user_id",
            "service_offering_id",
            name="uq_sales_pairing",
        ),
    )

    def __repr__(self) -> str:  # pragma: no cover — debug only
        return (
            f"<SalesPairing sales={self.sales_user_id} "
            f"presales={self.pre_sales_user_id} so={self.service_offering_id}>"
        )
