"""The close-date contract on the two opportunity CREATE paths.

UAT 2026-08-26 — "Make Expected Close Date mandatory."

The point of these tests is the ASYMMETRY, which is deliberate and easy to
"tidy" into a bug later:

  * `OpportunityCreate` (the direct create endpoint, behind both New-Opportunity
    forms) REQUIRES the date. The rep is opening a deal and knows when they
    expect it to land, and a dateless deal sits in no forecast period.

  * `ConvertLeadRequest` (Promote to Opportunity) does NOT. At promotion the rep
    may genuinely not know, and forcing a value there would manufacture a date
    that lands in a real forecast period — worse than a null. The date is made
    mandatory instead by the forward stage gate
    (`stage_transitions.validate_stage_transition`), at the moment the rep does
    know. See tests/test_stage_governance.py and its live twin.

Making the two schemas agree in either direction breaks one of those two
properties, so both are asserted here with the reasoning attached.
"""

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
    """`ConvertLeadRequest` derives account/region from the lead, so it needs
    fewer fields than the direct create — but `tcv_currency` is still required."""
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
        """The whole point. Before this, the field was optional server-side and
        both create forms enforced it in the BROWSER only — so the API accepted
        a dateless deal from anything that was not those forms."""
        body = _create_body()
        del body["expected_close_date"]
        with pytest.raises(ValidationError) as exc:
            OpportunityCreate.model_validate(body)
        assert any(
            e["loc"] == ("expected_close_date",) for e in exc.value.errors()
        ), "the refusal must name the field, not fail generically"

    def test_an_explicit_null_is_refused_too(self) -> None:
        """Absent and null must behave the same: a client that sends the key
        with no value has still not supplied a date."""
        with pytest.raises(ValidationError):
            OpportunityCreate.model_validate(_create_body(expected_close_date=None))


class TestConvertStaysOptional:
    def test_promote_may_omit_the_date(self) -> None:
        parsed = ConvertLeadRequest.model_validate(_convert_body())
        assert parsed.expected_close_date is None

    def test_promote_may_also_carry_one(self) -> None:
        """The Promote dialog offers the field; a rep who knows the date should
        not have to promote and then edit."""
        parsed = ConvertLeadRequest.model_validate(
            _convert_body(expected_close_date="2099-06-30")
        )
        assert parsed.expected_close_date == date(2099, 6, 30)

    def test_the_two_schemas_disagree_on_purpose(self) -> None:
        """A tripwire, not a tautology: someone "harmonising" these two would
        either re-open the hole on the create path or force a guessed date at
        promotion. If this fails, read the module docstring before changing it."""
        assert OpportunityCreate.model_fields["expected_close_date"].is_required()
        assert not ConvertLeadRequest.model_fields["expected_close_date"].is_required()
