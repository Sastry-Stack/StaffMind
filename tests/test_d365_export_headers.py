"""Every column of a real Dynamics 365 export is either MAPPED or EXPLAINED.

The org has four exports to migrate — 1,019 accounts, 3,044 contacts, 803 leads,
486 opportunities — saved straight out of D365 with its own display names. Two
failure modes matter, and only one of them is visible:

  * a column silently DROPPED, so the user maps their file, the import reports
    success, and the value is nowhere;
  * a column CONFIDENTLY MISMAPPED, which is worse, because the screen agrees
    with the user.

The second one was real and this file exists because of it. `normalise_header`
strips parentheticals ("Email (work)" → "email"), which reduced D365's
`(Do Not Modify) Account` to `account` — an **exact alias**, matched with basis
"alias" and score 1.0. On an accounts file that proposed a GUID as the company
NAME; on the other three it proposed a GUID as the account to match against, so
every row would have failed to find its account. `(Do Not Modify) Contact` was
caught only by accident, because `NOT_IMPORTABLE` happens to contain "contact"
for the unrelated reason of "split this into first and last name".

So the load-bearing test here is the LAST one: no header may ever map to a
name-shaped field unless it is actually a name.

These are the real headers, not a paraphrase. If D365 renames something the
mapping breaks in production, not here — which is the honest limit of a
fixture-based test and the reason the org verifies with its own files too.
"""

from __future__ import annotations

import pytest

from src.services.import_mapping_rules import (
    normalise_header,
    not_importable_reason,
    parse_lead_status,
    suggest_mapping,
)

# ── The real exports, column for column ──────────────────────────────────────
#
# Column 1 of every D365 export is the entity's own GUID, followed by two
# change-tracking columns. `Region` and `Currency` on the accounts sheet were
# added by the org for this migration.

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
    """header -> (mapped field, refusal reason). Exactly one is ever set."""
    out: dict[str, tuple[str | None, str | None]] = {}
    for s in suggest_mapping(EXPORTS[entity], entity):
        reason = None if s.field else not_importable_reason(s.header, entity)
        out[s.header] = (s.field, reason)
    return out


# ── the headline claim ───────────────────────────────────────────────────────


@pytest.mark.parametrize("entity", sorted(EXPORTS))
def test_no_column_of_a_real_export_is_left_unexplained(entity: str):
    """Mapped, or refused WITH A REASON. Never "unrecognised".

    An unmapped column with no reason is the mapping screen shrugging: the user
    cannot tell whether the importer failed to understand their file or is
    deliberately declining, and only one of those is worth their time to fix.
    """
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


# ── the hazard this file exists for ──────────────────────────────────────────


def test_the_do_not_modify_marker_survives_header_folding():
    """It is the part that carries the meaning, so it must not be stripped."""
    assert normalise_header("(Do Not Modify) Account") == "do not modify account"
    assert normalise_header("(Do Not Modify) Row Checksum") == (
        "do not modify row checksum"
    )
    # ...and the generic parenthetical strip still works for what it is FOR.
    assert normalise_header("Email (work)") == "email"
    assert normalise_header("(Required) First Name") == "first name"


@pytest.mark.parametrize("entity", sorted(EXPORTS))
def test_a_guid_column_never_maps_to_a_name(entity: str):
    """The load-bearing assertion.

    A GUID in a NAME field is the failure that looks like success: 1,019
    accounts called "0a1b2c3d-…", or 3,044 contacts that match no company
    because their account column holds a hash. It mapped with score 1.0 and
    basis "alias", so nothing about the screen suggested a guess.
    """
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
    """The GUID is not merely harmless — it is the most VALUABLE column in the
    file, because it is what makes a re-import create nothing."""
    own = f"(Do Not Modify) {entity.capitalize()}"
    if entity == "opportunity":
        own = "(Do Not Modify) Opportunity"
    resolved = _resolve(entity)
    assert resolved[own][0] == "source_record_id", resolved[own]


def test_another_entitys_guid_is_refused_rather_than_used():
    """A contacts file's `(Do Not Modify) Account` identifies a company we
    cannot look up by hash. Refusing it with a reason beats mapping it to the
    account NAME, which is what used to happen."""
    resolved = _resolve("contact")
    field, reason = resolved["(Do Not Modify) Row Checksum"]
    assert field is None and reason
    # And the reason for the entity's own key is never needed — it is mapped.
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
    # `Modified On` in particular: importing another system's timestamp would
    # make this app's own audit trail lie.
    assert "audit trail" in _resolve("account")[
        "(Do Not Modify) Modified On"
    ][1]


# ── the columns that carry the migration ─────────────────────────────────────


