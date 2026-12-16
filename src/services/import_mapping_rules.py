"""Pure column-mapping rules for bulk import - no DB, no I/O, no LLM.

WHY THIS EXISTS. `BulkImportService.upload_csv` demands EXACT canonical headers
and rejects the whole file when one is missing (`_REQUIRED_HEADERS`). That is
fine for a file this product generated and useless for a file a customer sends:
their column is "First Name", ours is `contact_first_name`, and the upload fails
before anyone sees a row. This module maps THEIR headers onto OUR canonical ones
so the existing importer can do its job unchanged.

DESIGN RULES
  * Entity-generic. The catalogue is keyed by entity_type and every function
    takes it, so Opportunities / Accounts / Contacts inherit the whole mechanism
    once their specs are filled in - the reuse the org asked for is structural,
    not a promise.
  * The canonical names here are exactly what the committer already consumes
    (`_commit_lead` and friends). Nothing is invented: a field the importer
    cannot act on has no business appearing in a mapping UI.
  * Deterministic and explainable. Every suggestion carries HOW it was reached
    (exact / alias / fuzzy) and a score. There is no model call, nothing is
    labelled AI, and a heuristic is never dressed up as one (CLAUDE.md rule 3).
  * Suggestions are never silently authoritative. `suggest_mapping` proposes and
    the human confirms; anything below CONFIDENT_SCORE must be shown as
    unconfirmed rather than pre-selected.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import NamedTuple
from difflib import SequenceMatcher

# A fuzzy match at or above SUGGEST_SCORE is offered; at or above
# CONFIDENT_SCORE it may be pre-selected. Two thresholds because "probably the
# title column" and "certainly the email column" must not look identical.
SUGGEST_SCORE = 0.86
CONFIDENT_SCORE = 0.90

#: A fuzzy match ALSO has to share a real word with the candidate. Character
#: similarity alone is not evidence of shared meaning: the lead export's
#: "Source" column scored 0.80 against `source_record_id`, which would have
#: filed the lead's source into the idempotency key. Requiring a shared token of
#: at least this length kills that whole class of confident nonsense.
#:
#: The bias is deliberate: an unmapped column is a question the user answers in
#: one click, while a wrongly mapped column silently files data in the wrong
#: field and nobody notices until it is reported as data loss.
MIN_SHARED_TOKEN = 4


@dataclass(frozen=True)
class FieldSpec:
    """One importable field.

    `field` is the canonical header the existing importer understands, so a
    mapped file means exactly what a hand-prepared one would.
    """

    field: str
    label: str
    kind: str  # text | email | phone | date | decimal | currency
    #: Required for EVERY row of this entity. Branch-conditional requirements
    #: (a lead needs account_name OR company_name) are NOT expressed here: they
    #: live in the service's own branch check, which already refuses an
    #: ambiguous row, and restating the rule here would let the two drift.
    required: bool = False
    aliases: tuple[str, ...] = ()
    #: Shown in the UI so a user can tell two similar fields apart.
    hint: str = ""


#: The import PROVENANCE pair, offered on all four entities.
#:
#: One declaration rather than four (rule 12): it was already copied verbatim
#: into the lead and opportunity catalogues, and accounts and contacts had it
#: nowhere at all — so the mapping screen could not offer the very column that
#: makes an account or contact import re-runnable. Migration 0072 gave those
#: two tables the columns; this is what lets a file reach them.
#:
#: `source_system` is offered per row but is normally DECLARED once for the
#: whole upload instead (the `source_system` form field), because it is a
#: property of the file: every row in a D365 export came from D365. A per-row
#: column still wins where a genuine multi-source consolidation file has one.
#:
#: `entity_aliases` lets a catalogue add its own record-id spellings without
#: re-declaring the shared ones — the opportunity export says "Deal id", the
#: account export says "(Do Not Modify) Account".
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
        # WHEN the other system created the record. Defined here so all four
        # entities get the identical field rather than four copies that drift
        # on what "created" means — the same reason the source key pair lives
        # here. An IMPORT may set this; nothing else may, and it is in no
        # `*Create` schema (tombstone: tests/test_import_backdating.py).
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


#: Lead fields, ordered the way a person reads a spreadsheet: what, who, where.
_LEAD_FIELDS: tuple[FieldSpec, ...] = (
    FieldSpec("subject", "Subject", "text", required=True,
              aliases=("lead", "lead name", "title", "topic", "enquiry",
                       "inquiry", "summary", "requirement", "interest"),
              hint="What the lead is about. Required."),
    FieldSpec("company_name", "Company (net-new)", "text",
              aliases=("company", "company name", "organisation", "organization",
                       "org", "customer", "client", "business name", "employer",
                       "firm"),
              hint="For a company not yet in the StaffMind. Use EITHER this or Existing account."),
    FieldSpec("account_name", "Existing account", "text",
              aliases=("existing account", "account name", "account",
                       "staffmind account", "matched account",
                       # D365 lead export
                       "parent account for lead", "parent account",
                       "companyname", "account for lead"),
              hint="Created if we don't have it yet. Use EITHER this or Company."),
    FieldSpec("status", "Lead stage", "text",
              aliases=("lead status", "lead stage", "stage", "state",
                       "lifecycle", "lifecycle stage", "lead state",
                       # D365 calls the lifecycle column "Status Reason";
                       # plain "Status" there is Open/Qualified/Disqualified,
                       # which is a narrower thing and is refused separately.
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
              # "mobile phone" / "business phone" are the real Dynamics
              # headers and neither matched: "mobile" and "phone" were both
              # aliases, the two-word forms were not, and fuzzy did not reach
              # them. A lead has ONE phone field, so whichever column is
              # exported lands in it -- exporting both means one loses the
              # race, which is the org's choice to make, not a silent one.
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
              # COUNTRY ALIASES REMOVED 2026-11-17 (pending.md §5).
              #
              # They were added 2026-09-09 because Dynamics has no Region
              # field, only `Address 1: Country/Region`, and the org's regions
              # are its countries — so that column was pointed straight at
              # `region`. That made a GEOGRAPHY behave like a STATED territory,
              # and the two are governed differently on purpose: a stated
              # region that does not resolve is REFUSED, because the file
              # asserted something specific we could not honour. A country is a
              # fact about where the company is; failing a row over it is not.
              #
              # Measured on the org's own export: `USA` resolves to nothing
              # (the region is coded `US` and named `United States`, and this
              # lookup matches code or name only), so 36 lead rows passed the
              # PREVIEW and failed at COMMIT — the preview-contradicts-commit
              # defect this importer is otherwise careful about. The same cell
              # on an ACCOUNT worked, because that path canonicalises the
              # country first. Same spreadsheet, two outcomes, decided by which
              # entity was importing.
              #
              # `country` now has its own spec below and only DERIVES the
              # region, resolve-or-blank. `region` keeps its meaning: named and
              # unheld is still a refusal.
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
                       # D365 lead export — the customer's stated requirement
                       "customer need", "description", "purchase process")),
    FieldSpec("owner_email", "Owner (email)", "email",
              aliases=("owner", "owner email", "lead owner", "lead owner email",
                       "sales owner", "assigned to", "assignee", "sales rep",
                       "rep email", "account manager", "salesperson",
                       "record owner"),
              hint="Must be an active StaffMind user. Wins over Owner (name)."),
    # `_resolve_owner_id` has always accepted a NAME as well as an address, but
    # the catalogue only offered the email field — so "Lead Owner Name", the
    # commonest owner header in a real export, mapped to nothing.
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

#: Account fields, ordered the way a person reads a company record: who they
#: are, then where, then how big, then whose it is.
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
              # "address 1 country region" is Dynamics' own header and it
              # matched NOTHING, so the country simply did not import. It was
              # not worth aliasing while the column was String(2) — a full
              # name would have refused the row — but since 0074 the column
              # holds the NAME, so the export's own column now lands.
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
              # UAT fix 2026-08-25: industry is a catalog now, so this column
              # is matched by NAME rather than stored verbatim. Unlike `region`
              # (which must already exist), an unrecognised industry is ADDED
              # to the shared list — the catalog is user-extensible by design,
              # and failing a whole account row over a descriptive attribute
              # would be worse than adopting the name the file supplied.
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
              # "address 1 street 2" is Dynamics' own header and it MUST be
              # exact here: without it the fuzzy matcher scored it against
              # `address_street1`'s "address 1 street 1" and won CONFIDENTLY,
              # so exporting both street columns put line 2 into line 1 (or
              # dropped it, whichever lost the race for the field) and said
              # nothing. A mis-map is worse than no map.
              aliases=("address 2", "address line 2", "address2", "suite",
                       "unit", "floor", "address 1 street 2")),
    FieldSpec("address_city", "City", "text",
              aliases=("city", "town", "billing city", "address city",
                       "locality",
                       # D365 stamps its address blocks "Address 1: <part>".
                       # Declared rather than left to fuzzy matching, which
                       # scored these at 0.92 — high enough to propose and low
                       # enough to look like a guess.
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
    # The Staffing agreement (0098). The Staffing account form has always
    # carried these three, and the importer offered none of them — so every
    # imported Staffing account arrived as "No agreement yet" and was fixed by
    # hand, one at a time. Parsed by `bulk_import_service._agreement`, which
    # also refuses a value on a SERVICES import (agreement is Staffing-only).
    # "Agreement" / "Agreement Ends" are the Staffing accounts export's own
    # headers, so an exported file imports back.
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

#: Contact fields - the person, their company, then how to reach them.
_CONTACT_FIELDS: tuple[FieldSpec, ...] = (
    # NEITHER is required on its own since 0075: Dynamics requires only a last
    # name, so a real export has rows with the first name blank, and a file may
    # not carry a First Name column at all. What IS required is ONE of first
    # name / last name / email — enforced per ROW (the preview reports it, and
    # `ContactService.create` refuses it), because that is a fact about a row
    # rather than about the file's columns. Marking the pair `required=True`
    # made it a FILE-level demand, which refused an export that identified
    # every one of its people perfectly well.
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
              # NOT required since 2026-09-08: 58% of a real Dynamics contact
              # export (1,771 of 3,044) has no Company Name at all, and
              # refusing those rows dropped people the org actually has on
              # file. `contacts.account_id` has been nullable since 0065.
              #
              # A BLANK cell means "no company on record" and imports. A cell
              # that NAMES a company we do not hold is still REFUSED -- the
              # file asserted a link, and silently unparenting the contact
              # would discard a fact it stated.
              hint="Optional. Blank imports the person with no company - note "
                   "an unparented contact is not visible to region-scoped "
                   "users, since it has no account to take a region from. A "
                   "company we do not hold is refused, not created."),
    FieldSpec("phone", "Phone", "phone",
              aliases=("phone", "mobile", "mobile number", "telephone", "tel",
                       "phone number", "work phone", "contact number", "cell",
                       "cell phone", "direct dial",
                       # D365 contact export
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
    # Aliases follow the lead and account `description` specs, which already
    # answer to "notes" / "comments" / "remarks" — a contacts file exported
    # from the same system uses the same words, and a header the mapper does
    # not recognise is a column somebody has to wire up by hand every import.
    FieldSpec("notes", "Notes", "text",
              aliases=("notes", "note", "comments", "comment", "remarks",
                       "details", "background", "about",
                       "additional information",
                       # D365 contact export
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

#: Opportunity fields - the deal, its company, its money, its date.
_OPPORTUNITY_FIELDS: tuple[FieldSpec, ...] = (
    FieldSpec("name", "Opportunity name", "text", required=True,
              aliases=("opportunity", "opportunity name", "deal", "deal name",
                       "title", "subject", "pursuit", "engagement name",
                       # D365 opportunity export
                       "topic"),
              hint="What the deal is called. Required."),
    FieldSpec("account_name", "Account", "text", required=True,
              aliases=("account", "account name", "company", "company name",
                       "customer", "client", "organisation", "organization",
                       # D365 opportunity export
                       "potential customer", "parent account", "customer name"),
              hint="Must already exist, or be imported first. Required."),
    FieldSpec("amount", "Amount (TCV)", "decimal",
              aliases=("amount", "value", "tcv", "total contract value",
                       "budget", "deal value", "deal size", "revenue",
                       "opportunity value", "contract value", "estimated value",
                       "expected revenue", "est value",
                       # D365 opportunity export. NOTE "Actual Revenue" is
                       # deliberately NOT here — that is the amount the deal
                       # CLOSED at, which is its own field (won_amount) and
                       # must never overwrite the pursuit estimate.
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
                   "deal in the StaffMind so the governance rules run."),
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
              # Country aliases removed 2026-11-17 — see the lead catalogue's
              # `region` for the reasoning and the measured cost. A stated
              # region that does not resolve is still a refusal.
              aliases=("region", "sales region", "territory", "geo", "area"),
              hint="Must already exist in Settings, Regions."),
    FieldSpec("country", "Country", "text",
              aliases=("country", "country region", "address 1 country region",
                       "address1 country", "billing country"),
              hint="Not stored on a deal — used only to find the region when "
                   "neither a Region column nor the account supplies one."),
    # The committer has read `heat` and `status` since it was written; they
    # were simply absent from this catalogue, so the mapping screen could not
    # OFFER them and a D365 export's "Rating" and "Status" columns were
    # silently dropped on the floor. Declaring them is the whole fix.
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


#: Keyed by entity_type. All four are populated (2026-08-21): Leads proved the
#: mechanism, and Accounts / Contacts / Opportunities now use the SAME matcher,
#: the same confidence tiers and the same review flow — the reuse is structural,
#: not three copies of one screen.
#:
#: Each catalogue lists only fields its `_commit_*` method actually writes. A
#: mapping UI that offers a destination the importer cannot fill is a promise
#: the import breaks, so "shorter than the entity form" is the intended shape.
FIELD_CATALOG: dict[str, tuple[FieldSpec, ...]] = {
    "account": _ACCOUNT_FIELDS,
    "contact": _CONTACT_FIELDS,
    "lead": _LEAD_FIELDS,
    "opportunity": _OPPORTUNITY_FIELDS,
}

#: The field the upload-level Source choice fills in.
#:
#: It used to be ABSENT from the catalogue, on the grounds that Source is one
#: choice made once for the whole file and a column would create two competing
#: sources of the same truth. The org overruled that on 2026-09-08: a Dynamics
#: lead export CARRIES a Lead Source per row (mostly empty, but real where it
#: is set), and forcing all 803 leads onto a single channel throws away the one
#: the source system actually recorded.
#:
#: So both exist, with a precedence rather than a conflict: the ROW wins where
#: it has a value, the upload-level choice fills the blanks. That is not two
#: truths — it is a default and an override, which is what a mostly-empty
#: column needs.
SOURCE_IS_SET_PER_IMPORT = "source_channel"


#: Columns we RECOGNISE but refuse to import, with the reason. A file exported
#: from this product carries its own state columns (Status, MQL Status, MQL
#: Score, BANT...), and a user re-importing that file deserves to be told why
#: those are greyed out rather than left guessing whether the mapping is broken.
#:
#: These are state the APP owns: a lead's status moves through the governed
#: lifecycle, MQL/SQL are gate decisions with an approver and a timestamp, and
#: letting a spreadsheet set them would forge a governance record.
# Status, MQL Status and SQL Status USED to live here, refused on the grounds
# that "a gate decision needs an approver and a timestamp, so it cannot come
# from a file". The org overruled that on 2026-08-20 - a file exported from
# another StaffMind already carries those decisions, and dropping them silently
# downgraded every imported lead. They are importable now; the provenance
# problem the old message described is answered in
# `LeadService.apply_imported_qualification`, not by refusing the column.
NOT_IMPORTABLE: dict[str, str] = {
    "mql score": "Recorded when the MQL gate is scored, not on import.",
    "score": "Recorded when the MQL gate is scored, not on import.",
    "bant": "Captured on the lead's own qualification checklist.",
    "has promise": "Set on the deal, not on import.",
    "created": "The app stamps when the record was created.",
    "created at": "The app stamps when the record was created.",
    "first contact": "Stamped when the first activity is logged against the lead.",

    "contact": "Split this into first and last name columns to import the person.",
    # Dynamics 365 system columns. Listed explicitly because the header fold
    # now PRESERVES the "(Do Not Modify)" marker (see `normalise_header`), so
    # these no longer collapse into "account" / "contact" and silently claim a
    # name field. An honest refusal beats a confident wrong mapping.
    "do not modify row checksum": (
        "A Dynamics change-tracking hash. It identifies nothing in this StaffMind "
        "and there is no field to put it in."
    ),
    "do not modify modified on": (
        "When Dynamics last changed the row. `updated_at` is stamped by this "
        "app when IT changes a record, so importing another system's "
        "timestamp would make the audit trail lie."
    ),
    # The entity's OWN "(Do Not Modify) <Entity>" column IS importable — it is
    # the source id that makes the import re-runnable, and each catalogue
    # aliases its own. These entries only fire on the OTHER files, where the
    # column is somebody else's key.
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
    # ---- Columns the real D365 exports carry that this StaffMind has no field for.
    # Each says WHY rather than sitting in the mapping table as "unrecognised",
    # because "we could not tell" and "we will not, and here is the reason"
    # are different answers and only one of them is actionable.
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


#: Refusals that are true for ONE entity and WRONG for another.
#:
#: `NOT_IMPORTABLE` above is global, which cannot express "Status means
#: something on a lead and nothing on an account". A global entry for such a
#: header silently WINS over the field catalogue -- exactly the regression
#: `test_the_three_columns_are_no_longer_refused_as_unimportable` exists to
#: catch, since the org ruled on 2026-08-20 that a lead's status IS importable
#: and a stray global refusal would drop it again while the mapping screen
#: showed a confident explanation for doing so.
#:
#: So per-entity refusals live here, consulted only when the caller says which
#: entity is being imported. A header the entity's own catalogue claims never
#: reaches either map.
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
    """Why this column cannot be imported, or None if it is simply unrecognised.

    An unrecognised column and a deliberately-unimportable one look identical in
    a mapping table, and they are not the same thing - one is "we could not tell",
    the other is "we will not, and here is why".

    `entity_type` unlocks the per-entity refusals. Optional, and the GLOBAL map
    is checked FIRST, so a caller that does not know the entity still gets every
    universally-true reason and never a per-entity one that could be wrong for
    the file in hand.
    """
    key = normalise_header(header)
    universal = NOT_IMPORTABLE.get(key)
    if universal is not None:
        return universal
    if entity_type is None:
        return None
    return NOT_IMPORTABLE_BY_ENTITY.get(entity_type, {}).get(key)


#: Lifecycle stages a file may set, and the spellings other systems use.
#: Values are `LeadStatus` members; the mapping is intentionally conservative -
#: every key is a phrase whose meaning is not in doubt. "Working", for one, is
#: NOT here: in D365 it sits between contacted and engaged and picking either
#: would be a guess about how far the relationship actually got.
_LEAD_STATUS_ALIASES: dict[str, str] = {
    "new": "new", "open": "new", "not contacted": "new",
    "attempting contact": "attempting_contact", "attempting": "attempting_contact",
    "contacted": "attempting_contact", "contacting": "attempting_contact",
    "engaged": "engaged", "nurturing": "engaged", "in conversation": "engaged",
    "qualified": "qualified", "sales qualified": "qualified",
    "disqualified": "disqualified", "unqualified": "disqualified",
    "rejected": "disqualified", "lost": "disqualified", "closed": "disqualified",
    # The real Dynamics 365 "Status Reason" values, verified against the
    # parser: five of them were REFUSED, which lost the whole lead over a
    # status LABEL. "Contacted" happened to work while "Attempting to
    # Contact" - the spelling most D365 orgs actually ship - did not.
    #
    # The three "gave up" reasons all fold to disqualified: this StaffMind records
    # one terminal state for a lead and the WHY belongs in Notes, so keeping
    # them apart would need a field that does not exist. Stated here rather
    # than left as a silent collapse.
    "attempting to contact": "attempting_contact",
    "interested": "engaged",
    "cannot contact": "disqualified",
    "no longer interested": "disqualified",
    "canceled": "disqualified", "cancelled": "disqualified",
}

#: Gate decisions a file may set. Shared by MQL and SQL: a gate is a gate, and
#: two alias tables would drift.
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

#: Why an imported lead cannot simply be declared converted. A conversion is not
#: a label - it is an account, a contact and an opportunity that exist. Writing
#: the word without them leaves a record claiming a conversion that never
#: happened, and the UI then offers a link to an opportunity that is not there.
#: This is the same call the D365 OData pull already made (it imports OPEN leads
#: only, because "qualified became opps").
CONVERTED_NOT_IMPORTABLE = (
    "Converted is not a stage a file can set - a converted lead means a real "
    "opportunity exists. Import the opportunity instead (its own importer sets "
    "the historical stage), or mark this row Qualified."
)


def parse_lead_status(raw: str) -> tuple[str | None, str | None]:
    """(value, error) for a file's lead-stage cell.

    Blank is not an error: it means "the file does not say", and the lead keeps
    the stage its own lifecycle gives it.
    """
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
    """(value, error) for a file's MQL/SQL cell. Blank means "not stated"."""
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
        # SqlStatus has neither member. Saying so beats a database enum error.
        return None, (
            f"{raw.strip()!r} is not an SQL decision - the sales gate is "
            "Approved, Rejected or Pending."
        )
    return value, None


