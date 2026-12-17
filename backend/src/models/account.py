
from __future__ import annotations

import enum
import uuid
from datetime import date

from sqlalchemy import Boolean, Date, ForeignKey, Integer, String, Text
from sqlalchemy.dialects.postgresql import ENUM, NUMERIC, UUID
from sqlalchemy.orm import Mapped, mapped_column

from src.db.base import Base, DivisionMixin, IdMixin, SoftDeleteMixin, TenantMixin, TimestampMixin


class RevenueBand(str, enum.Enum):
    UNKNOWN = "unknown"
    UNDER_50M = "under_50m"
    FROM_50M_TO_250M = "from_50m_to_250m"
    FROM_250M_TO_1B = "from_250m_to_1b"
    OVER_1B = "over_1b"


class AccountStatus(str, enum.Enum):
    PROSPECT = "prospect"
    ACTIVE_CUSTOMER = "active_customer"
    INACTIVE = "inactive"
    LOST = "lost"
    DO_NOT_PURSUE = "do_not_pursue"


class Account(Base, IdMixin, TenantMixin, TimestampMixin, SoftDeleteMixin, DivisionMixin):
    __tablename__ = "accounts"

    name: Mapped[str] = mapped_column(String(255), nullable=False)
    normalized_name: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    domain: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)

    source_system: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source_record_id: Mapped[str | None] = mapped_column(String(128), nullable=True)

    revenue_band: Mapped[RevenueBand | None] = mapped_column(
        ENUM(RevenueBand, values_callable=lambda x: [e.value for e in x], name="revenue_band_enum", create_type=True),
        nullable=True,
    )
    country: Mapped[str | None] = mapped_column(String(100), nullable=True)
    region_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("regions.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    industry_type_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("industry_types.id", ondelete="SET NULL"),
        nullable=True,
    )
    employee_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    public_revenue_usd: Mapped[float | None] = mapped_column(
        NUMERIC(18, 2),
        nullable=True,
    )

    parent_account_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("accounts.id", ondelete="SET NULL"),
        nullable=True,
    )
    is_sister_company: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false", default=False
    )

    phone: Mapped[str | None] = mapped_column(String(50), nullable=True)
    website: Mapped[str | None] = mapped_column(String(255), nullable=True)
    ownership: Mapped[str | None] = mapped_column(String(30), nullable=True)
    address_street1: Mapped[str | None] = mapped_column(String(255), nullable=True)
    address_street2: Mapped[str | None] = mapped_column(String(255), nullable=True)
    address_city: Mapped[str | None] = mapped_column(String(120), nullable=True)
    address_state: Mapped[str | None] = mapped_column(String(120), nullable=True)
    address_postal_code: Mapped[str | None] = mapped_column(String(20), nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    primary_contact_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("contacts.id", ondelete="SET NULL"),
        nullable=True,
    )

    account_status: Mapped[AccountStatus] = mapped_column(
        ENUM(AccountStatus, values_callable=lambda x: [e.value for e in x], name="account_status_enum", create_type=True),
        nullable=False,
        server_default=AccountStatus.PROSPECT.value,
        default=AccountStatus.PROSPECT,
    )

    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    agreement_status: Mapped[str | None] = mapped_column(String(20), nullable=True)
    agreement_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    agreement_end_date: Mapped[date | None] = mapped_column(Date, nullable=True)
