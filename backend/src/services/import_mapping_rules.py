
from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import NamedTuple
from difflib import SequenceMatcher

SUGGEST_SCORE = 0.86
CONFIDENT_SCORE = 0.90

MIN_SHARED_TOKEN = 4


@dataclass(frozen=True)
class FieldSpec:

    field: str
    label: str
    kind: str
    required: bool = False
    aliases: tuple[str, ...] = ()
    hint: str = ""


def _source_key_fields(
    *,
    record_id_aliases: tuple[str, ...] = (),
    record_id_hint: str | None = None,
) -> tuple[FieldSpec, ...]:
    return (
        FieldSpec("source_system", "Source system", "text",
                  aliases=("source system", "origin system", "system of record",
                           "from system", "source staffmind", "legacy system",
                           "external system"),
                  hint="Which system this row came from (e.g. dynamics). Pairs "
                       "with Source record id to make a re-import safe - both or "
                       "neither, since one alone cannot identify anything. "
                       "Usually declared once for the whole file instead."),
        FieldSpec("source_record_id", "Source record id", "text",
                  aliases=("external id", "record id", "source id", "staffmind id",
                           "legacy id", "reference") + record_id_aliases,
                  hint=record_id_hint
                       or "Makes the import re-runnable without creating "
                          "duplicates."),
        FieldSpec("source_created_at", "Created in the source system", "date",
                  aliases=("created on", "createdon", "created",
                           "created date", "created at", "date created",
                           "creation date", "record created on"),
                  hint="When the OTHER system created this record. The record "
                       "is dated from this instead of from the import, so "
                       "ageing, date sorts and 'recently created' stay right. "
                       "An unreadable or future value is ignored rather than "
                       "failing the row."),
    )