#: What a composed lead subject is joined with. An em-dash rather than the bare
#: space the D365 migration used: "AI Patti Kolodziejczyk" reads ambiguously —
#: is the lead called "AI Patti"? — and the separator is the only thing that
#: makes the composition legible as a composition.
SUBJECT_JOIN = " — "

#: `leads.subject` is String(500). A topic plus a name never approaches that,
#: but truncate rather than let the DB raise on a pathological source value.
SUBJECT_MAX = 500


class ComposedSubject(NamedTuple):
    """A lead's name, and what it was built from."""

    subject: str
    #: The topic exactly as the file gave it, so the rename stays traceable.
    original: str
    #: What disambiguated it, and which kind — for the audit row, and so a
    #: reader can tell "we used the person" from "we fell back to the company".
    anchor: str | None
    anchor_kind: str | None


def compose_lead_subject(row: Mapping[str, Any]) -> ComposedSubject:
    """Name a lead for its TOPIC and the party it belongs to.

    A Dynamics "Topic" is a category, not an identifier. In the org's own
    export 151 leads are called "AI", 64 "Microservices" and 61 "Imagine23
    Booth List" — and lead names are unique org-wide
    (`LeadService._assert_subject_unique`, 2026-08-12, so the list cannot show
    two identical rows), so only the first of each topic could ever import.
    476 leads were refused on that alone.

    Resolution (org, 2026-08-21): compose. "AI" + Patti Kolodziejczyk becomes
    "AI — Patti Kolodziejczyk". The topic stays readable at the front of the
    list while each row becomes a distinct, searchable thing — which is a
    better lead list than the one being migrated from, where 151 identical rows
    can only be told apart by adding a column.

    WHY NOT the alternatives, both considered:
      * scoping uniqueness to (company, subject) keeps D365's names but
        re-opens exactly what the org closed in August — a list with 151
        identical rows;
      * skipping the uniqueness check for rows carrying a source key is
        technically sound (the GUID is a better identity test than the name)
        and delivers the same duplicate-looking list.

    ALWAYS composed when a topic is given, never only on collision: with
    "compose if it clashes" the first "AI" keeps the bare name and the other
    150 get suffixed, which depends on import order and reads as arbitrary.

    Anchor, most specific first — every lead has one, because the branch rule
    (rule 11) guarantees a company:
        the person  → contact first/last name, else an existing contact's name
        the company → the existing account, else the net-new company name

    A topic that ALREADY contains its anchor is left alone: "AI — Patti
    Kolodziejczyk" re-imported must not become "AI — Patti Kolodziejczyk —
    Patti Kolodziejczyk". Cheap to check and it makes the function idempotent,
    which matters because a re-run passes the same rows through it again.

    Pure: no DB, no I/O. It is used by the PREVIEW, the upload-time dedup and
    the commit, and those three disagreeing about a lead's name is the exact
    failure mode that produces "the preview promised N and the import created
    fewer".
    """
    topic = str(row.get("subject") or "").strip()
    if not topic:
        # Nothing to compose. The caller refuses the row — a lead with no
        # subject has no name to be unique about, and inventing one from the
        # company would put a fabricated topic in the list.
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
        # No party at all. Leave the topic as the file gave it rather than
        # inventing a distinguisher; the branch rule refuses this row anyway.
        return ComposedSubject(topic[:SUBJECT_MAX], topic, None, None)

    # Already anchored — idempotent for a re-run.
    if anchor.lower() in topic.lower():
        return ComposedSubject(topic[:SUBJECT_MAX], topic, anchor, kind)

    composed = f"{topic}{SUBJECT_JOIN}{anchor}"[:SUBJECT_MAX].strip()
    return ComposedSubject(composed, topic, anchor, kind)


