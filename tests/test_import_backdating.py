"""An import may backdate a record. Nothing else may.

Org, 2026-09-09: "yes backdate it only for importing data and not for new
creations."

A record that existed for five years in Dynamics is not new today. Stamping
today on it makes lead ageing, "recently created", every date sort and every
staleness rule wrong for the whole imported book — which the org reported as
"for creation date it shows today's date". So the importer reads the source
system's own `Created On` and dates the record from it.

The other half is what this file mostly protects: a record created IN THE APP
is genuinely new, and no form, payload or API route may set its creation date.
That holds today by construction — `source_created_at` is a mapped import field
and appears in no `*Create` schema — and construction is exactly what decays
when somebody adds the field to a form because it was convenient.
"""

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


# ── the field exists on the import path, for every entity ────────────────────


@pytest.mark.parametrize("entity", ENTITIES)
def test_every_entity_can_carry_its_source_creation_date(entity: str):
    """Defined ONCE in `_source_key_fields`, so the four cannot drift on what
    "created" means — the same reason the source key pair lives there."""
    fields = {f.field: f for f in FIELD_CATALOG[entity]}
    assert "source_created_at" in fields
    spec = fields["source_created_at"]
    assert spec.kind == "date"
    assert not spec.required
    # The Dynamics header, and the two other spellings a real export produces.
    for alias in ("created on", "createdon", "created date"):
        assert alias in spec.aliases, alias


# ── and NOWHERE on the create path ───────────────────────────────────────────


@pytest.mark.parametrize(
    "model", [AccountCreate, ContactCreate, LeadCreate, OpportunityCreate],
)
def test_no_create_schema_accepts_a_creation_date(model):
    """The whole "import only" guarantee, in one assertion.

    If `source_created_at` (or a `created_at`) ever appears on a create model,
    an API caller can date a brand-new record to 2019 — and a record that
    claims to be six years old is not a cosmetic problem: it sorts to the
    bottom of every list, it reads as stale to every ageing rule, and there is
    nothing in the audit trail to contradict it, because the row really was
    created with that date.

    Pydantic v2 ignores unknown keys by default rather than raising, so
    inspecting the model's fields is the check that actually bites.
    """
    forbidden = {"source_created_at", "created_at", "created_on"}
    assert not (forbidden & set(model.model_fields)), model.__name__


# ── the parsing rules ────────────────────────────────────────────────────────


def test_it_reads_what_the_two_real_sources_produce():
    # ISO-8601 with Z, from the Dynamics API.
    assert parse_source_created("2019-04-02T10:00:00Z") == datetime(
        2019, 4, 2, 10, 0, tzinfo=UTC,
    )
    # A plain date, from a CSV or an Excel round-trip.
    assert parse_source_created("2020-06-01") == datetime(
        2020, 6, 1, tzinfo=UTC,
    )
    # A real datetime, which is what openpyxl hands back for a formatted cell.
    assert parse_source_created(datetime(2021, 7, 8, 6, 30)) == datetime(
        2021, 7, 8, 6, 30, tzinfo=UTC,
    )


def test_a_future_date_is_ignored_rather_than_stored():
    """A record cannot have been created tomorrow, so that is an export or
    parsing error, not data — and it would pin the row to the top of every
    "newest first" list forever."""
    tomorrow = (datetime.now(UTC) + timedelta(days=1)).isoformat()
    assert parse_source_created(tomorrow) is None


@pytest.mark.parametrize(
    "bad", ["", "   ", "not a date", "31/08/2026", "8/31/2026", None],
)
def test_an_unusable_value_is_ignored_and_never_raises(bad):
    """A record with an unreadable date is still a record worth importing: it
    keeps the import timestamp it would have had anyway. Refusing the row would
    trade a wrong date for no data at all.

    `d/m/yyyy` orderings are deliberately NOT accepted — the importer already
    refuses those for close dates ("silently a century out is worse than a
    refused row") and a creation date is no different.
    """
    assert parse_source_created(bad) is None


def test_a_naive_stamp_is_read_as_utc():
    """Dynamics exports UTC. Guessing a local zone would shift every imported
    date by hours, which is worse than the small chance the export was local."""
    got = parse_source_created("2022-02-02T00:30:00")
    assert got == datetime(2022, 2, 2, 0, 30, tzinfo=UTC)


def test_the_header_lookup_covers_the_spellings_a_sheet_uses():
    for header in ("createdon", "Created On", "created_date", "CREATED"):
        assert source_created_from_row({header: "2021-04-05", "name": "x"}) == (
            datetime(2021, 4, 5, tzinfo=UTC)
        )
    assert source_created_from_row({"name": "x"}) is None


# ── applying it ──────────────────────────────────────────────────────────────


class _Row:
    def __init__(self):
        self.created_at = datetime(2026, 9, 9, 12, 0, tzinfo=UTC)


def test_applying_it_moves_created_at():
    row = _Row()
    apply_source_created(row, parse_source_created("2019-04-02"))
    assert row.created_at == datetime(2019, 4, 2, tzinfo=UTC)


def test_applying_nothing_leaves_the_import_date_alone():
    """The no-op has to be a no-op: `None` means "nobody told us", and
    blanking `created_at` would leave a row with no creation date at all."""
    row = _Row()
    was = row.created_at
    apply_source_created(row, None)
    assert row.created_at == was


def test_the_importer_backdates_through_one_shared_helper():
    """Four committers, one rule.

    A per-entity copy is how "the accounts import backdates but the contacts
    import does not" happens, and nobody notices until a date sort looks odd
    on one page.
    """
    import inspect

    from src.services.bulk_import_service import BulkImportService

    src = inspect.getsource(BulkImportService)
    assert src.count("def _backdate(") == 1
    # Called by each of the four committers.
    assert src.count("self._backdate(") == 4
