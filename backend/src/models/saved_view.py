
from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import Boolean, ForeignKey, Index, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from src.db.base import Base, IdMixin, TenantMixin, TimestampMixin

SAVED_VIEW_ENTITIES = frozenset({
    "opportunities",
    "leads",
    "accounts",
    "contacts",
    "staffing_accounts",
    "staffing_contacts",
    "staffing_leads",
    "staffing_requirements",
})


class SavedView(Base, IdMixin, TenantMixin, TimestampMixin):
    __tablename__ = "saved_views"

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    entity: Mapped[str] = mapped_column(String(32), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    is_default: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false",
    )
    visibility: Mapped[str] = mapped_column(
        String(16), nullable=False, default="private", server_default="private",
    )

    __table_args__ = (
        UniqueConstraint(
            "org_id", "user_id", "entity", "name", name="uq_saved_view_name",
        ),
        Index("ix_saved_views_owner_entity", "org_id", "user_id", "entity"),
    )


SAVED_VIEW_VISIBILITIES = frozenset({"private", "org", "users"})


class SavedViewShare(Base, IdMixin, TenantMixin, TimestampMixin):

    __tablename__ = "saved_view_shares"

    view_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("saved_views.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    shared_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    __table_args__ = (
        UniqueConstraint("view_id", "user_id", name="uq_saved_view_share"),
        Index("ix_saved_view_shares_recipient", "org_id", "user_id"),
    )


class SavedViewRecipientPref(Base, IdMixin, TenantMixin, TimestampMixin):

    __tablename__ = "saved_view_recipient_prefs"

    view_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("saved_views.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    is_default: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false",
    )
    is_hidden: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false",
    )

    __table_args__ = (
        UniqueConstraint("view_id", "user_id", name="uq_saved_view_pref"),
        Index("ix_svrp_user", "org_id", "user_id"),
    )