def normalise_header(raw: str) -> str:
    """Fold a human header to a comparable key.

    "First  Name*", "first_name" and "FIRST-NAME" all become "first name", so a
    spreadsheet's casing and punctuation stop being the reason an import fails.
    """
    s = (raw or "").strip().lower()
    s = re.sub(r"[‘’“”]", "", s)  # smart quotes
    # Dynamics 365 stamps its system columns "(Do Not Modify) <Entity>", and
    # that LEADING parenthetical is the part that carries the meaning. The
    # generic strip below reduced "(Do Not Modify) Account" to "account" —
    # which is an exact ALIAS, so the column mapped with basis "alias" and
    # score 1.0 (verified, not assumed). On an accounts file that proposed a
    # GUID as the company NAME; on contacts, leads and opportunities it
    # proposed a GUID as the account to match against, so every row would fail
    # to find its account. "(Do Not Modify) Contact" was caught only by
    # accident, because NOT_IMPORTABLE happens to contain "contact" for an
    # unrelated reason.
    #
    # Only this one marker is preserved, by name. Preserving leading
    # parentheticals in general would break "(New) Company" and similar, and
    # this is a Dynamics-specific marker whose meaning is known exactly.
    s = re.sub(r"^\(\s*do\s+not\s+modify\s*\)\s*", "do not modify ", s)
    s = re.sub(r"\(.*?\)", " ", s)                    # "email (work)" -> email
    s = re.sub(r"[^a-z0-9]+", " ", s)                 # _ - . * / etc
    s = re.sub(r"\b(required|mandatory|optional)\b", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _score(a: str, b: str) -> float:
    return SequenceMatcher(None, a, b).ratio()


@dataclass(frozen=True)
class Suggestion:
    """One proposed header -> field mapping, with its reasoning."""

    header: str
    field: str | None
    score: float
    #: exact | alias | fuzzy | none - shown to the user so a weak guess never
    #: looks like a certainty.
    basis: str

    @property
    def confident(self) -> bool:
        return self.field is not None and self.score >= CONFIDENT_SCORE


def suggest_mapping(headers: list[str], entity_type: str) -> list[Suggestion]:
    """Propose a field for each incoming header.

    Resolution order, strongest first: the exact canonical name, a declared
    alias, then fuzzy similarity. A field is claimed at most ONCE - two columns
    cannot both map to `contact_email`, because the second would silently
    overwrite the first at commit. The weaker claim is returned unmapped so the
    user decides rather than losing a column invisibly.
    """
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
                # Shared-word gate before scoring, so "mql status" can never win
                # a field it has no word in common with.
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

    # Resolve contention strongest-first so a confident match never loses its
    # field to a weaker one that merely appeared earlier in the file.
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

    # Restore the file's own column order - the user reads it left to right.
    return [resolved[h] for h in headers]


def template_headers(entity_type: str) -> tuple[str, ...]:
    """The header row of a blank import template for `entity_type`.

    WHY THE CANONICAL `field` AND NOT THE PRETTY `label`
    ----------------------------------------------------
    Two reasons, and the second is the one that forces it.

    `field` is defined by FieldSpec itself as "the canonical header the
    existing importer understands, so a mapped file means exactly what a
    hand-prepared one would" — a template built from it round-trips by
    construction: download, fill, upload, and every column maps to the field it
    came from.

    Labels cannot promise that. `normalise_header` strips parentheticals, so
    "Owner (email)" and "Owner (name)" BOTH fold to "owner" — a template
    using labels would ship two columns the mapper cannot tell apart, which is
    the one thing a template exists to prevent.

    REQUIRED FIELDS FIRST
    --------------------
    Catalogue order otherwise. Somebody filling a spreadsheet works left to
    right, so the columns they cannot omit belong at the left rather than
    scattered among thirty optional ones.
    """
    specs = FIELD_CATALOG.get(entity_type, ())
    return tuple(
        [f.field for f in specs if f.required]
        + [f.field for f in specs if not f.required]
    )


def required_fields(entity_type: str) -> tuple[str, ...]:
    return tuple(s.field for s in FIELD_CATALOG.get(entity_type, ()) if s.required)


def missing_required(mapping: dict[str, str], entity_type: str) -> tuple[str, ...]:
    """Canonical fields a confirmed mapping still does not cover.

    `mapping` is header -> field, the shape the UI sends back.
    """
    mapped = {f for f in mapping.values() if f}
    return tuple(f for f in required_fields(entity_type) if f not in mapped)


def unmapped_headers(mapping: dict[str, str], headers: list[str]) -> tuple[str, ...]:
    """Columns that will be IGNORED, so dropping data is a visible choice."""
    return tuple(h for h in headers if not mapping.get(h))
