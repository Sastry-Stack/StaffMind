"""The blank import template, for all four entities.

A template has exactly one job: produce a file whose columns the importer
recognises. If a header it emits does not map back to the field it came from,
the template is worse than nothing — it teaches a spelling the product then
rejects, and the person reasonably blames the import rather than the template.

So the load-bearing test here is the ROUND TRIP: run every generated header
back through `suggest_mapping` and require it to land on its own field, with
no guessing. It is also what pins the choice of `field` over `label` — labels
cannot pass it, because `normalise_header` folds "Owner (email)" and
"Owner (name)" both to "owner".
"""

from __future__ import annotations

import pytest

from src.models.bulk_import import JOB_ENTITY_TYPES
from src.services.import_mapping_rules import (
    FIELD_CATALOG,
    required_fields,
    suggest_mapping,
    template_headers,
)

ENTITIES = tuple(JOB_ENTITY_TYPES)


@pytest.mark.parametrize("entity", ENTITIES)
def test_every_template_header_maps_back_to_its_own_field(entity: str) -> None:
    """Download, fill, upload — every column lands where it came from."""
    headers = list(template_headers(entity))
    assert headers, f"{entity} offers no template columns at all"

    by_header = {s.header: s for s in suggest_mapping(headers, entity)}

    for h in headers:
        s = by_header.get(h)
        assert s is not None, f"{entity}: the mapper ignored its own header {h!r}"
        assert s.field == h, (
            f"{entity}: template column {h!r} mapped to {s.field!r}. A template "
            f"must not ship a spelling the importer reads as another field."
        )
        # Not a fuzzy guess the UI would show unconfirmed: the user should not
        # have to confirm columns the product itself wrote.
        assert s.confident, f"{entity}: {h!r} mapped only as an unconfident guess"


@pytest.mark.parametrize("entity", ENTITIES)
def test_the_template_covers_the_catalogue_exactly(entity: str) -> None:
    """No column offered on the mapping screen is missing from the file, and
    none is invented. A template that silently omits a field is how an
    importable column goes unused for a year."""
    assert set(template_headers(entity)) == {f.field for f in FIELD_CATALOG[entity]}


@pytest.mark.parametrize("entity", ENTITIES)
def test_required_columns_come_first(entity: str) -> None:
    """Somebody fills a spreadsheet left to right. The columns they cannot
    omit belong at the left, not scattered among thirty optional ones."""
    headers = list(template_headers(entity))
    req = set(required_fields(entity))
    if not req:
        pytest.skip(f"{entity} has no unconditionally-required fields")
    first_optional = next(
        (i for i, h in enumerate(headers) if h not in req), len(headers)
    )
    assert all(h in req for h in headers[:first_optional])
    assert not any(h in req for h in headers[first_optional:])


@pytest.mark.parametrize("entity", ENTITIES)
def test_headers_are_unique(entity: str) -> None:
    """Two identical columns in a spreadsheet are unresolvable by hand."""
    headers = list(template_headers(entity))
    assert len(headers) == len(set(headers))


def test_contacts_template_carries_the_fields_added_for_it() -> None:
    """The two that prompted this: notes was new, and linkedin_url was
    importable long before anything could display or edit it."""
    headers = template_headers("contact")
    assert "notes" in headers
    assert "linkedin_url" in headers
