"""The saved-view payload is a CLOSED shape, not a JSON dumping ground.

`saved_views.payload` is JSONB in a table shared by every user in the org. A
column that stores whatever the client sends has two costs that only show up
later: one user pasting a large object makes the table slow for everyone, and the
server can never evolve the shape because it never knew what was in there.

So the model forbids unknown keys and bounds every collection. These tests pin
that, and pin the deliberate OMISSIONS — page, zoom and externalFacets are absent
on purpose, and someone adding them later should have to read why.
"""

from __future__ import annotations

from datetime import date

import pytest
from pydantic import ValidationError

from src.schemas.saved_view import (
    MAX_COLUMNS,
    MAX_FACETS,
    SavedViewCreate,
    SavedViewPayload,
)


class TestPayloadShape:
    def test_an_empty_payload_is_valid(self) -> None:
        """A view of "everything, default sort" is a legitimate thing to save."""
        p = SavedViewPayload()
        assert p.q == ""
        assert p.facets == {}
        assert p.attention_active is False

    def test_it_carries_the_whole_grid_filter_state(self) -> None:
        p = SavedViewPayload(
            q="acme",
            sort="expected_close_date",
            order="asc",
            date_preset="custom",
            date_from=date(2026, 1, 1),
            date_to=date(2026, 3, 31),
            facets={"stage": "developing,proposing", "region_id": "abc"},
            attention_active=True,
            hidden_columns=["heat"],
            column_order=["name", "stage"],
        )
        assert p.facets["stage"] == "developing,proposing"
        assert p.order == "asc"

    def test_an_unknown_key_is_refused_not_stored(self) -> None:
        """The whole point of validating: a client cannot smuggle extra fields
        into a shared table."""
        with pytest.raises(ValidationError):
            SavedViewPayload(**{"q": "x", "surprise": {"deeply": "nested"}})

    def test_a_bad_sort_direction_is_refused(self) -> None:
        with pytest.raises(ValidationError):
            SavedViewPayload(**{"order": "sideways"})


class TestDeliberateOmissions:
    """These are absent by design. If a future change adds one, this test should
    be the thing that makes its author explain why."""

    @pytest.mark.parametrize("field", ["page", "zoom", "fullscreen", "externalFacets"])
    def test_transient_and_per_device_state_is_not_saved(self, field: str) -> None:
        assert field not in SavedViewPayload.model_fields
        with pytest.raises(ValidationError):
            SavedViewPayload(**{field: 1})


class TestRollingDateWindows:
    def test_the_preset_is_saved_not_just_the_dates(self) -> None:
        """A rolling window has to stay rolling. If a view stored only the
        resolved dates, "Last 30 days" saved in January would still mean January
        in March — a view that quietly stops answering its own question."""
        assert "date_preset" in SavedViewPayload.model_fields
        p = SavedViewPayload(date_preset="last_30_days")
        assert p.date_preset == "last_30_days"
        # No literal dates needed: the client re-resolves them on apply.
        assert p.date_from is None and p.date_to is None

    def test_a_custom_range_keeps_its_literal_dates(self) -> None:
        p = SavedViewPayload(
            date_preset="custom", date_from=date(2026, 1, 1), date_to=date(2026, 3, 31),
        )
        assert p.date_from == date(2026, 1, 1)

    def test_no_date_filter_is_the_default(self) -> None:
        assert SavedViewPayload().date_preset == "any"


class TestBounds:
    def test_too_many_facets_is_refused(self) -> None:
        with pytest.raises(ValidationError, match="filters"):
            SavedViewPayload(facets={f"f{i}": "v" for i in range(MAX_FACETS + 1)})

    def test_too_many_columns_is_refused(self) -> None:
        with pytest.raises(ValidationError, match="columns"):
            SavedViewPayload(hidden_columns=[f"c{i}" for i in range(MAX_COLUMNS + 1)])

    def test_an_oversized_facet_value_is_refused(self) -> None:
        with pytest.raises(ValidationError, match="too long"):
            SavedViewPayload(facets={"stage": "x" * 5000})

    def test_a_realistic_view_fits_comfortably(self) -> None:
        """The bounds must not bite a real view — a grid has ~10 facets and ~25
        columns, so this is the shape they have to allow."""
        SavedViewPayload(
            facets={f"f{i}": "a,b,c" for i in range(10)},
            hidden_columns=[f"c{i}" for i in range(25)],
            column_order=[f"c{i}" for i in range(25)],
        )


class TestCreateRequest:
    def test_the_entity_must_be_a_known_grid(self) -> None:
        with pytest.raises(ValidationError, match="saved views"):
            SavedViewCreate(entity="nonsense", name="X", payload=SavedViewPayload())

    def test_the_entity_is_normalised(self) -> None:
        body = SavedViewCreate(
            entity="  Opportunities ", name="X", payload=SavedViewPayload()
        )
        assert body.entity == "opportunities"

    def test_a_blank_name_is_refused(self) -> None:
        """A view called " " cannot be picked out of a menu."""
        for bad in ["", "   ", "\t"]:
            with pytest.raises(ValidationError):
                SavedViewCreate(entity="leads", name=bad, payload=SavedViewPayload())

    def test_the_name_is_trimmed(self) -> None:
        body = SavedViewCreate(
            entity="leads", name="  My commit review  ", payload=SavedViewPayload()
        )
        assert body.name == "My commit review"

    def test_a_date_survives_the_round_trip_to_jsonb(self) -> None:
        """The router dumps with mode="json" because a date object cannot land in
        JSONB. If that changed, saving a date-ranged view would 500."""
        body = SavedViewCreate(
            entity="leads", name="Q1",
            payload=SavedViewPayload(date_from=date(2026, 1, 1)),
        )
        dumped = body.payload.model_dump(mode="json")
        assert dumped["date_from"] == "2026-01-01"
        assert isinstance(dumped["date_from"], str)
