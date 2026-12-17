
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
        assert s.confident, f"{entity}: {h!r} mapped only as an unconfident guess"


@pytest.mark.parametrize("entity", ENTITIES)
def test_the_template_covers_the_catalogue_exactly(entity: str) -> None:
    assert set(template_headers(entity)) == {f.field for f in FIELD_CATALOG[entity]}


@pytest.mark.parametrize("entity", ENTITIES)
def test_required_columns_come_first(entity: str) -> None:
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
    headers = list(template_headers(entity))
    assert len(headers) == len(set(headers))


def test_contacts_template_carries_the_fields_added_for_it() -> None:
    headers = template_headers("contact")
    assert "notes" in headers
    assert "linkedin_url" in headers
