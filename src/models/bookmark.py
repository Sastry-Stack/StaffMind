"""Bookmark — a user's pinned records for quick access from the top nav.

Per-user, tenant-scoped. Stores a denormalized `label` so the nav menu renders
without N+1 joins across four entity tables; the label is refreshed on
re-bookmark. A stale bookmark (its record later deleted) simply 404s on click —
the UI handles that, and there's no dangling FK since entity_id is untyped.
"""

from __future__ import annotations

import uuid

from sqlalchemy import ForeignKey, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from src.db.base import Base, IdMixin, TenantMixin, TimestampMixin

# The record kinds a user may bookmark. Kept as a plain str set (not a DB enum)
# so adding a kind later is a code change, not a migration.
BOOKMARKABLE_TYPES = frozenset({"account", "contact", "lead", "opportunity"})


class Bookmark(Base, IdMixin, TenantMixin, TimestampMixin):
    __tablename__ = "bookmarks"

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    entity_type: Mapped[str] = mapped_column(String(20), nullable=False)
    entity_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    # Denormalized display name captured at bookmark time (refreshed on re-add).
    label: Mapped[str] = mapped_column(String(255), nullable=False)

    __table_args__ = (
        # One bookmark per (user, record). Re-bookmarking updates the label.
        UniqueConstraint(
            "org_id", "user_id", "entity_type", "entity_id", name="uq_bookmark",
        ),
    )
