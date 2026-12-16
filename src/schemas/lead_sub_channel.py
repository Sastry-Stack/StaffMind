"""Lead sub-channel schemas.

Second-level taxonomy for FR-L-06: each row pairs a parent SourceChannel
value (Inbound Marketing, Outbound Marketing, …) with a free-form label
(LinkedIn, Google Ads, Webinar, …). Admin-managed catalog feeding the
Create-Lead combobox; the Lead row still stores the chosen string in
source_sub_channel so the catalog can be ignored entirely if the admin
hasn't seeded it.

Spec: docs/lead-redesign.md §3, FR-L-06.
"""

from __future__ import annotations

import uuid

from pydantic import BaseModel, Field


class LeadSubChannelResponse(BaseModel):
    id: uuid.UUID
    source_channel: str
    label: str
    icon: str | None
    sort_order: int
    is_active: bool


class LeadSubChannelCreate(BaseModel):
    """POST /lead-sub-channels body. The `source_channel` MUST be a value
    that already exists in the SourceChannel enum (or in lead_sources for
    admin-added channels)."""
    source_channel: str = Field(..., min_length=2, max_length=40)
    label: str = Field(..., min_length=1, max_length=100)
    icon: str | None = Field(default=None, max_length=40)
    sort_order: int | None = Field(default=None, ge=0, le=1000)
    is_active: bool = True


class LeadSubChannelUpdate(BaseModel):
    """PATCH body — every field optional. `source_channel` is intentionally
    immutable; if the admin needs to move a sub-channel to a different
    parent, they create a new row + deactivate the old one (preserves
    referential reads for already-tagged leads)."""
    label: str | None = Field(default=None, min_length=1, max_length=100)
    icon: str | None = Field(default=None, max_length=40)
    sort_order: int | None = Field(default=None, ge=0, le=1000)
    is_active: bool | None = None
