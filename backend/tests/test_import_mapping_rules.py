
from __future__ import annotations

from src.services.import_mapping_rules import (
    CONFIDENT_SCORE,
    FIELD_CATALOG,
    Suggestion,
    missing_required,
    normalise_header,
    required_fields,
    suggest_mapping,
    unmapped_headers,
)


def _map(headers: list[str]) -> dict[str, str | None]:
    return {s.header: s.field for s in suggest_mapping(headers, "lead")}


def test_normalisation_folds_the_ways_humans_write_headers():
    for raw in ("First Name", "first_name", "FIRST-NAME", "  First   Name  ",
                "First Name*", "First Name (required)"):
        assert normalise_header(raw) == "first name", raw


def test_parenthetical_qualifiers_are_dropped():
    assert normalise_header("Email (work)") == "email"


def test_a_typical_sender_file_maps_without_help():
    m = _map(["Lead Name", "Company", "First Name", "Last Name", "Email",
              "Phone", "Job Title", "Est. Value", "Currency", "Territory", "Notes"])
    assert m["Lead Name"] == "subject"
    assert m["Company"] == "company_name"
    assert m["First Name"] == "contact_first_name"
    assert m["Last Name"] == "contact_last_name"
    assert m["Email"] == "contact_email"
    assert m["Phone"] == "contact_phone"
    assert m["Job Title"] == "contact_title"
    assert m["Est. Value"] == "estimated_value"
    assert m["Currency"] == "currency"
    assert m["Territory"] == "region"
    assert m["Notes"] == "description"


def test_canonical_headers_still_map_to_themselves():
    canon = [s.field for s in FIELD_CATALOG["lead"]]
    m = _map(canon)
    assert all(m[c] == c for c in canon), m


def test_an_unrecognised_column_is_left_unmapped_not_forced():
    m = _map(["Lead Name", "Zorb Index", "Wibble"])
    assert m["Zorb Index"] is None
    assert m["Wibble"] is None


def test_a_field_can_only_be_claimed_once():
    sugg = suggest_mapping(["Email", "Email Address"], "lead")
    fields = [s.field for s in sugg]
    assert fields.count("contact_email") == 1, fields
    assert None in fields, fields


def test_company_and_account_are_kept_distinct():
    m = _map(["Company", "Existing Account"])
    assert m["Company"] == "company_name"
    assert m["Existing Account"] == "account_name"


def test_source_channel_is_offered_as_a_column_and_claimed_once():
    assert any(s.field == "source_channel" for s in FIELD_CATALOG["lead"])
    mapped = _map(["Source", "Lead Source"])
    claims = [h for h, f in mapped.items() if f == "source_channel"]
    assert len(claims) == 1, mapped


def test_every_suggestion_says_how_it_was_reached():
    for s in suggest_mapping(["Email", "Lead Name", "Wibble"], "lead"):
        assert s.basis in {"exact", "alias", "fuzzy", "none"}
        assert isinstance(s, Suggestion)


def test_a_weak_guess_is_not_marked_confident():
    for s in suggest_mapping(["Wibble"], "lead"):
        assert not s.confident
    strong = suggest_mapping(["Email"], "lead")[0]
    assert strong.confident and strong.score >= CONFIDENT_SCORE


def test_column_order_is_preserved():
    headers = ["Notes", "Email", "Lead Name"]
    assert [s.header for s in suggest_mapping(headers, "lead")] == headers


def test_missing_required_names_what_is_still_needed():
    assert "subject" in required_fields("lead")
    assert missing_required({"Email": "contact_email"}, "lead") == ("subject",)
    assert missing_required({"Lead Name": "subject"}, "lead") == ()


def test_unmapped_headers_are_reported_so_dropping_data_is_a_choice():
    headers = ["Lead Name", "Junk"]
    m = {"Lead Name": "subject"}
    assert unmapped_headers(m, headers) == ("Junk",)


def test_an_entity_without_a_catalogue_maps_nothing_rather_than_guessing():
    for s in suggest_mapping(["Name", "Email"], "activity"):
        assert s.field is None and s.basis == "none"


def test_every_importable_entity_has_a_catalogue():
    from src.models.bulk_import import JOB_ENTITY_TYPES

    for entity in JOB_ENTITY_TYPES:
        assert FIELD_CATALOG.get(entity), entity


def test_an_account_file_maps_the_way_a_company_export_is_written():
    m = {s.header: s.field for s in suggest_mapping(
        ["Company Name", "Website", "Annual Revenue", "Sales Owner",
         "Country", "Sector", "Employees", "City", "Zip"], "account")}
    assert m == {
        "Company Name": "name",
        "Website": "website",
        "Annual Revenue": "revenue_band",
        "Sales Owner": "owner_email",
        "Country": "country",
        "Sector": "industry",
        "Employees": "employee_count",
        "City": "address_city",
        "Zip": "address_postal_code",
    }