_LEAD_FIELDS: tuple[FieldSpec, ...] = (
    FieldSpec("subject", "Subject", "text", required=True,
              aliases=("lead", "lead name", "title", "topic", "enquiry",
                       "inquiry", "summary", "requirement", "interest"),
              hint="What the lead is about. Required."),
    FieldSpec("company_name", "Company (net-new)", "text",
              aliases=("company", "company name", "organisation", "organization",
                       "org", "customer", "client", "business name", "employer",
                       "firm"),
              hint="For a company not yet in the CRM. Use EITHER this or Existing account."),
    FieldSpec("account_name", "Existing account", "text",
              aliases=("existing account", "account name", "account",
                       "staffmind account", "matched account",
                       "parent account for lead", "parent account",
                       "companyname", "account for lead"),
              hint="Created if we don't have it yet. Use EITHER this or Company."),
    FieldSpec("status", "Lead stage", "text",
              aliases=("lead status", "lead stage", "stage", "state",
                       "lifecycle", "lifecycle stage", "lead state",
                       "status reason", "statuscode", "status"),
              hint="New, Attempting contact, Engaged, Qualified or Disqualified. "
                   "Left blank a lead starts at New."),
    FieldSpec("mql_status", "MQL status", "text",
              aliases=("mql", "mql status", "marketing qualified",
                       "marketing qualification", "mql decision"),
              hint="Approved, Rejected, Pending or Not applicable. "
                   "Approving BOTH gates qualifies the lead."),
    FieldSpec("sql_status", "SQL status", "text",
              aliases=("sql", "sql status", "sales qualified",
                       "sales qualification", "sql decision"),
              hint="Approved, Rejected or Pending. A rejected gate closes "
                   "the lead."),
    FieldSpec("contact_first_name", "Contact first name", "text",
              aliases=("first name", "firstname", "given name", "fname",
                       "contact first", "forename")),
    FieldSpec("contact_last_name", "Contact last name", "text",
              aliases=("last name", "lastname", "surname", "family name",
                       "lname", "contact last")),
    FieldSpec("contact_email", "Contact email", "email",
              aliases=("email", "e mail", "email address", "mail", "work email",
                       "business email", "contact e mail")),
    FieldSpec("contact_phone", "Contact phone", "phone",
              aliases=("phone", "telephone", "mobile", "cell", "contact number",
                       "phone number", "mobile number", "tel", "mobile phone",
                       "business phone", "work phone")),
    FieldSpec("parent_contact_name", "Existing contact", "text",
              aliases=("parent contact for lead", "parent contact",
                       "primary contact", "contact name", "existing contact"),
              hint="An existing contact ON the account above, by full name. "
                   "Only valid on the existing-account branch; a name that "
                   "matches nobody (or two people) is left unset and reported "
                   "rather than guessed."),
    FieldSpec("contact_title", "Contact job title", "text",
              aliases=("title", "job title", "designation", "role", "position",
                       "job role")),
    FieldSpec("source_channel", "Source", "text",
              aliases=("source", "lead source", "lead source name",
                       "leadsourcecode", "origin", "channel",
                       "marketing source", "source of lead"),
              hint="Where the lead came from. A value we do not hold yet is "
                   "REGISTERED as a lead source on first use, so it stays "
                   "filterable and reportable. Blank rows fall back to the "
                   "Source you pick for the whole file."),
    FieldSpec("source_sub_channel", "Source detail", "text",
              aliases=("sub source", "source detail", "campaign",
                       "campaign name", "medium", "referrer", "utm source",
                       "lead source detail")),
    FieldSpec("region", "Region", "text",
              aliases=("territory", "geo", "geography", "location",
                       "market", "area", "zone")),
    FieldSpec("country", "Country", "text",
              aliases=("country", "country region", "address 1 country region",
                       "address1 country", "billing country"),
              hint="Not stored on a lead — used only to find the region when "
                   "no Region column is given. A country we cannot place "
                   "leaves the region blank rather than failing the row."),
    FieldSpec("estimated_value", "Estimated value", "decimal",
              aliases=("value", "amount", "deal value", "budget", "est value",
                       "estimated amount", "potential value", "expected value",
                       "revenue", "tcv")),
    FieldSpec("currency", "Currency", "currency",
              aliases=("ccy", "currency code", "curr")),
    FieldSpec("description", "Notes", "text",
              aliases=("notes", "comments", "remarks", "details", "note",
                       "additional information", "message",
                       "customer need", "description", "purchase process")),
    FieldSpec("owner_email", "Owner (email)", "email",
              aliases=("owner", "owner email", "lead owner", "lead owner email",
                       "sales owner", "assigned to", "assignee", "sales rep",
                       "rep email", "account manager", "salesperson",
                       "record owner"),
              hint="Must be an active StaffMind user. Wins over Owner (name)."),
    FieldSpec("owner_name", "Owner (name)", "text",
              aliases=("owner name", "lead owner name", "sales owner name",
                       "owner full name", "assigned to name", "rep",
                       "rep name", "salesperson name"),
              hint="Full name of an active StaffMind user. A name two users share is "
                   "refused rather than guessed."),
    *_source_key_fields(
        record_id_aliases=("lead id", "leadid", "do not modify lead"),
    ),
)

