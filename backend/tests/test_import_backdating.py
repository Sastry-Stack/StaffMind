
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from src.schemas.account import AccountCreate
from src.schemas.contact import ContactCreate
from src.schemas.lead import LeadCreate
from src.schemas.opportunity import OpportunityCreate
from src.services.import_mapping_rules import FIELD_CATALOG
from src.services.import_provenance import (
    apply_source_created,
    parse_source_created,
    source_created_from_row,
)

ENTITIES = ("account", "contact", "lead", "opportunity")


@pytest.mark.parametrize("entity", ENTITIES)
def test_every_entity_can_carry_its_source_creation_date(entity: str):
    fields = {f.field: f for f in FIELD_CATALOG[entity]}
    assert "source_created_at" in fields
    spec = fields["source_created_at"]
    assert spec.kind == "date"
    assert not spec.required
    for alias in ("created on", "createdon", "created date"):
        assert alias in spec.aliases, alias


@pytest.mark.parametrize(
    "model", [AccountCreate, ContactCreate, LeadCreate, OpportunityCreate],
)
def test_no_create_schema_accepts_a_creation_date(model):
    forbidden = {"source_created_at", "created_at", "created_on"}
    assert not (forbidden & set(model.model_fields)), model.__name__


def test_it_reads_what_the_two_real_sources_produce():
    assert parse_source_created("2019-04-02T10:00:00Z") == datetime(
        2019, 4, 2, 10, 0, tzinfo=UTC,
    )
    assert parse_source_created("2020-06-01") == datetime(
        2020, 6, 1, tzinfo=UTC,
    )
    assert parse_source_created(datetime(2021, 7, 8, 6, 30)) == datetime(
        2021, 7, 8, 6, 30, tzinfo=UTC,
    )


def test_a_future_date_is_ignored_rather_than_stored():
    tomorrow = (datetime.now(UTC) + timedelta(days=1)).isoformat()
    assert parse_source_created(tomorrow) is None


@pytest.mark.parametrize(
    "bad", ["", "   ", "not a date", "31/08/2026", "8/31/2026", None],
)
def test_an_unusable_value_is_ignored_and_never_raises(bad):
    assert parse_source_created(bad) is None


def test_a_naive_stamp_is_read_as_utc():
    got = parse_source_created("2022-02-02T00:30:00")
    assert got == datetime(2022, 2, 2, 0, 30, tzinfo=UTC)


def test_the_header_lookup_covers_the_spellings_a_sheet_uses():
    for header in ("createdon", "Created On", "created_date", "CREATED"):
        assert source_created_from_row({header: "2021-04-05", "name": "x"}) == (
            datetime(2021, 4, 5, tzinfo=UTC)
        )
    assert source_created_from_row({"name": "x"}) is None


class _Row:
    def __init__(self):
        self.created_at = datetime(2026, 9, 9, 12, 0, tzinfo=UTC)


def test_applying_it_moves_created_at():
    row = _Row()
    apply_source_created(row, parse_source_created("2019-04-02"))
    assert row.created_at == datetime(2019, 4, 2, tzinfo=UTC)


def test_applying_nothing_leaves_the_import_date_alone():
    row = _Row()
    was = row.created_at
    apply_source_created(row, None)
    assert row.created_at == was


def test_the_importer_backdates_through_one_shared_helper():
    import inspect

    from src.services.bulk_import_service import BulkImportService

    src = inspect.getsource(BulkImportService)
    assert src.count("def _backdate(") == 1
    assert src.count("self._backdate(") == 4
