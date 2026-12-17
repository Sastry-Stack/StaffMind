
from __future__ import annotations

import inspect
from typing import get_args

import pytest
from pydantic import ValidationError

from src.models.lead import Lead
from src.schemas.lead import LeadCreate, LeadResponse
from src.services.lead_service import LeadService


def test_the_column_permits_no_source():
    assert Lead.__table__.c.source_channel.nullable is True


def test_the_service_accepts_a_lead_with_no_source():
    param = inspect.signature(LeadService.create).parameters["source_channel"]
    assert param.default is None
    assert "None" in str(param.annotation)


def test_the_api_create_contract_still_demands_one():
    assert LeadCreate.model_fields["source_channel"].is_required()
    with pytest.raises(ValidationError) as exc:
        LeadCreate(subject="No source please", region_id=_ANY_UUID)
    assert any(
        e["loc"] == ("source_channel",) for e in exc.value.errors()
    ), exc.value.errors()


def test_a_stated_source_is_still_validated_on_both_paths():
    assert hasattr(LeadService, "_validate_source_channel")
    src = inspect.getsource(LeadService.create)
    assert "if source_channel is not None:" in src
    assert "_validate_source_channel(source_channel)" in src


def test_the_READ_contract_admits_a_lead_with_no_source():
    ann = LeadResponse.model_fields["source_channel"].annotation
    assert type(None) in get_args(ann), (
        "LeadResponse.source_channel must admit None — leads.source_channel is "
        "nullable since 0073 and a migrated lead may carry no channel"
    )


_ANY_UUID = "00000000-0000-4000-8000-000000000000"