_ACCOUNT_FIELDS: tuple[FieldSpec, ...] = (
    FieldSpec("name", "Account name", "text", required=True,
              aliases=("account", "account name", "company", "company name",
                       "customer", "customer name", "client", "client name",
                       "organisation", "organization", "org", "business name",
                       "firm", "legal name"),
              hint="The company. Required."),
    FieldSpec("domain", "Website / domain", "text",
              aliases=("website", "web site", "url", "domain", "web",
                       "homepage", "site", "web address", "company website"),
              hint="acme.com or https://acme.com - either is fine. Listed "
                   "BEFORE Website URL on purpose: this is the indexed column "
                   "used to match companies, so a file with a single web "
                   "column fills the one that does the work."),
    FieldSpec("website", "Website URL", "text",
              aliases=("website url", "web url", "company url", "full url",
                       "web page", "webpage", "website address"),
              hint="Only needed when the file carries a domain AND a full URL "
                   "as separate columns - otherwise map Website / domain."),
    FieldSpec("country", "Country", "text",
              aliases=("country", "country code", "nation", "country name",
                       "hq country", "billing country",
                       "address 1 country region", "country region",
                       "address 1 country"),
              hint="Name or 2-letter code (United States or US)."),
    FieldSpec("region", "Region", "text",
              aliases=("region", "sales region", "territory", "geo",
                       "region name", "region code", "area"),
              hint="Must already exist in Settings, Regions."),
    FieldSpec("industry", "Industry", "text",
              aliases=("industry", "sector", "vertical", "industry name",
                       "line of business", "segment"),
              hint="Matched by name; a new industry is added to the shared list."),
    FieldSpec("revenue_band", "Revenue band", "text",
              aliases=("revenue", "annual revenue", "revenue band", "turnover",
                       "company size", "size", "arr", "band", "tier"),
              hint="Under 50M, 50M-250M, 250M-1B or Over 1B. A plain number "
                   "such as 120000000 lands in the band it falls in."),
    FieldSpec("phone", "Phone", "phone",
              aliases=("phone", "telephone", "tel", "main phone",
                       "phone number", "switchboard", "office phone",
                       "company phone"),
              hint="The company switchboard, not a person's mobile."),
    FieldSpec("employee_count", "Employees", "decimal",
              aliases=("employees", "employee count", "headcount", "staff",
                       "number of employees", "no of employees", "fte"),
              hint="A whole number. 1,200 and 1200 both read as 1200."),
    FieldSpec("public_revenue_usd", "Published revenue (USD)", "decimal",
              aliases=("public revenue", "published revenue", "reported revenue",
                       "revenue usd", "annual revenue usd", "revenue amount"),
              hint="The actual figure, where Revenue band is the bucket. "
                   "$1.2B, 1.2b and 1200000000 all read the same."),
    FieldSpec("ownership", "Ownership", "text",
              aliases=("ownership", "ownership type", "public private",
                       "company type", "entity type"),
              hint="Public, Private, PE-backed - stored as given."),
    FieldSpec("address_street1", "Address line 1", "text",
              aliases=("address", "address 1", "address line 1", "street",
                       "street address", "address1", "billing street",
                       "address 1 street 1")),
    FieldSpec("address_street2", "Address line 2", "text",
              aliases=("address 2", "address line 2", "address2", "suite",
                       "unit", "floor", "address 1 street 2")),
    FieldSpec("address_city", "City", "text",
              aliases=("city", "town", "billing city", "address city",
                       "locality",
                       "address 1 city")),
    FieldSpec("address_state", "State / province", "text",
              aliases=("state", "province", "region state", "county",
                       "billing state", "state province",
                       "address 1 state province", "address 1 state")),
    FieldSpec("address_postal_code", "Postal code", "text",
              aliases=("zip", "zip code", "postal code", "postcode",
                       "post code", "billing zip", "address 1 zip postal code",
                       "address 1 postal code")),
    FieldSpec("description", "Description", "text",
              aliases=("description", "notes", "about", "summary", "comments",
                       "company description", "overview")),
    FieldSpec("agreement_status", "Agreement", "text",
              aliases=("agreement", "agreement status", "relationship",
                       "msa status", "staffing agreement", "client agreement"),
              hint="Staffing accounts only. MSA in place, Previously pursued, "
                   "Personal connect or No agreement yet. Refused on a "
                   "Services import."),
    FieldSpec("agreement_date", "MSA signed", "date",
              aliases=("msa signed", "msa signed date", "msa signed on",
                       "msa start", "msa start date", "agreement date",
                       "agreement signed", "agreement start date"),
              hint="YYYY-MM-DD. Only with Agreement = MSA in place."),
    FieldSpec("agreement_end_date", "MSA ends", "date",
              aliases=("msa ends", "msa end", "msa end date", "msa expires",
                       "msa expiry", "msa expiry date", "agreement ends",
                       "agreement end", "agreement end date",
                       "agreement expiry"),
              hint="YYYY-MM-DD. Only with Agreement = MSA in place; it cannot "
                   "be before the signed date."),
    FieldSpec("owner_email", "Owner (email)", "email",
              aliases=("owner", "owner email", "account owner",
                       "account owner email", "sales owner", "am",
                       "account manager", "assigned to", "record owner"),
              hint="Must be an active StaffMind user. Wins over Owner (name)."),
    FieldSpec("owner_name", "Owner (name)", "text",
              aliases=("owner name", "account owner name", "sales owner name",
                       "owner full name", "assigned to name", "rep", "rep name"),
              hint="Full name of an active StaffMind user. A name two users share is "
                   "refused rather than guessed."),
    *_source_key_fields(
        record_id_aliases=("account id", "accountid", "do not modify account"),
        record_id_hint=(
            "The company's id in the source system. Without it the only "
            "account dedup is a name comparison that ignores soft-deleted "
            "rows, so a re-upload can build a live twin of an account "
            "somebody deliberately removed."
        ),
    ),
)

