"""Column mapping is deterministic, explainable, and never guesses silently.

`BulkImportService` used to demand exact canonical headers, so a customer file
whose column said "First Name" failed before anyone saw a row. These pin the
mapper that closes that gap - and, more importantly, the places it must REFUSE
to guess, because a wrong mapping silently files data in the wrong field, which
is worse than a rejected upload.
"""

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


# -- normalisation ----------------------------------------------------------

def test_normalisation_folds_the_ways_humans_write_headers():
    for raw in ("First Name", "first_name", "FIRST-NAME", "  First   Name  ",
                "First Name*", "First Name (required)"):
        assert normalise_header(raw) == "first name", raw


def test_parenthetical_qualifiers_are_dropped():
    # "Email (work)" is still the email column.
    assert normalise_header("Email (work)") == "email"


# -- the happy path a customer file actually takes --------------------------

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
    """Files this product generated must keep working - that is what makes the
    mapping layer additive rather than a breaking change."""
    canon = [s.field for s in FIELD_CATALOG["lead"]]
    m = _map(canon)
    assert all(m[c] == c for c in canon), m


# -- the refusals ----------------------------------------------------------

def test_an_unrecognised_column_is_left_unmapped_not_forced():
    m = _map(["Lead Name", "Zorb Index", "Wibble"])
    assert m["Zorb Index"] is None
    assert m["Wibble"] is None


def test_a_field_can_only_be_claimed_once():
    """Two columns mapping to one field would mean the second silently
    overwrites the first at commit. The weaker claim is returned unmapped so the
    user decides which column is the real one."""
    sugg = suggest_mapping(["Email", "Email Address"], "lead")
    fields = [s.field for s in sugg]
    assert fields.count("contact_email") == 1, fields
    assert None in fields, fields


def test_company_and_account_are_kept_distinct():
    """These are the two branches of a lead (rule 11): a net-new company XOR an
    existing account. Collapsing them would silently change what gets created."""
    m = _map(["Company", "Existing Account"])
    assert m["Company"] == "company_name"
    assert m["Existing Account"] == "account_name"


def test_source_channel_is_offered_as_a_column_and_claimed_once():
    """Source IS a mappable column now (org decision 2026-09-08).

    It used to be absent, on the grounds that Source is one choice for the
    whole file and a column would give two competing truths. But a Dynamics
    lead export carries Lead Source PER ROW — mostly empty, real where it is
    set — and forcing all 803 leads onto a single channel discards the only
    information that column had. It is a default and an override, not two
    truths: the row wins, the upload-level choice fills the blanks.

    What still holds is that a field is claimed ONCE. Two columns both mapping
    to `source_channel` would let the second silently overwrite the first at
    commit, so the weaker claim is returned unmapped for the user to decide.
    """
    assert any(s.field == "source_channel" for s in FIELD_CATALOG["lead"])
    mapped = _map(["Source", "Lead Source"])
    claims = [h for h, f in mapped.items() if f == "source_channel"]
    assert len(claims) == 1, mapped


# -- explainability -------------------------------------------------------

def test_every_suggestion_says_how_it_was_reached():
    for s in suggest_mapping(["Email", "Lead Name", "Wibble"], "lead"):
        assert s.basis in {"exact", "alias", "fuzzy", "none"}
        assert isinstance(s, Suggestion)


def test_a_weak_guess_is_not_marked_confident():
    """The UI pre-selects only confident matches; a fuzzy hit must be shown as
    unconfirmed so a wrong guess is the user's to catch."""
    for s in suggest_mapping(["Wibble"], "lead"):
        assert not s.confident
    strong = suggest_mapping(["Email"], "lead")[0]
    assert strong.confident and strong.score >= CONFIDENT_SCORE


def test_column_order_is_preserved():
    """The user reads their file left to right; reordering the mapping table
    would make it unreviewable."""
    headers = ["Notes", "Email", "Lead Name"]
    assert [s.header for s in suggest_mapping(headers, "lead")] == headers


# -- gap reporting --------------------------------------------------------

def test_missing_required_names_what_is_still_needed():
    assert "subject" in required_fields("lead")
    assert missing_required({"Email": "contact_email"}, "lead") == ("subject",)
    assert missing_required({"Lead Name": "subject"}, "lead") == ()


def test_unmapped_headers_are_reported_so_dropping_data_is_a_choice():
    headers = ["Lead Name", "Junk"]
    m = {"Lead Name": "subject"}
    assert unmapped_headers(m, headers) == ("Junk",)


