
from __future__ import annotations

import uuid

from pydantic import BaseModel, Field


class CsvIngestRequest(BaseModel):
    csv_text: str = Field(..., min_length=10)
    region_id: uuid.UUID


class ContactsCsvIngestRequest(BaseModel):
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
    csv_text: str = Field(..., min_length=10, description="UTF-8 CSV body.")
    region_id: uuid.UUID


class OpportunitiesCsvIngestRequest(BaseModel):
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
    region_id: uuid.UUID


class OdataContactsIngestRequest(BaseModel):
    default_account_id: uuid.UUID | None = Field(
        default=None,
        description=(
            "Account to attach a contact to when its D365 parent account "
            "cannot be matched. If omitted, unmatched rows are reported as "
            "errors (never guessed)."
        ),
    )


class OdataLeadsIngestRequest(BaseModel):
    region_id: uuid.UUID


class OdataOpportunitiesIngestRequest(BaseModel):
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

    counts: dict[str, int]


class ReconciliationRefusal(BaseModel):

    file_name: str
    row: int
    status: str
    reason: str
    identity: str


class ReconciliationEntityLine(BaseModel):

    entity: str
    source_rows: int
    imported: int
    already_held: int
    refused: int
    in_flight: int
    unknown: int
    live_records: int
    unaccounted: int
    live_gap: int
    verdict: str
    refusals: list[ReconciliationRefusal] = Field(default_factory=list)


class ReconciliationSignature(BaseModel):

    signed_at: str
    signed_by_user_id: str | None = None
    verdict_at_signing: str | None = None
    counts_at_signing: dict[str, dict[str, int]] | None = None
    note: str | None = None


class ReconciliationReport(BaseModel):

    source_system: str
    entities: list[ReconciliationEntityLine]
    verdict: str
    may_sign: bool
    blocked_because: str | None = None
    signed: ReconciliationSignature | None = None
    scope: list[str]
    not_covered: list[str]


class ReconciliationSignRequest(BaseModel):
    source_system: str = Field(..., min_length=1, max_length=64)
    note: str = Field(..., min_length=3, max_length=1000)