_CONTACT_FIELDS: tuple[FieldSpec, ...] = (
    FieldSpec("first_name", "First name", "text",
              aliases=("first", "first name", "given name", "forename",
                       "fname", "firstname", "given"),
              hint="Optional. A contact needs a first name, a last name or an "
                   "email — not all three."),
    FieldSpec("last_name", "Last name", "text",
              aliases=("last", "last name", "surname", "family name",
                       "lname", "lastname", "second name"),
              hint="Optional. A contact needs a first name, a last name or an "
                   "email — not all three."),
    FieldSpec("email", "Email", "email",
              aliases=("email", "email address", "e-mail", "mail",
                       "work email", "business email", "primary email",
                       "contact email"),
              hint="The contact's identity key - a repeat email is skipped, "
                   "never duplicated."),
    FieldSpec("account_name", "Account", "text",
              aliases=("account", "account name", "company", "company name",
                       "customer", "client", "employer", "organisation",
                       "organization", "org"),
              hint="Optional. Blank imports the person with no company - note "
                   "an unparented contact is not visible to region-scoped "
                   "users, since it has no account to take a region from. A "
                   "company we do not hold is refused, not created."),
    FieldSpec("phone", "Phone", "phone",
              aliases=("phone", "mobile", "mobile number", "telephone", "tel",
                       "phone number", "work phone", "contact number", "cell",
                       "cell phone", "direct dial",
                       "business phone", "telephone 1", "mobile phone"),
              hint="Stored as given."),
    FieldSpec("title", "Job title", "text",
              aliases=("title", "job title", "role", "position",
                       "designation", "job role", "job", "function"),
              hint="Stored as given."),
    FieldSpec("linkedin_url", "LinkedIn", "text",
              aliases=("linkedin", "linkedin url", "linkedin profile",
                       "li url", "social profile", "profile url"),
              hint="Stored as given."),
    FieldSpec("notes", "Notes", "text",
              aliases=("notes", "note", "comments", "comment", "remarks",
                       "details", "background", "about",
                       "additional information",
                       "description"),
              hint="Standing context about the person, stored as given. Not "
                   "an activity: importing notes records what you know, and "
                   "never counts as having contacted anybody."),
    FieldSpec("owner_email", "Owner (email)", "email",
              aliases=("owner", "owner email", "contact owner", "sales owner",
                       "assigned to", "record owner"),
              hint="Must be an active StaffMind user. Wins over Owner (name)."),
    FieldSpec("owner_name", "Owner (name)", "text",
              aliases=("owner name", "contact owner name", "sales owner name",
                       "owner full name", "assigned to name", "rep", "rep name"),
              hint="Full name of an active StaffMind user."),
    *_source_key_fields(
        record_id_aliases=("contact id", "contactid", "do not modify contact"),
        record_id_hint=(
            "The person's id in the source system. Contact dedup otherwise "
            "keys on EMAIL, which is optional - so two genuinely different "
            "\"John Smith\" at one account collapse into a single row."
        ),
    ),
)

