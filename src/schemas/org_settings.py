"""Org-settings HTTP schemas. Spec: NFR-11 configurable + §05.18."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field, StrictBool

from src.core.config import get_settings


class OrgSettingsRead(BaseModel):
    dedup_auto_merge_threshold: float
    dedup_suggest_threshold: float
    down_size_approval_threshold: float
    fiscal_year_start_month: int
    research_enabled: bool
    person_research_enabled: bool
    research_budget_usd_month: float
    research_subject_cap_usd_month: float
    #: The switch AS IT APPLIES TO THIS REQUEST: `research_enabled` and the
    #: caller's division is one research is open to (core/division.py). The
    #: screens read this; Settings edits `research_enabled`.
    research_available: bool = False


class OrgSettingsUpdate(BaseModel):
    """All fields optional — patch-style. Each setting validated server-side
    against its registered min/max bounds."""

    dedup_auto_merge_threshold: float | None = Field(default=None, ge=0.5, le=1.0)
    dedup_suggest_threshold: float | None = Field(default=None, ge=0.3, le=0.95)
    down_size_approval_threshold: float | None = Field(default=None, ge=0.0, le=100.0)
    fiscal_year_start_month: int | None = Field(default=None, ge=1, le=12)
    # StrictBool: bool("false") is True — a switch is never coerced from a string.
    research_enabled: StrictBool | None = None
    person_research_enabled: StrictBool | None = None
    research_budget_usd_month: float | None = Field(
        default=None, ge=0.0, le=get_settings().RESEARCH_BUDGET_CEILING_USD
    )
    research_subject_cap_usd_month: float | None = Field(default=None, ge=0.0, le=100.0)


class OrgSettingsSchemaItem(BaseModel):
    key: str
    default: Any
    min: Any
    max: Any
    type: str
    description: str


class OrgSettingsSchemaResponse(BaseModel):
    items: list[OrgSettingsSchemaItem]
