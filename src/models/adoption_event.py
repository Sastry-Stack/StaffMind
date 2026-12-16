"""AdoptionEvent — telemetry rows for V&R §3.2 SC #10.

V&R §3.2 SC #10 requires that "Existing Dynamics 365 users prefer the
new tool — adoption telemetry shows daily active use across the team."
This table is the persistent backing store for that telemetry: every
qualifying user action emits one row (login, logout, page view, mutation
success), so DAU / WAU / MAU can be computed deterministically without
relying on volatile Redis state.

Rows are append-only and pruned by a background sweep (out of scope for
this migration). Iron Rule 4 is enforced via TenantMixin — every query
in AdoptionTelemetryService filters by `org_id = actor.org_id`.

`metadata_json` is JSONB so callers can attach lightweight context
(route name, mutation name, HTTP status) without schema churn. It is
NOT used as an analytics index; the dashboard rolls up on `event_type`
and `occurred_at` only.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Index, String, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from src.db.base import Base, IdMixin, TenantMixin


class AdoptionEvent(Base, IdMixin, TenantMixin):
    """One telemetry event from the SPA. Append-only."""

    __tablename__ = "adoption_events"

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    event_type: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        index=True,
    )
    # JSONB so we can stash route name / mutation name / HTTP status
    # without a schema migration each time we want to track a new field.
    # Column attribute is `metadata_json` because SQLAlchemy reserves
    # `metadata` on the declarative Base.
    metadata_json: Mapped[dict[str, Any] | None] = mapped_column(
        "metadata", JSONB, nullable=True
    )

    __table_args__ = (
        # Composite index for the DAU/MAU rollups — the dashboard query
        # filters by (org_id, occurred_at >= since) and DISTINCTs on
        # user_id. Without this index the query falls back to a seq scan
        # once the table grows past ~100k rows.
        Index(
            "ix_adoption_events_org_occurred",
            "org_id",
            "occurred_at",
        ),
    )