def test_an_entity_without_a_catalogue_maps_nothing_rather_than_guessing():
    """An entity nobody has specced must return NO mapping rather than
    fuzzy-matching against another entity's catalogue — a "Name" column filed
    into a lead's `subject` would look like a working import.

    (This used to name accounts/contacts/opportunities. All three were specced
    on 2026-08-21, so the check moved to an entity that genuinely has no
    catalogue; the coverage of the four that do is asserted below.)
    """
    for s in suggest_mapping(["Name", "Email"], "activity"):
        assert s.field is None and s.basis == "none"


def test_every_importable_entity_has_a_catalogue():
    """The mapping screen renders FIELD_CATALOG. An importable entity missing
    from it shows an empty mapping table, which reads to a user as "none of my
    columns are recognised" — reported as "import only works for Leads"."""
    from src.models.bulk_import import JOB_ENTITY_TYPES

    for entity in JOB_ENTITY_TYPES:
        assert FIELD_CATALOG.get(entity), entity


# -- the same mechanism, three more entities (2026-08-21) -------------------
# One catalogue per entity, one matcher for all of them. These pin the header
# spellings the org named in the request, per module, so "reuse" is a checked
# fact rather than a claim about the code's shape.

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
    """"Lead Owner Name" mapped to NOTHING until 2026-08-21, which is how 732
    real leads came to be owned by the importing admin: the resolver had always
    accepted a name, but the catalogue only offered the email field."""
    for entity in ("account", "contact", "lead", "opportunity"):
        by_field = {}
        for header in ("Owner", "Owner Name", "Sales Owner"):
            sg = suggest_mapping([header], entity)[0]
            by_field[header] = sg.field
        assert by_field["Owner"] == "owner_email", entity
        assert by_field["Owner Name"] == "owner_name", entity
        assert by_field["Sales Owner"] == "owner_email", entity


def test_two_owner_columns_do_not_both_claim_the_same_field():
    """A destination takes ONE column. A file carrying both spellings maps each
    to its own field rather than dropping one silently."""
    m = {s.header: s.field for s in suggest_mapping(
        ["Lead Owner", "Lead Owner Name"], "lead")}
    assert m == {"Lead Owner": "owner_email", "Lead Owner Name": "owner_name"}


def test_the_two_web_spellings_are_distinct_destinations():
    """`domain` is the column an account is MATCHED on (LeadService resolves an
    inbound email against it); `website` is the URL a person reads. A file
    carrying both must fill both rather than dropping one.

    A file carrying only one is handled in the committer, not here: whichever
    column arrives fills both fields, the bare host going to `domain`
    (tests/integration/test_import_field_coverage_live.py). Mapping precedence
    is deliberately left alone — an exact field-name match should beat an alias.
    """
    both = {s.header: s.field for s in suggest_mapping(
        ["Domain", "Website URL"], "account")}
    assert both == {"Domain": "domain", "Website URL": "website"}

    assert suggest_mapping(["Website"], "account")[0].field == "website"


def test_no_catalogue_offers_a_field_its_importer_cannot_write():
    """A destination the importer ignores is worse than an absent one: the user
    maps their column, the import reports success, and the value is nowhere.
    The behavioural proof is `test_import_field_coverage_live.py`; this is the
    cheap check that the catalogues only name real model columns."""
    from src.models.account import Account
    from src.models.contact import Contact
    from src.models.lead import Lead
    from src.models.opportunity import Opportunity

    # Fields whose CSV name deliberately differs from the column it feeds.
    # "industry" joined this set on 2026-08-25: it is a catalog name resolved
    # to `accounts.industry_type_id`, exactly like "region" and
    # "service_offering" above it.
    indirect = {
        "region", "industry", "account_name", "company_name", "owner_email",
        "owner_name",
        "service_offering", "amount", "currency", "probability", "stage",
        "expected_close_date", "source_record_id", "source_system",
        "contact_first_name", "contact_last_name", "contact_email",
        "contact_phone", "contact_title", "estimated_value", "revenue_band",
        "engagement_type", "public_revenue_usd", "employee_count",
        # A display NAME resolved to `leads.primary_contact_id` -- the D365
        # lead export carries "Parent Contact for lead" as text, exactly like
        # "region" and "service_offering" above.
        "parent_contact_name",
        # Feeds `opportunities.close_outcome_at`. Named for what the FILE
        # calls it, because a mapping screen offering "close_outcome_at" would
        # be asking the user to know our column names.
        "actual_close_date",
        # Feeds `created_at` on all four entities (2026-09-09). Named for what
        # it MEANS rather than what it sets: "created_at" on a mapping screen
        # reads as our own timestamp, and the value is the OTHER system's.
        # `_backdate` is the only writer, and only an import reaches it.
        "source_created_at",
    }
    # Scoped exemptions, for a field that is a real column on ONE entity and a
    # derive-only input on another. `country` (2026-11-17, pending.md §5) is a
    # stored column on accounts, and on leads and opportunities it is offered
    # purely to resolve the region - neither table has the column. Exempting it
    # globally would have quietly removed the account check too, which is the
    # one place the value really is written.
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


