"""Email template for the Email Hub."""

from __future__ import annotations

import uuid

from sqlalchemy import Boolean, ForeignKey, String, Text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from src.db.base import Base, IdMixin, SoftDeleteMixin, TenantMixin, TimestampMixin


class EmailTemplate(Base, IdMixin, TenantMixin, TimestampMixin, SoftDeleteMixin):
    __tablename__ = "email_templates"

    name: Mapped[str] = mapped_column(String(255), nullable=False)
    category: Mapped[str] = mapped_column(String(80), nullable=False, server_default="General", default="General")
    subject: Mapped[str] = mapped_column(String(500), nullable=False, server_default="", default="")
    body: Mapped[str] = mapped_column(Text, nullable=False, server_default="", default="")
    is_shared: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true", default=True)
    author_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
