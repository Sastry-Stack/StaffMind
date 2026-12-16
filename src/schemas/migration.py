"""Migration tool schemas. Spec: §04.16, §05.21."""

from __future__ import annotations

import uuid

from pydantic import BaseModel, Field


class CsvIngestRequest(BaseModel):
    csv_text: str = Field(..., min_length=10)
    region_id: uuid.UUID


class ContactsCsvIngestRequest(BaseModel):
    """H-14 closure — replaces the prior raw-dict body. Spec: §04.16."""
    csv_text: str = Field(..., min_length=10, description="UTF-8 CSV body.")
    default_account_id: uuid.UUID | None = Field(
        default=None,
        description=(
            "Account these contacts attach to when the CSV row's `account` "
            "column is absent or unmatched. If omitted, such rows are "
            "reported as errors (never guessed). Cross-tenant IDs return 404."
        ),
    )


class LeadsCsvIngestRequest(BaseModel):
    """D365 leads CSV (corrections/manual path). Columns: subject,
    first_name, last_name, company, email, phone, title,
    source_record_id (optional, enables idempotent re-import)."""
    csv_text: str = Field(..., min_length=10, description="UTF-8 CSV body.")
    region_id: uuid.UUID


class OpportunitiesCsvIngestRequest(BaseModel):
    """F-07 closure — D365 opportunities CSV. Columns: name, account
    (required); amount/estimated_value, currency, stage, status, probability,
    close_date, service_offering (optional)."""
    csv_text: str = Field(..., min_length=10, description="UTF-8 CSV body.")
    region_id: uuid.UUID
    default_service_offering_id: uuid.UUID | None = Field(
        default=None,
        description=(
            "Offering to attach opps to when a row doesn't name one. If "
            "omitted, a 'Migrated — Unspecified' offering is used."
        ),
    )


class OdataAccountsIngestRequest(BaseModel):
    """Credential-based live pull (one-time). Credentials come from the
    DYNAMICS_* env vars, never the request body."""
    region_id: uuid.UUID


class OdataContactsIngestRequest(BaseModel):
    """Credential-based live pull (one-time). Contacts link to accounts by
    the D365 parent-account name — pull accounts first."""
    default_account_id: uuid.UUID | None = Field(
        default=None,
        description=(
            "Account to attach a contact to when its D365 parent account "
            "cannot be matched. If omitted, unmatched rows are reported as "
            "errors (never guessed)."
        ),
    )


class OdataLeadsIngestRequest(BaseModel):
    """Credential-based live pull (one-time). Only OPEN D365 leads are
    pulled (qualified → came in as opportunities; disqualified → history)."""
    region_id: uuid.UUID


class OdataOpportunitiesIngestRequest(BaseModel):
    """Credential-based live pull (one-time). Opportunities link to accounts
    by the D365 parent-account name — pull accounts first."""
    region_id: uuid.UUID
    default_service_offering_id: uuid.UUID | None = Field(
        default=None,
        description=(
            "Offering to attach opps to. If omitted, a 'Migrated — "
            "Unspecified' offering is used."
        ),
    )


class DedupResolveRequest(BaseModel):
    action: str = Field(..., pattern="^(merge|create_new|skip)$")
    target_account_id: uuid.UUID | None = None
    incoming_row: dict[str, str]
    region_id: uuid.UUID


class MigrationReportResponse(BaseModel):
    total_rows: int
    accounts_created: int = 0
    accounts_dedup_skipped: int = 0
    contacts_created: int = 0
    contacts_dedup_skipped: int = 0
    leads_created: int = 0
    leads_dedup_skipped: int = 0
    opportunities_created: int = 0
    opportunities_dedup_skipped: int = 0
    errors: list[str] = Field(default_factory=list)
    dedup_queue_size: int = 0


class RecordCountsResponse(BaseModel):
    """How many records the ORG holds, per entity. Org-wide and NOT scoped to
    any migration.

    Renamed from `ReconciliationResponse` on 2026-09-08, because it never was
    one: it counts records that existed before any import, says nothing about
    the source, and returns the same figure whether 1,019 rows landed or
    twelve did. A reconciliation compares the import ledger against the live
    records and shows the difference — that is `ReconciliationReport` below.
    """

    counts: dict[str, int]


class ReconciliationRefusal(BaseModel):
    """One row that did not become a record, and why."""

    file_name: str
    row: int
    status: str
    reason: str
    #: Enough of the row for a human to find it in their own spreadsheet.
    identity: str


class ReconciliationEntityLine(BaseModel):
    """One entity, reconciled from BOTH sources."""

    entity: str
    #: Rows the uploaded files contained, for this source system.
    source_rows: int
    imported: int
    #: Deliberately not created because we already hold that record. The
    #: desired outcome of a re-run, not a failure.
    already_held: int
    refused: int
    #: Awaiting review, or accepted but not yet committed. A migration with
    #: any of these is not finished.
    in_flight: int
    #: A row status the reconciler does not recognise — surfaced rather than
    #: folded into another bucket, because guessing would put a wrong number
    #: in a report whose only purpose is to be trusted.
    unknown: int
    #: Records in the StaffMind carrying this source system right now, counted
    #: INDEPENDENTLY of the ledger.
    live_records: int
    #: source_rows minus every bucket. Non-zero means the ledger itself is
    #: incomplete — a defect in the importer, not in the data.
    unaccounted: int
    #: imported-per-the-ledger minus records that actually exist. Positive =
    #: records created and since deleted. Negative = more live records carry
    #: this key than these jobs created (an earlier run, or a hand edit).
    live_gap: int
    verdict: str
    refusals: list[ReconciliationRefusal] = Field(default_factory=list)


class ReconciliationSignature(BaseModel):
    """A recorded sign-off. Read from `audit_logs`, so it cannot be edited."""

    signed_at: str
    signed_by_user_id: str | None = None
    verdict_at_signing: str | None = None
    #: The numbers AS SIGNED. A later read that differs is visible as drift
    #: rather than silently replacing what was signed.
    counts_at_signing: dict[str, dict[str, int]] | None = None
    note: str | None = None


class ReconciliationReport(BaseModel):
    """The migration's deliverable (006 §6) — did everything arrive?"""

    source_system: str
    entities: list[ReconciliationEntityLine]
    #: The WORST entity verdict present. Deliberately pessimistic: three clean
    #: entities do not outvote one discrepancy.
    verdict: str
    may_sign: bool
    #: Why a sign-off is blocked, naming the verdict — "discrepancy" and
    #: "in progress" need completely different actions from the reader.
    blocked_because: str | None = None
    signed: ReconciliationSignature | None = None
    #: The entities this report covers...
    scope: list[str]
    #: ...and the ones it does NOT, so a clean verdict is never mistaken for
    #: "the whole migration is done".
    not_covered: list[str]


class ReconciliationSignRequest(BaseModel):
    source_system: str = Field(..., min_length=1, max_length=64)
    #: What was checked. A signature with no statement is not evidence.
    note: str = Field(..., min_length=3, max_length=1000)
