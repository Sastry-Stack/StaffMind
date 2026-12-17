
from __future__ import annotations

import uuid

from pydantic import BaseModel, EmailStr, Field


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in_seconds: int


class SsoStartRequest(BaseModel):

    email: EmailStr = Field(..., max_length=255)


class SsoStartResponse(BaseModel):
    authorize_url: str
    state: str


class RefreshRequest(BaseModel):
    refresh_token: str = Field(..., min_length=20)


class UserMe(BaseModel):
    id: uuid.UUID
    email: EmailStr
    first_name: str
    last_name: str
    role: str
    org_id: uuid.UUID
    region_id: uuid.UUID
    is_restricted_partner: bool
    is_active: bool
    timezone: str | None = None
    is_platform_admin: bool = False
    approval_status: str = "approved"
    requested_role: str | None = None
    division: str = "services"
    enabled_divisions: list[str] = ["services", "staffing"]


class RoleRequestBody(BaseModel):

    requested_role: str | None = None
    note: str | None = None


class UpdateMeRequest(BaseModel):

    timezone: str | None = None