_OPPORTUNITY_FIELDS: tuple[FieldSpec, ...] = (
    FieldSpec("name", "Opportunity name", "text", required=True,
              aliases=("opportunity", "opportunity name", "deal", "deal name",
                       "title", "subject", "pursuit", "engagement name",
                       "topic"),
              hint="What the deal is called. Required."),
    FieldSpec("account_name", "Account", "text", required=True,
              aliases=("account", "account name", "company", "company name",
                       "customer", "client", "organisation", "organization",
                       "potential customer", "parent account", "customer name"),
              hint="Must already exist, or be imported first. Required."),
    FieldSpec("amount", "Amount (TCV)", "decimal",
              aliases=("amount", "value", "tcv", "total contract value",
                       "budget", "deal value", "deal size", "revenue",
                       "opportunity value", "contract value", "estimated value",
                       "expected revenue", "est value",
                       "expected tcv", "est revenue", "budget amount"),
              hint="Read after the currency symbol and separators are stripped "
                   "- $150,000.00 becomes 150000."),
    FieldSpec("currency", "Currency", "currency",
              aliases=("currency", "currency code", "ccy", "iso currency",
                       "transaction currency"),
              hint="3-letter code. Defaults to USD when blank."),
    FieldSpec("stage", "Stage", "text",
              aliases=("stage", "sales stage", "deal stage", "pipeline stage",
                       "phase", "sales phase"),
              hint="Qualify, Develop, Propose or Close. Won and Lost are "
                   "OUTCOMES, not stages: import those as Close and close the "
                   "deal in the CRM so the governance rules run."),
    FieldSpec("expected_close_date", "Expected close date", "date",
              aliases=("close date", "expected close", "expected close date",
                       "estimated close date", "target close", "close",
                       "decision date", "est close date"),
              hint="YYYY-MM-DD. A d/m/yyyy value is refused rather than "
                   "guessed - a close date a century out is worse than a "
                   "refused row."),
    FieldSpec("probability", "Probability %", "decimal",
              aliases=("probability", "win probability", "likelihood",
                       "prob", "chance", "win rate"),
              hint="0-100. Blank reads as 0."),
    FieldSpec("region", "Region", "text",
              aliases=("region", "sales region", "territory", "geo", "area"),
              hint="Must already exist in Settings, Regions."),
    FieldSpec("country", "Country", "text",
              aliases=("country", "country region", "address 1 country region",
                       "address1 country", "billing country"),
              hint="Not stored on a deal — used only to find the region when "
                   "neither a Region column nor the account supplies one."),
    FieldSpec("heat", "Heat", "text",
              aliases=("heat", "rating", "temperature", "deal heat",
                       "opportunity rating"),
              hint="Sizzling, Hot, Warm, Cold or Comatose. Dynamics writes "
                   "Hot / Warm / Cold, which land unchanged."),
    FieldSpec("close_outcome", "Outcome", "text",
              aliases=("outcome", "status", "close outcome", "result",
                       "won lost", "final outcome"),
              hint="Won, Lost or Open. Set DIRECTLY under import authority - "
                   "importing 500 historical wins must not fire 500 live "
                   "account activations and delivery handoffs."),
    FieldSpec("actual_close_date", "Actual close date", "date",
              aliases=("actual close date", "closed on", "date closed",
                       "actual close", "won date"),
              hint="When the deal ACTUALLY closed. Without it a closed row is "
                   "dated from its EXPECTED close, which files the revenue in "
                   "the wrong fiscal period."),
    FieldSpec("won_amount", "Closed amount", "decimal",
              aliases=("actual revenue", "won amount", "closed amount",
                       "final amount", "actual value", "closed value",
                       "revenue actual"),
              hint="What the deal actually closed at, kept SEPARATE from "
                   "Amount (TCV) - the pursuit estimate must survive the "
                   "close, or \"what did we think\" versus \"what did we win\" "
                   "can never be compared again."),
    FieldSpec("service_offering", "Service offering", "text",
              aliases=("service offering", "offering", "service", "product",
                       "practice", "solution", "line of business", "lob"),
              hint="Matched by name; an unknown one lands under "
                   "Migrated - Unspecified rather than failing the row."),
    FieldSpec("engagement_type", "Engagement type", "text",
              aliases=("engagement type", "engagement", "contract type",
                       "delivery model", "billing type", "commercial model",
                       "deal type"),
              hint="Time and materials, Fixed bid, Managed services or "
                   "Mixed. An unrecognised model REFUSES the row naming what "
                   "is accepted, rather than importing the deal with no "
                   "commercial model at all."),
    FieldSpec("owner_email", "Owner (email)", "email",
              aliases=("owner", "owner email", "deal owner",
                       "opportunity owner", "sales owner", "assigned to",
                       "record owner", "account executive"),
              hint="Must be an active StaffMind user. Wins over Owner (name)."),
    FieldSpec("owner_name", "Owner (name)", "text",
              aliases=("owner name", "deal owner name", "sales owner name",
                       "owner full name", "assigned to name", "rep", "rep name"),
              hint="Full name of an active StaffMind user."),
    *_source_key_fields(
        record_id_aliases=(
            "opportunity id", "deal id", "do not modify opportunity",
        ),
        record_id_hint=(
            "The deal's id in the source system. With Source system, a "
            "re-upload lands as \"already here\" instead of a second deal - "
            "and double-counted pipeline is a revenue bug, not a tidiness one."
        ),
    ),
)