def test_a_contact_file_maps_the_headers_the_org_listed():
    m = {s.header: s.field for s in suggest_mapping(
        ["First Name", "Last Name", "Email Address", "Mobile", "Job Title",
         "Company", "Owner"], "contact")}
    assert m == {
        "First Name": "first_name",
        "Last Name": "last_name",
        "Email Address": "email",
        "Mobile": "phone",
        "Job Title": "title",
        "Company": "account_name",
        "Owner": "owner_email",
    }


def test_an_opportunity_file_maps_deal_vocabulary():
    m = {s.header: s.field for s in suggest_mapping(
        ["Deal Name", "Customer", "Budget", "Expected Close",
         "Win Probability", "Engagement", "Deal Owner", "Sales Stage"],
        "opportunity")}
    assert m == {
        "Deal Name": "name",
        "Customer": "account_name",
        "Budget": "amount",
        "Expected Close": "expected_close_date",
        "Win Probability": "probability",
        "Engagement": "engagement_type",
        "Deal Owner": "owner_email",
        "Sales Stage": "stage",
    }


def test_an_owner_arrives_as_an_address_or_as_a_name_on_every_entity():
    for entity in ("account", "contact", "lead", "opportunity"):
        by_field = {}
        for header in ("Owner", "Owner Name", "Sales Owner"):
            sg = suggest_mapping([header], entity)[0]
            by_field[header] = sg.field
        assert by_field["Owner"] == "owner_email", entity
        assert by_field["Owner Name"] == "owner_name", entity
        assert by_field["Sales Owner"] == "owner_email", entity


def test_two_owner_columns_do_not_both_claim_the_same_field():
    m = {s.header: s.field for s in suggest_mapping(
        ["Lead Owner", "Lead Owner Name"], "lead")}
    assert m == {"Lead Owner": "owner_email", "Lead Owner Name": "owner_name"}


def test_the_two_web_spellings_are_distinct_destinations():
    both = {s.header: s.field for s in suggest_mapping(
        ["Domain", "Website URL"], "account")}
    assert both == {"Domain": "domain", "Website URL": "website"}

    assert suggest_mapping(["Website"], "account")[0].field == "website"


def test_no_catalogue_offers_a_field_its_importer_cannot_write():
    from src.models.account import Account
    from src.models.contact import Contact
    from src.models.lead import Lead
    from src.models.opportunity import Opportunity

    indirect = {
        "region", "industry", "account_name", "company_name", "owner_email",
        "owner_name",
        "service_offering", "amount", "currency", "probability", "stage",
        "expected_close_date", "source_record_id", "source_system",
        "contact_first_name", "contact_last_name", "contact_email",
        "contact_phone", "contact_title", "estimated_value", "revenue_band",
        "engagement_type", "public_revenue_usd", "employee_count",
        "parent_contact_name",
        "actual_close_date",
        "source_created_at",
    }
    indirect_per_entity = {
        "lead": {"country"},
        "opportunity": {"country"},
    }
    for entity, model in (("account", Account), ("contact", Contact),
                          ("lead", Lead), ("opportunity", Opportunity)):
        columns = set(model.__table__.columns.keys())
        exempt = indirect | indirect_per_entity.get(entity, set())
        for spec in FIELD_CATALOG[entity]:
            if spec.field in exempt:
                continue
            assert spec.field in columns, f"{entity}.{spec.field}"


_LEAD_EXPORT_HEADERS = [
    "Subject", "Status", "Account", "Company (new business)", "Contact",
    "Contact Email", "Contact Phone", "Contact Title", "Owner", "Region",
    "Source", "Sub-source", "MQL Status", "SQL Status", "MQL Score", "BANT",
    "Has Promise", "Estimated Value", "Currency", "First Contact", "Created",
]


def test_the_products_own_export_maps_its_real_columns():
    m = _map(_LEAD_EXPORT_HEADERS)
    assert m["Subject"] == "subject"
    assert m["Account"] == "account_name"
    assert m["Company (new business)"] == "company_name"
    assert m["Contact Email"] == "contact_email"
    assert m["Contact Phone"] == "contact_phone"
    assert m["Contact Title"] == "contact_title"
    assert m["Owner"] == "owner_email"
    assert m["Region"] == "region"
    assert m["Sub-source"] == "source_sub_channel"
    assert m["Estimated Value"] == "estimated_value"
    assert m["Currency"] == "currency"


def test_source_never_lands_in_the_source_record_id_field():
    m = _map(_LEAD_EXPORT_HEADERS)
    assert m["Source"] != "source_record_id"
    assert m["Source"] == "source_channel"


def test_app_owned_state_columns_are_never_mapped():
    m = _map(_LEAD_EXPORT_HEADERS)
    for h in ("MQL Score", "BANT", "Has Promise", "First Contact"):
        assert m[h] is None, f"{h} mapped to {m[h]}"
    assert m["Created"] == "source_created_at"