# -- regressions from real use (2026-08-19) --------------------------------
# A user re-imported a file EXPORTED from this product and the mapping table
# looked broken: state columns offered fields, and "Source" scored 0.80 against
# `source_record_id` on character similarity alone - which would have filed the
# lead's source into the idempotency key.

_LEAD_EXPORT_HEADERS = [
    "Subject", "Status", "Account", "Company (new business)", "Contact",
    "Contact Email", "Contact Phone", "Contact Title", "Owner", "Region",
    "Source", "Sub-source", "MQL Status", "SQL Status", "MQL Score", "BANT",
    "Has Promise", "Estimated Value", "Currency", "First Contact", "Created",
]


def test_the_products_own_export_maps_its_real_columns():
    """The most likely file anyone imports is one this app produced."""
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
    """The reported bug, and it still matters.

    "Source" scored 0.80 against `source_record_id` on character similarity
    alone — which would file the lead's marketing channel into the idempotency
    key, corrupting dedup AND losing the source. Now that Source is mappable
    the right destination exists, so this asserts it lands THERE rather than
    merely not landing on the key: "unmapped" would also satisfy the old
    assertion while quietly dropping the column.
    """
    m = _map(_LEAD_EXPORT_HEADERS)
    assert m["Source"] != "source_record_id"
    assert m["Source"] == "source_channel"


def test_app_owned_state_columns_are_never_mapped():
    """NARROWED 2026-08-20. Status / MQL Status / SQL Status used to be in this
    list; the org ruled that a file exported from another StaffMind carries those
    decisions and dropping them made every imported lead look brand new. They
    are asserted as MAPPED in
    `test_the_three_columns_are_no_longer_refused_as_unimportable`.

    NARROWED AGAIN 2026-09-09: "Created" was here, on the reasoning that a
    creation stamp is the app recording when something happened HERE. The org
    overruled that for imports — "yes backdate it only for importing data and
    not for new creations" — because a five-year-old Dynamics lead importing as
    created-today makes ageing, staleness and every date sort wrong for the
    whole migrated book. It now maps to `source_created_at`, which writes
    `created_at` and is reachable from no create schema (tombstone:
    `tests/test_import_backdating.py`).

    What remains here is the state that genuinely has no meaning off a
    spreadsheet: a score belongs to the run that computed it, and
    `first_contact_at` is OUR record of when we first spoke to them —
    importing either would be a number with nothing behind it."""
    m = _map(_LEAD_EXPORT_HEADERS)
    for h in ("MQL Score", "BANT", "Has Promise", "First Contact"):
        assert m[h] is None, f"{h} mapped to {m[h]}"
    # The one that MOVED, asserted where it moved to rather than deleted, so
    # this file still says what happens to a "Created" column.
    assert m["Created"] == "source_created_at"


def test_app_owned_columns_explain_themselves():
    """"Not importable, because the app sets it" must be distinguishable from
    "we could not place this" - the UI renders them differently."""
    from src.services.import_mapping_rules import not_importable_reason

    assert not_importable_reason("MQL Score")
    assert not_importable_reason("Created")
    # "Source" was here until 2026-09-08. It is now IMPORTABLE, and a leftover
    # refusal would silently win over the field catalogue and drop the column —
    # the same trap `test_the_three_columns_are_no_longer_refused_as_unimportable`
    # exists to catch for Status.
    assert not_importable_reason("Source") is None
    assert not_importable_reason("Lead Source") is None
    # A genuinely unknown column has no reason - it is a question, not a refusal.
    assert not_importable_reason("Zorb Index") is None


def test_a_combined_contact_column_says_to_split_it():
    """The export's single "Contact" column cannot fill first+last name, and
    guessing a split would invent data."""
    from src.services.import_mapping_rules import not_importable_reason

    reason = not_importable_reason("Contact")
    assert reason and "first and last" in reason.lower()


def test_fuzzy_requires_a_shared_word_not_just_similar_letters():
    """The root cause: character similarity is not evidence of shared meaning."""
    from src.services.import_mapping_rules import MIN_SHARED_TOKEN, suggest_mapping

    assert MIN_SHARED_TOKEN >= 4
    for h in ("MQL Status", "Statuz", "Scorecard", "Sourcery"):
        for s in suggest_mapping([h], "lead"):
            if s.field is not None:
                # If it did match, it must share a real word with the field it won.
                shared = set(normalise_header(h).split()) & set(
                    normalise_header(s.field).split()
                )
                assert any(len(t) >= MIN_SHARED_TOKEN for t in shared), (h, s.field)