FIELD_CATALOG: dict[str, tuple[FieldSpec, ...]] = {
    "account": _ACCOUNT_FIELDS,
    "contact": _CONTACT_FIELDS,
    "lead": _LEAD_FIELDS,
    "opportunity": _OPPORTUNITY_FIELDS,
}

SOURCE_IS_SET_PER_IMPORT = "source_channel"


NOT_IMPORTABLE: dict[str, str] = {
    "mql score": "Recorded when the MQL gate is scored, not on import.",
    "score": "Recorded when the MQL gate is scored, not on import.",
    "bant": "Captured on the lead's own qualification checklist.",
    "has promise": "Set on the deal, not on import.",
    "created": "The app stamps when the record was created.",
    "created at": "The app stamps when the record was created.",
    "first contact": "Stamped when the first activity is logged against the lead.",

    "contact": "Split this into first and last name columns to import the person.",
    "do not modify row checksum": (
        "A Dynamics change-tracking hash. It identifies nothing in this StaffMind "
        "and there is no field to put it in."
    ),
    "do not modify modified on": (
        "When Dynamics last changed the row. `updated_at` is stamped by this "
        "app when IT changes a record, so importing another system's "
        "timestamp would make the audit trail lie."
    ),
    "do not modify account": (
        "This is the ACCOUNT's id in Dynamics. Import it on the accounts "
        "file, where it makes that import re-runnable; here it identifies "
        "nothing. To attach this row to a company, map its company NAME."
    ),
    "do not modify contact": (
        "This is the CONTACT's id in Dynamics. Import it on the contacts "
        "file; here it identifies nothing."
    ),
    "do not modify lead": (
        "This is the LEAD's id in Dynamics. Import it on the leads file; "
        "here it identifies nothing."
    ),
    "do not modify opportunity": (
        "This is the OPPORTUNITY's id in Dynamics. Import it on the "
        "opportunities file; here it identifies nothing."
    ),
    "middle name": (
        "There is no middle-name field on a contact or a lead. Fold it into "
        "the first name if you need it kept."
    ),
    "full name": (
        "Split into First name and Last name — which the Dynamics export "
        "already gives you as their own columns."
    ),
    "name": (
        "Ambiguous on a lead export: this is the PERSON's name in Dynamics. "
        "Map Contact first name and Contact last name instead, so the person "
        "and the lead's own subject stay separate."
    ),
    "created by": (
        "Who created the row in the other system. This StaffMind records an OWNER "
        "(map that) and stamps its own creator; a foreign username would "
        "match nobody here."
    ),
    "sales person": (
        "This StaffMind has one responsible user per record — map it to Owner. A "
        "second, differently-named person field would have nowhere to go."
    ),
    "qualified by": (
        "The MQL/SQL gates record WHO approved them and WHEN, and the "
        "importer stamps the uploader. A name in a spreadsheet cannot stand "
        "in for an approval that never happened here."
    ),
    "account relationship type": (
        "There is no relationship-type field on a lead. If it matters, it "
        "belongs in Notes."
    ),
    "referring entity": (
        "No such field. The channel a lead arrived through is the Source, "
        "chosen once for the whole file."
    ),
    "currency": (
        "There is no currency field on an account or a contact - "
        "`public_revenue_usd` states its unit in its name. Currency belongs "
        "on the records that hold money: a lead's estimated value and an "
        "opportunity's amount, where this file's Currency column IS imported."
    ),
}


NOT_IMPORTABLE_BY_ENTITY: dict[str, dict[str, str]] = {
    "account": {
        "address 1 street 3": (
            "There are two address lines on an account here, not three. Fold "
            "it into Address 1: Street 2 if you need it kept."
        ),
        "address 2 street 1": (
            "An account holds ONE address. Dynamics' second address block has "
            "no field here — export Address 1 only."
        ),
        "address 2 street 2": (
            "An account holds ONE address. Dynamics' second address block has "
            "no field here — export Address 1 only."
        ),
        "address 1 county": (
            "County is not the city and not the state/province, and guessing "
            "which would put it in the wrong line of an address. Map it to "
            "State/Province yourself if that is what it means to you."
        ),
        "status": (
            "This StaffMind has no active/inactive flag an import may set. An "
            "account is deactivated deliberately, in the app - and Dynamics "
            "\"Active\" cannot be read as \"active customer\", which is a "
            "status earned by a won deal."
        ),
    },
    "contact": {
        "status": (
            "Contacts here have no active/inactive concept, so there is "
            "nothing for this column to set."
        ),
    },
}


