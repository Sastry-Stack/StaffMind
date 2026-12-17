
from __future__ import annotations

import uuid
from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from src.models.saved_view import SAVED_VIEW_ENTITIES

MAX_FACETS = 40
MAX_FACET_KEY = 64
MAX_FACET_VALUE = 512
MAX_COLUMNS = 100
MAX_COLUMN_KEY = 64
MAX_QUERY = 200


class SavedViewPayload(BaseModel):

    model_config = ConfigDict(extra="forbid")

    q: str = Field(default="", max_length=MAX_QUERY)
    sort: str = Field(default="", max_length=MAX_FACET_KEY)
    order: Literal["asc", "desc"] = "desc"
    date_preset: str = Field(default="any", max_length=32)
    date_from: date | None = None
    date_to: date | None = None
    facets: dict[str, str] = Field(default_factory=dict)
    attention_active: bool = False
    hidden_columns: list[str] = Field(default_factory=list)
    column_order: list[str] = Field(default_factory=list)

    @field_validator("facets")
    @classmethod
    def _bound_facets(cls, v: dict[str, str]) -> dict[str, str]:
        if len(v) > MAX_FACETS:
            raise ValueError(f"a view cannot hold more than {MAX_FACETS} filters")
        for key, val in v.items():
            if len(key) > MAX_FACET_KEY:
                raise ValueError(f"filter name too long: {key[:20]}…")
            if len(val or "") > MAX_FACET_VALUE:
                raise ValueError(f"filter value too long for {key}")
        return v

    @field_validator("hidden_columns", "column_order")
    @classmethod
    def _bound_columns(cls, v: list[str]) -> list[str]:
        if len(v) > MAX_COLUMNS:
            raise ValueError(f"a view cannot list more than {MAX_COLUMNS} columns")
        for key in v:
            if len(key) > MAX_COLUMN_KEY:
                raise ValueError(f"column name too long: {key[:20]}…")
        return v


def _validate_entity(v: str) -> str:
    e = (v or "").strip().lower()
    if e not in SAVED_VIEW_ENTITIES:
        raise ValueError(
            f"{v!r} has no saved views. Expected one of: "
            f"{', '.join(sorted(SAVED_VIEW_ENTITIES))}."
        )
    return e


class SavedViewCreate(BaseModel):
    entity: str
    name: str = Field(..., min_length=1, max_length=120)
    payload: SavedViewPayload
    is_default: bool = False

    @field_validator("entity")
    @classmethod
    def _entity(cls, v: str) -> str:
        return _validate_entity(v)

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        name = (v or "").strip()
        if not name:
            raise ValueError("Give the view a name.")
        return name


class SavedViewUpdate(BaseModel):

    name: str | None = Field(default=None, min_length=1, max_length=120)
    payload: SavedViewPayload | None = None
    is_default: bool | None = None

    @field_validator("name")
    @classmethod
    def _name(cls, v: str | None) -> str | None:
        if v is None:
            return None
        name = v.strip()
        if not name:
            raise ValueError("Give the view a name.")
        return name


class SavedViewRead(BaseModel):
    id: uuid.UUID
    entity: str
    name: str
    payload: dict[str, Any]
    is_default: bool
    created_at: str | None = None
    updated_at: str | None = None
