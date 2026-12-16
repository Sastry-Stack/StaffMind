"""Sister companies + restricted partners. Spec: §03.7."""

from __future__ import annotations

import uuid

from sqlalchemy import ARRAY, Boolean, ForeignKey, String
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from src.db.base import Base, IdMixin, TenantMixin, TimestampMixin


class SisterCompany(Base, IdMixin, TenantMixin, TimestampMixin):
    __tablename__ = "sister_companies"

    name: Mapped[str] = mapped_column(String(255), nullable=False)
    account_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="SET NULL"), nullable=True
    )
    default_attribution_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true", default=True)


class RestrictedPartner(Base, IdMixin, TenantMixin, TimestampMixin):
    """App-Stack pattern. Most-restrictive-wins overlay on RBAC."""

    __tablename__ = "restricted_partners"

    name: Mapped[str] = mapped_column(String(255), nullable=False)
    sister_company_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("sister_companies.id", ondelete="SET NULL"), nullable=True
    )
    allowed_account_ids: Mapped[list[uuid.UUID] | None] = mapped_column(
        ARRAY(UUID(as_uuid=True)), nullable=True
    )
    allowed_user_ids: Mapped[list[uuid.UUID] | None] = mapped_column(
        ARRAY(UUID(as_uuid=True)), nullable=True
    )
