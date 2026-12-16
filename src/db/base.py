"""SQLAlchemy declarative Base + reusable mixins.

Spec: docs/03-data-model.md §3.0 (Conventions).
Iron Rule 4: every business-data table inherits TenantMixin and has explicit org_id filter.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, MetaData, String, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

# Naming convention — for consistent constraint/index names in migrations
metadata = MetaData(
    naming_convention={
        "ix": "ix_%(table_name)s_%(column_0_N_name)s",
        "uq": "uq_%(table_name)s_%(column_0_N_name)s",
        "ck": "ck_%(table_name)s_%(constraint_name)s",
        "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
        "pk": "pk_%(table_name)s",
    }
)


class Base(DeclarativeBase):
    metadata = metadata


# ---- Mixins (per docs/03-data-model.md §3.0) ----


class IdMixin:
    """UUID primary key — Clause 4 canonical identifier."""

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=func.uuid_generate_v4(),
    )


class TenantMixin:
    """Iron Rule 4: org_id NOT NULL, indexed, required on every query."""

    org_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


class SoftDeleteMixin:
    is_deleted: Mapped[bool] = mapped_column(
        nullable=False,
        server_default="false",
        default=False,
    )
    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    deleted_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )


class DivisionMixin:
    """The business division a row belongs to — Services or Staffing.

    A HARD PARTITION inside the tenant (see `src/core/division.py`). Every ORM
    read made on behalf of a signed-in user is filtered to that user's division
    by `src/db/division_scope.py`, and a new row is stamped with it at flush —
    so no service has to remember to do either, the same way no service can
    forget the division of a record it could never have loaded.

    Server default 'services': every row that existed before divisions is a
    Services row, which is what it was.
    """

    division: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        server_default="services",
    )
