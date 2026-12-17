
from __future__ import annotations

import enum
import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import CHAR, Boolean, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.dialects.postgresql import ENUM, JSONB, NUMERIC, UUID
from sqlalchemy.orm import Mapped, mapped_column

from src.db.base import Base, DivisionMixin, IdMixin, SoftDeleteMixin, TenantMixin, TimestampMixin


class SourceChannel(str, enum.Enum):
    INBOUND_MARKETING = "inbound_marketing"
    OUTBOUND_MARKETING = "outbound_marketing"
    SISTER_COMPANY_REFERRAL = "sister_company_referral"
    SALESPERSON_CONTACTS = "salesperson_contacts"
    PARTNER_REFERRAL = "partner_referral"
    INTERNAL_REFERRAL = "internal_referral"
    ACCOUNT_FARMING = "account_farming"
    RFP_RFI_INBOUND = "rfp_rfi_inbound"


class LeadStatus(str, enum.Enum):
    NEW = "new"
    ATTEMPTING_CONTACT = "attempting_contact"
    ENGAGED = "engaged"
    QUALIFIED = "qualified"
    CONVERTED = "converted"
    DISQUALIFIED = "disqualified"


class MqlStatus(str, enum.Enum):
    PENDING = "pending"
    AGENT_RECOMMENDED = "agent_recommended"
    APPROVED = "approved"
    REJECTED = "rejected"
    NOT_APPLICABLE = "not_applicable"


class SqlStatus(str, enum.Enum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


class Lead(Base, IdMixin, TenantMixin, TimestampMixin, SoftDeleteMixin, DivisionMixin):
    __tablename__ = "leads"

    subject: Mapped[str] = mapped_column(String(500), nullable=False)
    account_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="SET NULL"), nullable=True
    )
    primary_contact_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("contacts.id", ondelete="SET NULL"), nullable=True
    )

    source_channel: Mapped[str | None] = mapped_column(String(40), nullable=True)
    source_sub_channel: Mapped[str | None] = mapped_column(String(100), nullable=True)

    status: Mapped[LeadStatus] = mapped_column(
        ENUM(LeadStatus, values_callable=lambda x: [e.value for e in x], name="lead_status_enum", create_type=True),
        nullable=False,
        server_default=LeadStatus.NEW.value,
        default=LeadStatus.NEW,
    )

    mql_status: Mapped[MqlStatus] = mapped_column(
        ENUM(MqlStatus, values_callable=lambda x: [e.value for e in x], name="mql_status_enum", create_type=True),
        nullable=False,
        server_default=MqlStatus.PENDING.value,
        default=MqlStatus.PENDING,
    )
    mql_score: Mapped[float | None] = mapped_column(NUMERIC(5, 2), nullable=True)
    mql_scored_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    mql_approved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    mql_approved_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    sql_status: Mapped[SqlStatus] = mapped_column(
        ENUM(SqlStatus, values_callable=lambda x: [e.value for e in x], name="sql_status_enum", create_type=True),
        nullable=False,
        server_default=SqlStatus.PENDING.value,
        default=SqlStatus.PENDING,
    )
    sql_approved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    sql_approved_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    has_promise: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false", default=False)

    first_contact_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    region_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("regions.id", ondelete="RESTRICT"), nullable=True
    )

    converted_opportunity_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    close_without_conversion_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    admin_removed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    admin_removed_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )

    source_system: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source_record_id: Mapped[str | None] = mapped_column(String(128), nullable=True)

    estimated_value: Mapped[Decimal | None] = mapped_column(NUMERIC(18, 2), nullable=True)
    currency: Mapped[str | None] = mapped_column(CHAR(3), nullable=True)

    capture_duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)

    bant_state: Mapped[dict | None] = mapped_column(JSONB, nullable=True)

    contact_first_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    contact_last_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    contact_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    contact_phone: Mapped[str | None] = mapped_column(String(50), nullable=True)
    contact_title: Mapped[str | None] = mapped_column(String(150), nullable=True)
    company_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    company_website: Mapped[str | None] = mapped_column(String(255), nullable=True)
    company_industry_type_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("industry_types.id", ondelete="SET NULL"), nullable=True
    )
    company_employee_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    company_city: Mapped[str | None] = mapped_column(String(120), nullable=True)
    company_country: Mapped[str | None] = mapped_column(String(2), nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)

    staffing_type: Mapped[str | None] = mapped_column(String(30), nullable=True)
    hiring_manager_contact_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("contacts.id", ondelete="SET NULL"), nullable=True
    )
    lead_origin: Mapped[str | None] = mapped_column(String(30), nullable=True)
    lead_start: Mapped[str | None] = mapped_column(String(20), nullable=True)
    estimated_positions: Mapped[int | None] = mapped_column(Integer, nullable=True)
    est_bill_rate: Mapped[Decimal | None] = mapped_column(NUMERIC(12, 2), nullable=True)
    est_pay_rate: Mapped[Decimal | None] = mapped_column(NUMERIC(12, 2), nullable=True)
    est_salary: Mapped[Decimal | None] = mapped_column(NUMERIC(14, 2), nullable=True)
    est_fee_pct: Mapped[Decimal | None] = mapped_column(NUMERIC(5, 2), nullable=True)
    est_project_value: Mapped[Decimal | None] = mapped_column(NUMERIC(14, 2), nullable=True)
    est_project_cost: Mapped[Decimal | None] = mapped_column(NUMERIC(14, 2), nullable=True)