# ── Stage + gate values from a file (2026-08-20) ────────────────────────────
#
# These three columns were refused outright ("a gate decision needs an approver
# and a timestamp, so it cannot come from a file") until the org overruled it: a
# file exported from another StaffMind already carries them, and dropping them made
# every imported lead look brand new no matter how far it had got.
#
# The refusals that REMAIN are the point of most of these tests. A value we
# cannot read is refused by name, never coerced into a neighbouring one — an
# import that quietly reads "Failed" as approved is worse than one that stops.


def test_gate_values_are_read_case_and_punctuation_insensitively():
    from src.services.import_mapping_rules import parse_gate_status

    for raw in ("approved", "Approved", "APPROVED", " approved "):
        assert parse_gate_status(raw, gate="MQL") == ("approved", None)
    assert parse_gate_status("N/A", gate="MQL") == ("not_applicable", None)
    assert parse_gate_status("Not Applicable", gate="MQL") == ("not_applicable", None)
    assert parse_gate_status("Pending review", gate="MQL") == ("pending", None)


def test_a_blank_gate_cell_is_not_an_error():
    """"The file does not say" is different from "the file says something we
    cannot read" — only the second is a refusal."""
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
    """MqlStatus has NOT_APPLICABLE and AGENT_RECOMMENDED; SqlStatus has
    neither. Saying so beats a database enum error on commit."""
    from src.services.import_mapping_rules import parse_gate_status

    for raw in ("N/A", "Not applicable", "Agent recommended"):
        value, err = parse_gate_status(raw, gate="SQL")
        assert value is None
        assert err and "SQL" in err
    # ...and MQL still accepts them.
    assert parse_gate_status("N/A", gate="MQL")[0] == "not_applicable"


def test_lead_stages_map_from_other_systems_spellings():
    from src.services.import_mapping_rules import parse_lead_status

    assert parse_lead_status("Open") == ("new", None)
    assert parse_lead_status("Contacted") == ("attempting_contact", None)
    assert parse_lead_status("Qualified") == ("qualified", None)
    assert parse_lead_status("Disqualified") == ("disqualified", None)
    assert parse_lead_status("Lost") == ("disqualified", None)


def test_working_is_deliberately_not_mapped():
    """In D365 "Working" sits between contacted and engaged. Picking either
    would be a guess about how far the relationship actually got."""
    from src.services.import_mapping_rules import parse_lead_status

    value, err = parse_lead_status("Working")
    assert value is None
    assert err and "Working" in err


def test_converted_is_refused_with_the_reason_and_the_alternative():
    """A conversion is not a label — it is an account, a contact and an
    opportunity that exist. Writing the word without them leaves a record
    claiming a conversion that never happened."""
    from src.services.import_mapping_rules import parse_lead_status

    value, err = parse_lead_status("Converted")
    assert value is None
    assert "opportunity" in err.lower()
    assert "qualified" in err.lower()


def test_the_three_columns_are_no_longer_refused_as_unimportable():
    """They were in NOT_IMPORTABLE; a leftover entry there would silently win
    over the field catalogue and the columns would still be dropped."""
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
    """The mapping step said "Must already exist in the StaffMind" while the importer
    created the missing ones — the screen described a rule the product had
    stopped following."""
    from src.services.import_mapping_rules import FIELD_CATALOG

    hint = next(
        f.hint for f in FIELD_CATALOG["lead"] if f.field == "account_name"
    )
    assert "must already exist" not in hint.lower()
    assert "created" in hint.lower()

def test_dynamics_street_two_lands_in_line_two_not_line_one():
    """It used to land in line ONE, confidently.

    `normalise_header` turns "Address 1: Street 2" into "address 1 street 2",
    which scores 0.96 against `address_street1`'s own alias "address 1 street
    1" — over the confident threshold. So exporting both street columns put
    line 2 into line 1, or dropped it when line 1 won the field first, and the
    mapping step showed no doubt about either. A mis-map is worse than no map:
    nobody checks a column that says it is certain.
    """
    got = {s.header: s.field for s in suggest_mapping(
        ["Address 1: Street 1", "Address 1: Street 2"], "account",
    )}
    assert got == {
        "Address 1: Street 1": "address_street1",
        "Address 1: Street 2": "address_street2",
    }


def test_dynamics_phone_columns_map_on_a_lead():
    """Dynamics names phone columns by PURPOSE — "Mobile Phone", "Business
    Phone" — and neither matched: "mobile" and "phone" were each aliases, the
    two-word forms were not, and the shared-token gate stopped fuzzy from
    reaching them. So a lead's phone number silently did not import.

    A lead has ONE phone field, so exporting both means one column loses the
    race for it. That is the org's choice and the mapping step shows it; what
    must not happen is BOTH being ignored.
    """
    for header in ("Mobile Phone", "Business Phone"):
        got = suggest_mapping([header], "lead")[0]
        assert got.field == "contact_phone", header
        assert got.confident, header
