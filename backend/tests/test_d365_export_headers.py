
from __future__ import annotations

import pytest

from src.services.import_mapping_rules import (
    normalise_header,
    not_importable_reason,
    parse_lead_status,
    suggest_mapping,
)


ACCOUNTS = [
    "(Do Not Modify) Account", "(Do Not Modify) Row Checksum",
    "(Do Not Modify) Modified On", "Account Name", "Main Phone",
    "Address 1: Street 1", "Address 1: City", "Address 1: State/Province",
    "Address 1: ZIP/Postal Code", "Industry", "Owner", "Status",
    "Region", "Currency",
]

CONTACTS = [
    "(Do Not Modify) Contact", "(Do Not Modify) Row Checksum",
    "(Do Not Modify) Modified On", "Full Name", "First Name", "Middle Name",
    "Last Name", "Business Phone", "Email", "Company Name", "Status",
    "Created By", "Owner",
]

LEADS = [
    "(Do Not Modify) Lead", "(Do Not Modify) Row Checksum",
    "(Do Not Modify) Modified On", "Topic", "Name",
    "Parent Account for lead", "Parent Contact for lead", "Status Reason",
    "Customer Need", "Owner", "Sales Person", "Qualified By",
    "Account Relationship Type", "Referring Entity", "Currency", "Est. Value",
]

OPPORTUNITIES = [
    "(Do Not Modify) Opportunity", "(Do Not Modify) Row Checksum",
    "(Do Not Modify) Modified On", "Topic", "Potential Customer",
    "Est. Close Date", "Expected TCV", "Rating", "Probability", "Status",
    "Actual Close Date", "Actual Revenue", "Owner", "Currency",
]

EXPORTS = {
    "account": ACCOUNTS,
    "contact": CONTACTS,
    "lead": LEADS,
    "opportunity": OPPORTUNITIES,
}


def _resolve(entity: str) -> dict[str, tuple[str | None, str | None]]:
    out: dict[str, tuple[str | None, str | None]] = {}
    for s in suggest_mapping(EXPORTS[entity], entity):
        reason = None if s.field else not_importable_reason(s.header, entity)
        out[s.header] = (s.field, reason)
    return out


@pytest.mark.parametrize("entity", sorted(EXPORTS))
def test_no_column_of_a_real_export_is_left_unexplained(entity: str):
    unexplained = [
        header
        for header, (field, reason) in _resolve(entity).items()
        if field is None and reason is None
    ]
    assert not unexplained, (
        f"{entity}: these real D365 columns are neither mapped nor "
        f"explained: {unexplained}. Map them, or add a reason to "
        "NOT_IMPORTABLE / NOT_IMPORTABLE_BY_ENTITY saying why not."
    )


def test_the_do_not_modify_marker_survives_header_folding():
    assert normalise_header("(Do Not Modify) Account") == "do not modify account"
    assert normalise_header("(Do Not Modify) Row Checksum") == (
        "do not modify row checksum"
    )
    assert normalise_header("Email (work)") == "email"
    assert normalise_header("(Required) First Name") == "first name"


@pytest.mark.parametrize("entity", sorted(EXPORTS))
def test_a_guid_column_never_maps_to_a_name(entity: str):
    name_shaped = {
        "name", "account_name", "company_name", "subject", "first_name",
        "last_name", "parent_contact_name", "owner_name", "owner_email",
    }
    offenders = {
        header: field
        for header, (field, _) in _resolve(entity).items()
        if header.startswith("(Do Not Modify)") and field in name_shaped
    }
    assert not offenders, (
        f"{entity}: a Dynamics system column mapped to a name field: "
        f"{offenders}. That is a GUID landing where a human name belongs."
    )


@pytest.mark.parametrize("entity", sorted(EXPORTS))
def test_each_export_maps_its_own_guid_to_the_idempotency_key(entity: str):
    own = f"(Do Not Modify) {entity.capitalize()}"
    if entity == "opportunity":
        own = "(Do Not Modify) Opportunity"
    resolved = _resolve(entity)
    assert resolved[own][0] == "source_record_id", resolved[own]


def test_another_entitys_guid_is_refused_rather_than_used():
    resolved = _resolve("contact")
    field, reason = resolved["(Do Not Modify) Row Checksum"]
    assert field is None and reason
    assert _resolve("contact")["(Do Not Modify) Contact"][0] == "source_record_id"