def test_the_account_export_maps_what_it_should():
    r = _resolve("account")
    assert r["Account Name"][0] == "name"
    assert r["Main Phone"][0] == "phone"
    assert r["Industry"][0] == "industry"
    assert r["Owner"][0] == "owner_email"
    assert r["Region"][0] == "region"
    # The four "Address 1: <part>" columns are declared ALIASES, not fuzzy
    # guesses — they previously scored 0.92, high enough to propose and low
    # enough to read as uncertain.
    assert r["Address 1: Street 1"][0] == "address_street1"
    assert r["Address 1: City"][0] == "address_city"
    assert r["Address 1: State/Province"][0] == "address_state"
    assert r["Address 1: ZIP/Postal Code"][0] == "address_postal_code"


def test_currency_on_an_account_is_refused_because_there_is_no_such_field():
    """The org added a Currency column to the accounts sheet. `Account` has no
    currency field — `public_revenue_usd` states its unit in its name — so the
    honest answer is a refusal that says where currency DOES belong, not a
    silent drop."""
    field, reason = _resolve("account")["Currency"]
    assert field is None
    assert "no currency field" in reason
    # ...and it IS imported where money actually lives.
    assert _resolve("lead")["Currency"][0] == "currency"
    assert _resolve("opportunity")["Currency"][0] == "currency"


def test_the_contact_export_maps_the_person_and_their_company():
    r = _resolve("contact")
    assert r["First Name"][0] == "first_name"
    assert r["Last Name"][0] == "last_name"
    assert r["Email"][0] == "email"
    assert r["Business Phone"][0] == "phone"
    assert r["Company Name"][0] == "account_name"
    # Full Name is refused, not mapped: the file already gives First and Last
    # as their own columns, so mapping the combined one would either lose the
    # split or duplicate it.
    assert r["Full Name"][0] is None and r["Full Name"][1]
    # 1,771 of the 3,044 real contacts (58%) have no Company Name at all. That
    # is a DATA gap, not a mapping one — this only asserts the column is wired.


def test_the_lead_export_maps_its_own_vocabulary():
    r = _resolve("lead")
    assert r["Topic"][0] == "subject"
    assert r["Parent Account for lead"][0] == "account_name"
    assert r["Parent Contact for lead"][0] == "parent_contact_name"
    assert r["Status Reason"][0] == "status"
    assert r["Customer Need"][0] == "description"
    assert r["Est. Value"][0] == "estimated_value"
    # D365's lead "Name" is the PERSON's name, and mapping it to the lead's
    # subject would put a human's name where the opportunity's description
    # belongs. Refused with that explanation.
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
    # RD §H — what the deal ACTUALLY closed at, and it must NOT land in
    # `amount`. 141 of the 486 real rows carry a non-zero Actual Revenue, and
    # folding it into the estimate would destroy the number the forecast was
    # built on.
    assert r["Actual Revenue"][0] == "won_amount"
    assert r["Expected TCV"][0] != r["Actual Revenue"][0]


# ── Status means something different on every sheet ──────────────────────────


def test_status_resolves_per_entity_and_never_globally():
    """One header, four correct answers.

    A global refusal for "status" would silently WIN over the field catalogue
    and drop a lead's lifecycle — which the org explicitly ruled importable on
    2026-08-20. So the refusals that are only true for SOME entities live in
    their own per-entity map, and the global one stays free of them.
    """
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


# ── the lifecycle values themselves ──────────────────────────────────────────


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("New", "new"),
        ("Contacted", "attempting_contact"),
        # The spelling most D365 orgs actually ship, and it was REFUSED —
        # which lost the whole lead over a status label.
        ("Attempting to Contact", "attempting_contact"),
        ("Interested", "engaged"),
        ("Qualified", "qualified"),
        ("Lost", "disqualified"),
        # The three "gave up" reasons. This StaffMind records ONE terminal state and
        # the why belongs in Notes, so they fold — stated, not silent.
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
    """Blank means "the file does not say", and the lead keeps the stage its
    own lifecycle gives it (`new`, the column default). Refusing a blank would
    make an optional column mandatory."""
    assert parse_lead_status("") == (None, None)


def test_converted_stays_refused_and_says_why():
    """A conversion is not a LABEL — it is an account, a contact and an
    opportunity that exist. Writing the word without them leaves a record
    claiming a conversion that never happened, and the UI then links to an
    opportunity that is not there."""
    value, error = parse_lead_status("Converted")
    assert value is None
    assert error and "opportunity" in error.lower()


def test_an_unreadable_status_is_refused_rather_than_defaulted():
    """Naming the value beats importing the lead at a stage nobody chose."""
    value, error = parse_lead_status("Awaiting Legal Sign-off")
    assert value is None
    assert error and "Awaiting Legal Sign-off" in error
