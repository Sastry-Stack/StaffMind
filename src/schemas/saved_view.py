"""Saved-view request/response shapes, and the payload contract.

The payload is the whole point of this file. `saved_views.payload` is JSONB, and
a JSONB column that accepts whatever the client sends is a dumping ground: one
user pasting a large object makes a shared table slow for everyone, and the
server loses any ability to evolve the shape because it never knew what was in
there. So the payload is a CLOSED model — known keys, bounded sizes, unknown keys
refused rather than stored.

The field set mirrors `GridFilterState` in
frontend/src/components/enterprise/EntityGrid.tsx plus the two column-layout
lists the grid keeps in localStorage. That is deliberate: the grid already routes
every filter through ONE shape which both `fetchPage` and `exportParams` consume,
so a view built from it inherits list/export parity instead of needing its own
mapping.

Deliberately NOT in the payload:
  * page      — a view always opens on page 1; saving page 3 would restore a
                position whose rows have since moved.
  * zoom      — display density is a per-device preference (a laptop and a
                4K monitor want different answers), not part of "what am I
                looking at".
  * externalFacets — the parent page's, and transient by design: those are
                drill-through values from a link, which must keep winning over
                any view (see EntityGrid's merge order).
"""

from __future__ import annotations

import uuid
from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from src.models.saved_view import SAVED_VIEW_ENTITIES

#: Bounds. Generous for any real view, small enough that no single row can make
#: the table expensive. A grid has ~10 facets and ~25 columns today, so these are
#: roughly 4x headroom rather than arbitrary round numbers.
MAX_FACETS = 40
MAX_FACET_KEY = 64
MAX_FACET_VALUE = 512
MAX_COLUMNS = 100
MAX_COLUMN_KEY = 64
MAX_QUERY = 200


class SavedViewPayload(BaseModel):
    """What a view restores. Closed: an unknown key is a 422, not a silent store."""

    model_config = ConfigDict(extra="forbid")

    q: str = Field(default="", max_length=MAX_QUERY)
    sort: str = Field(default="", max_length=MAX_FACET_KEY)
    order: Literal["asc", "desc"] = "desc"
    #: The date filter is saved as its PRESET, and re-resolved on apply, so a
    #: rolling window stays rolling. Saving only the resolved dates would freeze
    #: "Last 30 days" into whatever 30 days it meant on the day it was saved —
    #: a view that silently stops answering the question it was named for.
    #: `date_from`/`date_to` therefore only carry meaning when preset ==
    #: 'custom'; for any other preset the client re-derives them via
    #: `rangeForPreset`.
    date_preset: str = Field(default="any", max_length=32)
    date_from: date | None = None
    date_to: date | None = None
    #: facet key → selected value. The value is a comma-joined list for
    #: multi-select facets, exactly as the grid holds it — see FacetFilter's
    #: "one value convention (a comma-joined string; '' = no filter)".
    facets: dict[str, str] = Field(default_factory=dict)
    attention_active: bool = False
    #: Column keys the user has hidden, and their preferred order. Stored as
    #: given; the grid drops keys it no longer knows on apply, so a view saved
    #: before a column was removed degrades to a working layout instead of a
    #: blank grid.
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
    #: Trimmed, and required to be non-blank after trimming — a view called " "
    #: is unpickable from a menu.
    name: str = Field(..., min_length=1, max_length=120)
    payload: SavedViewPayload
    #: Save-and-make-default in one call, so the UI does not need two requests
    #: for what the user experiences as one action.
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
    """Partial. Every field optional so rename, re-save and set-default are the
    same endpoint rather than three near-identical ones."""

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
