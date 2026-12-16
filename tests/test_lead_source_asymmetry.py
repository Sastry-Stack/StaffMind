"""A lead's Source is optional on IMPORT and mandatory when a human creates one.

That asymmetry is deliberate and it is the kind a future cleanup flattens:
`leads.source_channel` is nullable since 0073, so somebody will reasonably ask
why `LeadCreate` still demands it. This file is the answer.

The two paths meet different situations:

  * an IMPORT meets rows the source system never recorded. The D365 export's
    Lead Source column is mostly empty — 98 of 140 in the org's sample shape —
    and the alternatives were losing the lead or inventing a channel;
  * a PERSON creating a lead in the app knows where it came from, and should
    say. Nothing is gained by letting them skip it, and the funnel loses a row.

So the column permits absence, and the API's create contract does not. Neither
is a bug in the other.
"""

from __future__ import annotations

import inspect
from typing import get_args

import pytest
from pydantic import ValidationError

from src.models.lead import Lead
from src.schemas.lead import LeadCreate, LeadResponse
from src.services.lead_service import LeadService


def test_the_column_permits_no_source():
    """0073. NULL is how this schema states a fact it does not have — the same
    as `currency` ("inherit the region default at convert time") and
    `contacts.account_id` since 0065."""
    assert Lead.__table__.c.source_channel.nullable is True


def test_the_service_accepts_a_lead_with_no_source():
    """The import's entry point. `None` means "no source on record"."""
    param = inspect.signature(LeadService.create).parameters["source_channel"]
    assert param.default is None
    assert "None" in str(param.annotation)


def test_the_api_create_contract_still_demands_one():
    """`POST /leads` is the human path, and it must keep refusing.

    If this ever starts passing with the field omitted, the create form has
    quietly become able to make source-less leads — and a lead nobody can
    attribute is invisible in the source filter and every per-source count,
    because NULL equals nothing in SQL.
    """
    assert LeadCreate.model_fields["source_channel"].is_required()
    with pytest.raises(ValidationError) as exc:
        LeadCreate(subject="No source please", region_id=_ANY_UUID)
    assert any(
        e["loc"] == ("source_channel",) for e in exc.value.errors()
    ), exc.value.errors()


def test_a_stated_source_is_still_validated_on_both_paths():
    """Only ABSENCE became legal — never an unvalidated string.

    `_validate_source_channel` is untouched: a source that is given must exist
    in the org's `lead_sources` and be active, whether it came from a person or
    a spreadsheet. Otherwise the import would be a back door for writing
    arbitrary strings into a column the app treats as a controlled vocabulary.
    """
    assert hasattr(LeadService, "_validate_source_channel")
    src = inspect.getsource(LeadService.create)
    # Guarded by a None check, and NOT removed.
    assert "if source_channel is not None:" in src
    assert "_validate_source_channel(source_channel)" in src


def test_the_READ_contract_admits_a_lead_with_no_source():
    """The contract this file originally missed, and it cost a page.

    2026-09-09: the Leads page returned 500 for EVERY lead because one of them
    had no source. `LeadResponse.source_channel` was still `str`, so pydantic
    refused to serialise `None` — and a list response is all-or-nothing, so one
    migrated row took down every other row on the page with it.

    A nullable column has THREE contracts, not two:

        what the column permits   -> nullable (0073)
        what a WRITER must supply -> still required for a human (above)
        what a READER may get     -> MUST admit None

    Relaxing the first without the third is an outage waiting for the first
    NULL, and no service-level test can see it: `LeadService.list` hands back
    ORM rows quite happily. The failure is in the response model.

    Kept here rather than only in the integration twin
    (`test_lead_without_source_reads_live.py`) because this is the assertion
    that runs in milliseconds next to the write-side rules it belongs with —
    somebody tightening `LeadResponse` "for type safety" should trip over the
    reason immediately.
    """
    ann = LeadResponse.model_fields["source_channel"].annotation
    assert type(None) in get_args(ann), (
        "LeadResponse.source_channel must admit None — leads.source_channel is "
        "nullable since 0073 and a migrated lead may carry no channel"
    )


#: A syntactically valid UUID — the value is irrelevant, the test is about the
#: MISSING field, and a bad region id would raise for the wrong reason.
_ANY_UUID = "00000000-0000-4000-8000-000000000000"
