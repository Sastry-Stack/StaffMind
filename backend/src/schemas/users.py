
from __future__ import annotations

import re
import uuid
from datetime import date

from pydantic import BaseModel, EmailStr, Field, field_validator, model_validator


def _normalize_email(email: str) -> str:
    normalized = (email or "").strip().lower()
    if "@" not in normalized:
        raise ValueError("Email must contain '@'.")
    local, _, domain = normalized.partition("@")
    if not local or not domain or "." not in domain:
        raise ValueError("Email must be a valid address.")
    return normalized


_PASSWORD_MIN_LEN = 12
_PASSWORD_RULE = re.compile(
    rf"""^(?=.*[A-Za-z])(?=.*\d)(?=.*[!@#$%^&*()_+\-=\[\]{{}};:'\",.<>/?\\|`~]).{{{_PASSWORD_MIN_LEN},}}$"""
)


def _validate_password_strength(pw: str) -> str:
    if not _PASSWORD_RULE.match(pw):
        raise ValueError(
            f"Password must be at least {_PASSWORD_MIN_LEN} characters and include "
            "at least one letter, one digit, and one special character."
        )
    return pw


class UserDirectoryItem(BaseModel):
    id: uuid.UUID
    email: EmailStr
    first_name: str
    last_name: str
    full_name: str
    role: str
    region_id: uuid.UUID
    is_active: bool
    approval_status: str = "approved"
    data_scope: str = "organization"
    access_region_count: int = 0
    division: str = "services"
    hire_date: date | None = None
    reports_to_user_id: uuid.UUID | None = None


class UserDetail(BaseModel):

    id: uuid.UUID
    email: EmailStr
    first_name: str
    last_name: str
    full_name: str
    role: str
    region_id: uuid.UUID
    is_active: bool
    is_locked: bool
    is_restricted_partner: bool
    username: str | None = None
    mobile_number: str | None = None
    department: str | None = None
    job_title: str | None = None
    work_location: str | None = None
    approval_status: str = "approved"
    approval_notes: str | None = None
    requested_role: str | None = None
    requested_role_note: str | None = None
    data_scope: str = "organization"
    access_region_ids: list[uuid.UUID] = Field(default_factory=list)
    division: str = "services"
    hire_date: date | None = None
    reports_to_user_id: uuid.UUID | None = None


class UserCreate(BaseModel):
    email: EmailStr
    first_name: str = Field(min_length=1, max_length=100)
    last_name: str = Field(min_length=1, max_length=100)
    role: str = Field(
        description=(
            "One of the UserRole enum values: sales_rep, pre_sales, "
            "marketing_lead, sales_ops, sales_manager, exec, "
            "restricted_partner, org_admin, super_admin, "
            "delivery_pmo_user, delivery_pmo_system."
        ),
    )
    region_id: uuid.UUID
    is_restricted_partner: bool = False
    data_scope: str = "organization"
    access_region_ids: list[uuid.UUID] = Field(default_factory=list)
    division: str = "services"
    hire_date: date | None = None
    reports_to_user_id: uuid.UUID | None = None
    username: str | None = Field(
        default=None, min_length=3, max_length=64, pattern=r"^[a-zA-Z0-9._\-]+$",
    )
    mobile_number: str | None = Field(default=None, max_length=32)
    department: str | None = Field(default=None, max_length=100)
    job_title: str | None = Field(default=None, max_length=100)
    work_location: str | None = Field(default=None, max_length=100)
    password: str | None = Field(default=None)
    confirm_password: str | None = Field(default=None)

    @field_validator("password")
    @classmethod
    def _password_strong(cls, v: str | None) -> str | None:
        return _validate_password_strength(v) if v else v

    @model_validator(mode="after")
    def _confirm_matches(self) -> UserCreate:
        if (self.password or self.confirm_password) and self.password != self.confirm_password:
            raise ValueError("Passwords do not match.")
        return self


class UserUpdate(BaseModel):

    first_name: str | None = Field(default=None, min_length=1, max_length=100)
    last_name: str | None = Field(default=None, min_length=1, max_length=100)
    email: EmailStr | None = None
    role: str | None = None
    region_id: uuid.UUID | None = None
    is_active: bool | None = None
    is_locked: bool | None = None
    is_restricted_partner: bool | None = None
    data_scope: str | None = None
    access_region_ids: list[uuid.UUID] | None = None
    division: str | None = None
    hire_date: date | None = None
    reports_to_user_id: uuid.UUID | None = None
    mobile_number: str | None = None
    department: str | None = None
    job_title: str | None = None
    work_location: str | None = None
    password: str | None = Field(default=None)
    confirm_password: str | None = Field(default=None)

    @field_validator("password")
    @classmethod
    def _password_strong(cls, v: str | None) -> str | None:
        return _validate_password_strength(v) if v else v

    @model_validator(mode="after")
    def _confirm_matches(self) -> UserUpdate:
        if (self.password or self.confirm_password) and self.password != self.confirm_password:
            raise ValueError("Passwords do not match.")
        return self


class UserRegister(BaseModel):
    full_name: str = Field(min_length=1, max_length=200)
    email: EmailStr
    username: str = Field(min_length=3, max_length=64, pattern=r"^[a-zA-Z0-9._\-]+$")
    password: str
    confirm_password: str
    mobile_number: str | None = Field(default=None, max_length=32)
    department: str | None = Field(default=None, max_length=100)
    job_title: str | None = Field(default=None, max_length=100)
    requested_role: str = Field(
        default="sales_rep",
        description="Role the user is requesting. Server downgrades super_admin / delivery_pmo_system to sales_rep.",
    )
    work_location: str | None = Field(default=None, max_length=100)

    @field_validator("email")
    @classmethod
    def _email_domain(cls, v: str) -> str:
        return _normalize_email(v)

    @field_validator("password")
    @classmethod
    def _password_strong(cls, v: str) -> str:
        return _validate_password_strength(v)

    def confirm_matches(self) -> bool:
        return self.password == self.confirm_password


class ForgotPasswordRequest(BaseModel):
    email: EmailStr

    @field_validator("email")
    @classmethod
    def _email_domain(cls, v: str) -> str:
        return _normalize_email(v)


class ResetPasswordRequest(BaseModel):
    token: str = Field(min_length=20, max_length=128)
    new_password: str
    confirm_password: str

    @field_validator("new_password")
    @classmethod
    def _password_strong(cls, v: str) -> str:
        return _validate_password_strength(v)

    def confirm_matches(self) -> bool:
        return self.new_password == self.confirm_password


class UserApprovalDecision(BaseModel):
    notes: str | None = Field(default=None, max_length=2000)
    role: str | None = Field(
        default=None,
        description="Override the registrant's requested_role. Optional.",
    )
    region_id: uuid.UUID | None = Field(
        default=None,
        description="Assign or override region. Optional.",
    )


class RegistrationResponse(BaseModel):
    id: uuid.UUID
    email: EmailStr
    approval_status: str
    message: str
