"""TodayLayout — a user's personalized Today board: which widgets they keep,
and in what order. The widget catalog itself lives server-side in
TodayLayoutService (the source of truth), so a saved layout stores only keys +
visibility + order, never widget definitions.

ONE ROW PER USER PER DIVISION (2026-12-01), not per user.

Services Today and Talent Solutions Today are different dashboards with
disjoint widget keys. An `org_admin` uses BOTH — they switch divisions — and
with a single row per user their two boards shared one layout: every key from
the other side reconciled away on read, so arranging one quietly reset the
other. The division belongs in the key for the same reason it is in every other
Staffing table: these are two partitions of the business, not two views of one.

It carries `DivisionMixin`, so `db/division_scope.py` filters reads and stamps
writes exactly as it does for accounts and requirements — nothing here has to
remember.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import ForeignKey, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from src.db.base import Base, DivisionMixin, IdMixin, TenantMixin, TimestampMixin


class TodayLayout(Base, IdMixin, TenantMixin, DivisionMixin, TimestampMixin):
    __tablename__ = "today_layouts"

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    # Ordered list of {"key": str, "visible": bool}. Order = render order.
    widgets: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, default=list)

    __table_args__ = (
        UniqueConstraint("org_id", "user_id", "division", name="uq_today_layout_division"),
    )
