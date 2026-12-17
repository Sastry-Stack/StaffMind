
from __future__ import annotations

import uuid
from datetime import date

import pytest
from pydantic import ValidationError

from src.schemas.opportunity import ConvertLeadRequest, OpportunityCreate


def _create_body(**overrides: object) -> dict[str, object]:
    body: dict[str, object] = {
        "name": "Cloud Migration — Acme",
        "account_id": str(uuid.uuid4()),
        "service_offering_id": str(uuid.uuid4()),
        "region_id": str(uuid.uuid4()),
        "tcv_currency": "USD",
        "tcv_amount": "250000",
        "expected_close_date": "2099-12-31",
    }
    body.update(overrides)
    return body


def _convert_body(**overrides: object) -> dict[str, object]:
    body: dict[str, object] = {
        "name": "Cloud Migration — Acme",
        "service_offering_id": str(uuid.uuid4()),
        "tcv_currency": "USD",
    }
    body.update(overrides)
    return body


class TestDirectCreateRequiresTheDate:
    def test_a_full_body_is_accepted(self) -> None:
        parsed = OpportunityCreate.model_validate(_create_body())
        assert parsed.expected_close_date == date(2099, 12, 31)

    def test_omitting_the_date_is_refused(self) -> None:
        body = _create_body()
        del body["expected_close_date"]
        with pytest.raises(ValidationError) as exc:
            OpportunityCreate.model_validate(body)
        assert any(
            e["loc"] == ("expected_close_date",) for e in exc.value.errors()
        ), "the refusal must name the field, not fail generically"

    def test_an_explicit_null_is_refused_too(self) -> None:
        with pytest.raises(ValidationError):
            OpportunityCreate.model_validate(_create_body(expected_close_date=None))


class TestConvertStaysOptional:
    def test_promote_may_omit_the_date(self) -> None:
        parsed = ConvertLeadRequest.model_validate(_convert_body())
        assert parsed.expected_close_date is None

    def test_promote_may_also_carry_one(self) -> None:
        parsed = ConvertLeadRequest.model_validate(
            _convert_body(expected_close_date="2099-06-30")
        )
        assert parsed.expected_close_date == date(2099, 6, 30)

    def test_the_two_schemas_disagree_on_purpose(self) -> None:
        assert OpportunityCreate.model_fields["expected_close_date"].is_required()
        assert not ConvertLeadRequest.model_fields["expected_close_date"].is_required()
