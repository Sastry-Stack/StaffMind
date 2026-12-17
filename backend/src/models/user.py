
from __future__ import annotations

import datetime as _dt
import enum
import uuid

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import ENUM, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from src.db.base import Base, IdMixin, SoftDeleteMixin, TenantMixin, TimestampMixin


class ApprovalStatus(str, enum.Enum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


class UserRole(str, enum.Enum):
    SALES_REP = "sales_rep"
    PRE_SALES = "pre_sales"
    MARKETING_LEAD = "marketing_lead"
    SALES_OPS = "sales_ops"
    SALES_MANAGER = "sales_manager"
    EXEC = "exec"
    RESTRICTED_PARTNER = "restricted_partner"
    ORG_ADMIN = "org_admin"
    SUPER_ADMIN = "super_admin"
    DELIVERY_PMO_USER = "delivery_pmo_user"
    DELIVERY_PMO_SYSTEM = "delivery_pmo_system"
    PLATFORM_ADMIN = "platform_admin"
    STAFFING_HEAD = "staffing_head"
    ACCOUNT_MANAGER = "account_manager"
    RECRUITER = "recruiter"


class User(Base, IdMixin, TenantMixin, TimestampMixin, SoftDeleteMixin):
    __tablename__ = "users"

    email: Mapped[str] = mapped_column(String(255), nullable=False)
    entra_object_id: Mapped[str | None] = mapped_column(String(64), nullable=True, unique=True)

    first_name: Mapped[str] = mapped_column(String(100), nullable=False)
    last_name: Mapped[str] = mapped_column(String(100), nullable=False)

    role: Mapped[UserRole] = mapped_column(
        ENUM(UserRole, values_callable=lambda x: [e.value for e in x], name="role_enum", create_type=True),
        nullable=False,
    )

    avatar_url: Mapped[str | None] = mapped_column(String(2048), nullable=True)

    region_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("regions.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )

    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true", default=True)
    is_locked: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false", default=False)
    failed_login_attempts: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default="0",
        default=0,
    )

    mfa_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false", default=False,
    )
    mfa_secret_encrypted: Mapped[str | None] = mapped_column(String(255), nullable=True)
    mfa_enrolled_at: Mapped[_dt.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True,
    )

    is_restricted_partner: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false", default=False
    )

    pre_sales_pair_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    password_hash: Mapped[str | None] = mapped_column(String(255), nullable=True)
    username: Mapped[str | None] = mapped_column(String(64), nullable=True)
    mobile_number: Mapped[str | None] = mapped_column(String(32), nullable=True)
    department: Mapped[str | None] = mapped_column(String(100), nullable=True)
    job_title: Mapped[str | None] = mapped_column(String(100), nullable=True)
    work_location: Mapped[str | None] = mapped_column(String(100), nullable=True)
    timezone: Mapped[str | None] = mapped_column(String(64), nullable=True)

    approval_status: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        server_default="approved",
        default="approved",
    )
    requested_role: Mapped[str | None] = mapped_column(String(32), nullable=True)
    requested_role_note: Mapped[str | None] = mapped_column(Text, nullable=True)

    data_scope: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        server_default="organization",
        default="organization",
    )

    division: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        server_default="services",
        default="services",
    )

    hire_date: Mapped[_dt.date | None] = mapped_column(Date, nullable=True)
    reports_to_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)

    approval_decided_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    approval_decided_at: Mapped[_dt.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True,
    )
    approval_notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (UniqueConstraint("org_id", "email", name="org_email_unique"),)

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}".strip()

    def __repr__(self) -> str:
        return f"<User {self.email}>"


class UserRegion(Base, IdMixin, TenantMixin, TimestampMixin):

    __tablename__ = "user_regions"

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    region_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("regions.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )

    __table_args__ = (
        UniqueConstraint("user_id", "region_id", name="uq_user_regions_user_region"),
        ForeignKeyConstraint(
            ["org_id", "region_id"],
            ["regions.org_id", "regions.id"],
            name="fk_user_regions_region_same_org",
            ondelete="RESTRICT",
        ),
    )

    def __repr__(self) -> str:
        return f"<UserRegion user={self.user_id} region={self.region_id}>"


class PasswordResetToken(Base, IdMixin):
    __tablename__ = "password_reset_tokens"

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    expires_at: Mapped[_dt.datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used_at: Mapped[_dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[_dt.datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default="now()",
    )


class UserAccessLog(Base, IdMixin):
    __tablename__ = "user_access_logs"

    org_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=True,
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    ip: Mapped[str | None] = mapped_column(String(45), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(512), nullable=True)
    success: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    details: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[_dt.datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default="now()",
    )