def not_importable_reason(
    header: str, entity_type: str | None = None,
) -> str | None:
    key = normalise_header(header)
    universal = NOT_IMPORTABLE.get(key)
    if universal is not None:
        return universal
    if entity_type is None:
        return None
    return NOT_IMPORTABLE_BY_ENTITY.get(entity_type, {}).get(key)


_LEAD_STATUS_ALIASES: dict[str, str] = {
    "new": "new", "open": "new", "not contacted": "new",
    "attempting contact": "attempting_contact", "attempting": "attempting_contact",
    "contacted": "attempting_contact", "contacting": "attempting_contact",
    "engaged": "engaged", "nurturing": "engaged", "in conversation": "engaged",
    "qualified": "qualified", "sales qualified": "qualified",
    "disqualified": "disqualified", "unqualified": "disqualified",
    "rejected": "disqualified", "lost": "disqualified", "closed": "disqualified",
    "attempting to contact": "attempting_contact",
    "interested": "engaged",
    "cannot contact": "disqualified",
    "no longer interested": "disqualified",
    "canceled": "disqualified", "cancelled": "disqualified",
}

_GATE_ALIASES: dict[str, str] = {
    "approved": "approved", "approve": "approved", "accepted": "approved",
    "pass": "approved", "passed": "approved",
    "rejected": "rejected", "reject": "rejected", "declined": "rejected",
    "fail": "rejected", "failed": "rejected",
    "pending": "pending", "pending review": "pending", "awaiting review": "pending",
    "open": "pending", "in review": "pending",
    "not applicable": "not_applicable", "n a": "not_applicable",
    "na": "not_applicable", "none": "not_applicable", "skipped": "not_applicable",
    "agent recommended": "agent_recommended", "recommended": "agent_recommended",
}

CONVERTED_NOT_IMPORTABLE = (
    "Converted is not a stage a file can set - a converted lead means a real "
    "opportunity exists. Import the opportunity instead (its own importer sets "
    "the historical stage), or mark this row Qualified."
)


def parse_lead_status(raw: str) -> tuple[str | None, str | None]:
    key = normalise_header(raw)
    if not key:
        return None, None
    if key == "converted":
        return None, CONVERTED_NOT_IMPORTABLE
    value = _LEAD_STATUS_ALIASES.get(key)
    if value is None:
        return None, (
            f"Unrecognised lead stage: {raw.strip()!r}. Use New, Attempting "
            "contact, Engaged, Qualified or Disqualified."
        )
    return value, None


def parse_gate_status(raw: str, *, gate: str) -> tuple[str | None, str | None]:
    key = normalise_header(raw)
    if not key:
        return None, None
    value = _GATE_ALIASES.get(key)
    if value is None:
        return None, (
            f"Unrecognised {gate} status: {raw.strip()!r}. Use Approved, "
            "Rejected, Pending or Not applicable."
        )
    if gate == "SQL" and value in ("not_applicable", "agent_recommended"):
        return None, (
            f"{raw.strip()!r} is not an SQL decision - the sales gate is "
            "Approved, Rejected or Pending."
        )
    return value, None


SUBJECT_JOIN = " — "

SUBJECT_MAX = 500


class ComposedSubject(NamedTuple):

    subject: str
    original: str
    anchor: str | None
    anchor_kind: str | None