def test_app_owned_columns_explain_themselves():
    from src.services.import_mapping_rules import not_importable_reason

    assert not_importable_reason("MQL Score")
    assert not_importable_reason("Created")
    assert not_importable_reason("Source") is None
    assert not_importable_reason("Lead Source") is None
    assert not_importable_reason("Zorb Index") is None


def test_a_combined_contact_column_says_to_split_it():
    from src.services.import_mapping_rules import not_importable_reason

    reason = not_importable_reason("Contact")
    assert reason and "first and last" in reason.lower()


def test_fuzzy_requires_a_shared_word_not_just_similar_letters():
    from src.services.import_mapping_rules import MIN_SHARED_TOKEN, suggest_mapping

    assert MIN_SHARED_TOKEN >= 4
    for h in ("MQL Status", "Statuz", "Scorecard", "Sourcery"):
        for s in suggest_mapping([h], "lead"):
            if s.field is not None:
                shared = set(normalise_header(h).split()) & set(
                    normalise_header(s.field).split()
                )
                assert any(len(t) >= MIN_SHARED_TOKEN for t in shared), (h, s.field)


def test_gate_values_are_read_case_and_punctuation_insensitively():
    from src.services.import_mapping_rules import parse_gate_status

    for raw in ("approved", "Approved", "APPROVED", " approved "):
        assert parse_gate_status(raw, gate="MQL") == ("approved", None)
    assert parse_gate_status("N/A", gate="MQL") == ("not_applicable", None)
    assert parse_gate_status("Not Applicable", gate="MQL") == ("not_applicable", None)
    assert parse_gate_status("Pending review", gate="MQL") == ("pending", None)


def test_a_blank_gate_cell_is_not_an_error():
    from src.services.import_mapping_rules import parse_gate_status, parse_lead_status

    assert parse_gate_status("", gate="MQL") == (None, None)
    assert parse_gate_status("   ", gate="SQL") == (None, None)
    assert parse_lead_status("") == (None, None)


def test_an_unreadable_gate_value_is_refused_by_name():
    from src.services.import_mapping_rules import parse_gate_status

    value, err = parse_gate_status("banana", gate="MQL")
    assert value is None
    assert "banana" in err and "Approved" in err


def test_sql_refuses_the_two_values_its_enum_does_not_have():
    from src.services.import_mapping_rules import parse_gate_status

    for raw in ("N/A", "Not applicable", "Agent recommended"):
        value, err = parse_gate_status(raw, gate="SQL")
        assert value is None
        assert err and "SQL" in err
    assert parse_gate_status("N/A", gate="MQL")[0] == "not_applicable"


def test_lead_stages_map_from_other_systems_spellings():
    from src.services.import_mapping_rules import parse_lead_status

    assert parse_lead_status("Open") == ("new", None)
    assert parse_lead_status("Contacted") == ("attempting_contact", None)
    assert parse_lead_status("Qualified") == ("qualified", None)
    assert parse_lead_status("Disqualified") == ("disqualified", None)
    assert parse_lead_status("Lost") == ("disqualified", None)


def test_working_is_deliberately_not_mapped():
    from src.services.import_mapping_rules import parse_lead_status

    value, err = parse_lead_status("Working")
    assert value is None
    assert err and "Working" in err


def test_converted_is_refused_with_the_reason_and_the_alternative():
    from src.services.import_mapping_rules import parse_lead_status

    value, err = parse_lead_status("Converted")
    assert value is None
    assert "opportunity" in err.lower()
    assert "qualified" in err.lower()


def test_the_three_columns_are_no_longer_refused_as_unimportable():
    from src.services.import_mapping_rules import not_importable_reason, suggest_mapping

    for header in ("Status", "Lead Status", "MQL Status", "SQL Status"):
        assert not_importable_reason(header) is None, header
    got = {s.header: s.field for s in suggest_mapping(
        ["Status", "MQL Status", "SQL Status"], "lead",
    )}
    assert got == {
        "Status": "status",
        "MQL Status": "mql_status",
        "SQL Status": "sql_status",
    }


def test_the_account_hint_no_longer_claims_the_account_must_exist():
    from src.services.import_mapping_rules import FIELD_CATALOG

    hint = next(
        f.hint for f in FIELD_CATALOG["lead"] if f.field == "account_name"
    )
    assert "must already exist" not in hint.lower()
    assert "created" in hint.lower()

def test_dynamics_street_two_lands_in_line_two_not_line_one():
    got = {s.header: s.field for s in suggest_mapping(
        ["Address 1: Street 1", "Address 1: Street 2"], "account",
    )}
    assert got == {
        "Address 1: Street 1": "address_street1",
        "Address 1: Street 2": "address_street2",
    }


def test_dynamics_phone_columns_map_on_a_lead():
    for header in ("Mobile Phone", "Business Phone"):
        got = suggest_mapping([header], "lead")[0]
        assert got.field == "contact_phone", header
        assert got.confident, header