def test_the_change_tracking_columns_say_why_they_are_refused():
    for entity in EXPORTS:
        for header in (
            "(Do Not Modify) Row Checksum",
            "(Do Not Modify) Modified On",
        ):
            field, reason = _resolve(entity)[header]
            assert field is None, (entity, header, field)
            assert reason, (entity, header)
    assert "audit trail" in _resolve("account")[
        "(Do Not Modify) Modified On"
    ][1]


def test_the_account_export_maps_what_it_should():
    r = _resolve("account")
    assert r["Account Name"][0] == "name"
    assert r["Main Phone"][0] == "phone"
    assert r["Industry"][0] == "industry"
    assert r["Owner"][0] == "owner_email"
    assert r["Region"][0] == "region"
    assert r["Address 1: Street 1"][0] == "address_street1"
    assert r["Address 1: City"][0] == "address_city"
    assert r["Address 1: State/Province"][0] == "address_state"
    assert r["Address 1: ZIP/Postal Code"][0] == "address_postal_code"


def test_currency_on_an_account_is_refused_because_there_is_no_such_field():
    field, reason = _resolve("account")["Currency"]
    assert field is None
    assert "no currency field" in reason
    assert _resolve("lead")["Currency"][0] == "currency"
    assert _resolve("opportunity")["Currency"][0] == "currency"


def test_the_contact_export_maps_the_person_and_their_company():
    r = _resolve("contact")
    assert r["First Name"][0] == "first_name"
    assert r["Last Name"][0] == "last_name"
    assert r["Email"][0] == "email"
    assert r["Business Phone"][0] == "phone"
    assert r["Company Name"][0] == "account_name"
    assert r["Full Name"][0] is None and r["Full Name"][1]


def test_the_lead_export_maps_its_own_vocabulary():
    r = _resolve("lead")
    assert r["Topic"][0] == "subject"
    assert r["Parent Account for lead"][0] == "account_name"
    assert r["Parent Contact for lead"][0] == "parent_contact_name"
    assert r["Status Reason"][0] == "status"
    assert r["Customer Need"][0] == "description"
    assert r["Est. Value"][0] == "estimated_value"
    assert r["Name"][0] is None
    assert "PERSON" in r["Name"][1]


def test_the_opportunity_export_maps_the_deal_its_money_and_its_outcome():
    r = _resolve("opportunity")
    assert r["Topic"][0] == "name"
    assert r["Potential Customer"][0] == "account_name"
    assert r["Est. Close Date"][0] == "expected_close_date"
    assert r["Expected TCV"][0] == "amount"
    assert r["Rating"][0] == "heat"
    assert r["Probability"][0] == "probability"
    assert r["Status"][0] == "close_outcome"
    assert r["Actual Close Date"][0] == "actual_close_date"
    assert r["Actual Revenue"][0] == "won_amount"
    assert r["Expected TCV"][0] != r["Actual Revenue"][0]


def test_status_resolves_per_entity_and_never_globally():
    assert not_importable_reason("Status") is None, (
        "'status' must not be in the GLOBAL refusal map — it would drop a "
        "lead's lifecycle column while showing a confident reason for it."
    )
    assert _resolve("lead")["Status Reason"][0] == "status"
    assert _resolve("opportunity")["Status"][0] == "close_outcome"
    for entity in ("account", "contact"):
        field, reason = _resolve(entity)["Status"]
        assert field is None, (entity, field)
        assert reason, entity


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("New", "new"),
        ("Contacted", "attempting_contact"),
        ("Attempting to Contact", "attempting_contact"),
        ("Interested", "engaged"),
        ("Qualified", "qualified"),
        ("Lost", "disqualified"),
        ("Cannot Contact", "disqualified"),
        ("No Longer Interested", "disqualified"),
        ("Canceled", "disqualified"),
        ("Disqualified", "disqualified"),
        ("Open", "new"),
    ],
)
def test_every_real_lead_status_reason_maps(raw: str, expected: str):
    value, error = parse_lead_status(raw)
    assert error is None, f"{raw!r} was refused: {error}"
    assert value == expected


def test_a_blank_status_is_not_an_error():
    assert parse_lead_status("") == (None, None)


def test_converted_stays_refused_and_says_why():
    value, error = parse_lead_status("Converted")
    assert value is None
    assert error and "opportunity" in error.lower()


def test_an_unreadable_status_is_refused_rather_than_defaulted():
    value, error = parse_lead_status("Awaiting Legal Sign-off")
    assert value is None
    assert error and "Awaiting Legal Sign-off" in error