def compose_lead_subject(row: Mapping[str, Any]) -> ComposedSubject:
    topic = str(row.get("subject") or "").strip()
    if not topic:
        return ComposedSubject("", "", None, None)

    first = str(row.get("contact_first_name") or "").strip()
    last = str(row.get("contact_last_name") or "").strip()
    person = " ".join(p for p in (first, last) if p)
    if not person:
        person = str(row.get("parent_contact_name") or "").strip()
    company = (
        str(row.get("account_name") or "").strip()
        or str(row.get("company_name") or "").strip()
    )

    anchor, kind = (person, "person") if person else (
        (company, "company") if company else (None, None)
    )
    if not anchor:
        return ComposedSubject(topic[:SUBJECT_MAX], topic, None, None)

    if anchor.lower() in topic.lower():
        return ComposedSubject(topic[:SUBJECT_MAX], topic, anchor, kind)

    composed = f"{topic}{SUBJECT_JOIN}{anchor}"[:SUBJECT_MAX].strip()
    return ComposedSubject(composed, topic, anchor, kind)


def normalise_header(raw: str) -> str:
    s = (raw or "").strip().lower()
    s = re.sub(r"[‘’“”]", "", s)
    s = re.sub(r"^\(\s*do\s+not\s+modify\s*\)\s*", "do not modify ", s)
    s = re.sub(r"\(.*?\)", " ", s)
    s = re.sub(r"[^a-z0-9]+", " ", s)
    s = re.sub(r"\b(required|mandatory|optional)\b", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _score(a: str, b: str) -> float:
    return SequenceMatcher(None, a, b).ratio()


@dataclass(frozen=True)
class Suggestion:

    header: str
    field: str | None
    score: float
    basis: str

    @property
    def confident(self) -> bool:
        return self.field is not None and self.score >= CONFIDENT_SCORE


def suggest_mapping(headers: list[str], entity_type: str) -> list[Suggestion]:
    specs = FIELD_CATALOG.get(entity_type, ())
    if not specs:
        return [Suggestion(h, None, 0.0, "none") for h in headers]

    canonical = {s.field for s in specs}
    alias_index: dict[str, str] = {}
    for s in specs:
        alias_index[normalise_header(s.field)] = s.field
        alias_index.setdefault(normalise_header(s.label), s.field)
        for a in s.aliases:
            alias_index.setdefault(normalise_header(a), s.field)

    staged: list[tuple[str, str | None, float, str]] = []
    for h in headers:
        key = normalise_header(h)
        if h in canonical:
            staged.append((h, h, 1.0, "exact"))
            continue
        hit = alias_index.get(key)
        if hit is not None:
            basis = "exact" if key == normalise_header(hit) else "alias"
            staged.append((h, hit, 1.0, basis))
            continue
        best, best_score = None, 0.0
        key_tokens = {t for t in key.split() if len(t) >= MIN_SHARED_TOKEN}
        for s in specs:
            for c in (s.field, s.label, *s.aliases):
                cand = normalise_header(c)
                if key_tokens.isdisjoint(
                    {t for t in cand.split() if len(t) >= MIN_SHARED_TOKEN}
                ):
                    continue
                sc = _score(key, cand)
                if sc > best_score:
                    best, best_score = s.field, sc
        if best is not None and best_score >= SUGGEST_SCORE:
            staged.append((h, best, round(best_score, 3), "fuzzy"))
        else:
            staged.append((h, None, 0.0, "none"))

    order = {h: i for i, h in enumerate(headers)}
    claimed: set[str] = set()
    resolved: dict[str, Suggestion] = {}
    for header, field, score, basis in sorted(
        staged, key=lambda t: (-t[2], order[t[0]])
    ):
        if field is not None and field in claimed:
            resolved[header] = Suggestion(header, None, 0.0, "none")
            continue
        if field is not None:
            claimed.add(field)
        resolved[header] = Suggestion(header, field, score, basis)

    return [resolved[h] for h in headers]


def template_headers(entity_type: str) -> tuple[str, ...]:
    specs = FIELD_CATALOG.get(entity_type, ())
    return tuple(
        [f.field for f in specs if f.required]
        + [f.field for f in specs if not f.required]
    )


def required_fields(entity_type: str) -> tuple[str, ...]:
    return tuple(s.field for s in FIELD_CATALOG.get(entity_type, ()) if s.required)


def missing_required(mapping: dict[str, str], entity_type: str) -> tuple[str, ...]:
    mapped = {f for f in mapping.values() if f}
    return tuple(f for f in required_fields(entity_type) if f not in mapped)


def unmapped_headers(mapping: dict[str, str], headers: list[str]) -> tuple[str, ...]:
    return tuple(h for h in headers if not mapping.get(h))
