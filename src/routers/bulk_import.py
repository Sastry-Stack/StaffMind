"""FR-B-05 — Bulk import HTTP routes.

org_admin uploads a CSV, reviews flagged rows, commits the accepted ones.
The service layer enforces role + Iron Rule 4; routes are thin wrappers
that translate request shapes.
"""

from __future__ import annotations

import io
import json
import uuid
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from src.core.exceptions import Validation
from src.core.deps import CurrentActor, DbSession
from src.core.rate_limit import rate_limit_per_actor
from src.models.bulk_import import JOB_ENTITY_TYPES
from src.services.bulk_import_service import BulkImportService
from src.services.export_service import ExportService
from src.services import import_mapping_rules as import_rules
from src.services.import_mapping_rules import FIELD_CATALOG

router = APIRouter(prefix="/api/v1/bulk-import", tags=["bulk-import"])


# ─── Response shapes ────────────────────────────────────────────────────


class MappingSuggestion(BaseModel):
    """One proposed header -> field mapping.

    `basis` and `score` travel to the client on purpose: the UI must be able to
    show a fuzzy guess as unconfirmed rather than pre-selecting it like a
    certainty. `confident` is the server's own threshold call so the two
    surfaces cannot disagree about what "confident" means.
    """

    header: str
    field: str | None
    score: float
    basis: str
    confident: bool
    #: Set when the column is RECOGNISED but deliberately not importable (app-owned
    #: state like MQL Status). None means simply unrecognised - a different thing.
    not_importable: str | None = None


class FieldOption(BaseModel):
    """A field the user can map a column to, for the dropdown."""

    field: str
    label: str
    kind: str
    required: bool
    hint: str


class RowIssue(BaseModel):
    """One reason rows in this file will not import, and how many."""

    code: str
    label: str
    count: int


class AccountPlan(BaseModel):
    """Which named accounts this file lands on, and which it creates."""

    matched: list[str]
    will_create: list[str]
    #: What happens to a row naming a company we do NOT hold. Three entities,
    #: three genuinely different answers, which is why this replaced a boolean
    #: `creates_supported` — two states could not tell "refused" apart from
    #: "imported without one", so the modal promised the wrong thing.
    #:
    #:   'created'           — leads. A lead may introduce a company.
    #:   'imported_unlinked' — contacts. The person imports with no company and
    #:                         the dropped name goes to the audit trail.
    #:   'refused'           — opportunities, and not by choice:
    #:                         `opportunities.account_id` is NOT NULL.
    #:
    #: A plain `str` rather than a Literal: the SERVICE owns this vocabulary
    #: (`_UNMATCHED_ACCOUNT_EFFECT`), and duplicating the three values here
    #: would give two places to update and one of them would be missed.
    unmatched_effect: str


class RowError(BaseModel):
    """One row the import would refuse, and why.

    The row number matches the one the Bulk Import review page shows, so a user
    who imports anyway can find the same row in both places.
    """

    row: int
    field: str
    message: str


class DuplicateRow(BaseModel):
    """A row that will import cleanly but is already on file.

    Distinct from `RowError`: nothing is WRONG with it, we simply already hold
    that record, and the fix is a different value in the sheet rather than a
    Predicted only where the entity's dedup test is EXACT - which is every
    entity: subject (lead), account + email or name (contact), account + deal
    name among open deals (opportunity), normalised company name (account). The
    preview never promises something the import contradicts; where the real
    test is WIDER than the exact one, `duplicate_note` says so.
    """

    row: int
    value: str
    reason: str


class AnalyzeResponse(BaseModel):
    entity_type: str
    file_name: str
    total_rows: int
    #: Rows that would import cleanly under the mapping being analysed.
    account_plan: AccountPlan
    importable_rows: int
    duplicate_rows: list[DuplicateRow]
    #: Set when the entity's real dedup test is WIDER than the exact one this
    #: preview can promise - accounts also match on SIMILAR names, decided
    #: against live data at upload. Stated rather than guessed at or hidden.
    duplicate_note: str | None = None
    row_errors: list[RowError]
    #: True when more rows were refused than the list carries. The counts in
    #: `row_issues` are always complete, so a truncated list cannot hide one.
    row_errors_truncated: bool = 0
    #: Why the remainder would not. Duplicates are NOT in here: being already
    #: on file is not a defect in the row, and the fix differs (there is
    #: nothing to fix) - they are counted in `duplicate_rows`.
    row_issues: list[RowIssue] = []
    headers: list[str]
    suggestions: list[MappingSuggestion]
    #: Canonical fields the PROPOSED mapping does not yet cover.
    missing_required: list[str]
    #: Columns that would be ignored, so dropping data stays a visible choice.
    unmapped_headers: list[str]
    #: A few real rows, so the mapping can be judged against data and not just
    #: column names.
    sample: list[dict[str, Any]]
    #: The full catalogue for this entity, so the client never hardcodes a field
    #: list that could drift from the server's.
    fields: list[FieldOption]


class JobSummary(BaseModel):
    id: str
    entity_type: str
    file_name: str
    status: str
    uploaded_by_user_id: str
    uploaded_at: str
    total_rows: int
    rows_pending_review: int
    rows_accepted: int
    rows_rejected: int
    rows_committed: int
    #: Whether this import was told to count its open deals in the forecast
    #: (0078). On the summary so the jobs list can say which imports moved the
    #: forecast — a number that changed for a reason nobody can see is worse
    #: than one that did not change.
    promise_open_deals: bool = False
    rows_failed: int
    committed_at: str | None


class RowSummary(BaseModel):
    id: str
    row_number: int
    raw_data: dict[str, Any]
    status: str
    matched_entity_id: str | None
    dedup_similarity: float | None
    validation_error: str | None
    committed_entity_id: str | None


class ReviewRowRequest(BaseModel):
    accept: bool


class BulkReviewRequest(BaseModel):
    accept_all_pending: bool = False
    accept_duplicates: bool = False


class CommitResponse(BaseModel):
    committed: int
    failed: int
    #: Accepted rows still waiting, after this call. The client loops while
    #: this is non-zero — a real migration does not fit in one request, and a
    #: commit that outlives the HTTP timeout looks like a failure while every
    #: row lands. Zero on an unchunked call, so existing callers see no change.
    remaining: int = 0


def _job_to_summary(j: Any) -> JobSummary:
    return JobSummary(
        id=str(j.id),
        entity_type=j.entity_type,
        file_name=j.file_name,
        status=j.status,
        uploaded_by_user_id=str(j.uploaded_by_user_id),
        uploaded_at=j.uploaded_at.isoformat(),
        total_rows=j.total_rows,
        rows_pending_review=j.rows_pending_review,
        rows_accepted=j.rows_accepted,
        rows_rejected=j.rows_rejected,
        rows_committed=j.rows_committed,
        promise_open_deals=bool(getattr(j, "promise_open_deals", False)),
        rows_failed=j.rows_failed,
        committed_at=j.committed_at.isoformat() if j.committed_at else None,
    )


def _row_to_summary(r: Any) -> RowSummary:
    return RowSummary(
        id=str(r.id),
        row_number=r.row_number,
        raw_data=r.raw_data,
        status=r.status,
        matched_entity_id=str(r.matched_entity_id) if r.matched_entity_id else None,
        dedup_similarity=float(r.dedup_similarity) if r.dedup_similarity is not None else None,
        validation_error=r.validation_error,
        committed_entity_id=str(r.committed_entity_id) if r.committed_entity_id else None,
    )


# ─── Routes ─────────────────────────────────────────────────────────────

# Derived from the model's JOB_ENTITY_TYPES rather than re-listed here: this
# literal is a SECOND list of the supported entities, and a second list drifts.
# It already had — the service and the DB accepted an entity the API rejected.
EntityTypeLiteral = Literal[JOB_ENTITY_TYPES]  # type: ignore[valid-type]


@router.post("/analyze", response_model=AnalyzeResponse)
async def analyze_file(
    actor: CurrentActor,
    session: DbSession,
    entity_type: Annotated[
        EntityTypeLiteral,
        Form(description=" | ".join(JOB_ENTITY_TYPES)),
    ],
    file: UploadFile = File(...),
    column_mapping: Annotated[
        str | None,
        Form(
            description="JSON {header: field}. Send the CONFIRMED mapping to get "
            "counts for the import that is actually about to run; omit "
            "it on the first call to get the proposal.",
        ),
    ] = None,
    source_channel: Annotated[
        str | None,
        Form(
            description="The fallback Source for leads, so the PREVIEW can see it. "
            "Whether a lead row can import depends on it — the row's "
            "own Source wins, this fills the blanks — and a preview "
            "that cannot see it promises rows the import then refuses.",
        ),
    ] = None,
    source_system: Annotated[
        str | None,
        Form(
            max_length=64,
            description="Where this file came from, e.g. 'dynamics'. Declared ONCE "
            "for the whole file rather than as a column: every row in a "
            "D365 export came from D365. Combined with each row's "
            "source id it makes the import RE-RUNNABLE — a second "
            "upload reports every row as already imported instead of "
            "creating a second copy. A per-row source_system column, "
            "where the file has one, still wins. Omit it and the "
            "import behaves exactly as before (not idempotent).",
        ),
    ] = None,
) -> AnalyzeResponse:
    """Inspect a spreadsheet and PROPOSE a column mapping. Writes nothing.

    Separate from /upload so the user can see and adjust the mapping before any
    job exists - an abandoned analysis leaves no rows to clean up.
    """
    from src.services.import_mapping_rules import FIELD_CATALOG

    contents = await file.read()
    mapping: dict[str, str] | None = None
    if column_mapping:
        try:
            parsed = json.loads(column_mapping)
        except json.JSONDecodeError as exc:
            raise Validation("column_mapping must be a JSON object.") from exc
        if not isinstance(parsed, dict):
            raise Validation("column_mapping must be a JSON object of {header: field}.")
        mapping = {k: v for k, v in parsed.items() if isinstance(v, str) and v}
    svc = BulkImportService(session, actor)
    result = await svc.analyze_file(
        entity_type=entity_type,
        file_bytes=contents,
        file_name=file.filename or "upload.csv",
        column_mapping=mapping,
        # Passed to ANALYZE too, not just upload: the preview's whole job is to
        # say what the import will do, and whether rows are already-imported
        # depends entirely on this value. Omitting it here would preview
        # "1,019 ready" for a file the import then skips wholesale.
        source_system=source_system,
        source_channel=source_channel,
    )
    result["fields"] = [
        {"field": f.field, "label": f.label, "kind": f.kind, "required": f.required, "hint": f.hint}
        for f in FIELD_CATALOG.get(entity_type, ())
    ]
    return AnalyzeResponse(**result)


@router.post("/upload", response_model=JobSummary, status_code=status.HTTP_201_CREATED)
async def upload_csv(
    actor: CurrentActor,
    session: DbSession,
    entity_type: Annotated[
        EntityTypeLiteral,
        Form(description=" | ".join(JOB_ENTITY_TYPES)),
    ],
    file: UploadFile = File(...),
    column_mapping: Annotated[
        str | None,
        Form(
            description="JSON object of {csv header: canonical field}. "
            "Omit for a file that already uses canonical headers.",
        ),
    ] = None,
    source_channel: Annotated[
        str | None,
        Form(
            description="Source for EVERY row in this file. An unknown value is "
            "registered as a lead source on first use.",
        ),
    ] = None,
    source_system: Annotated[
        str | None,
        Form(
            max_length=64,
            description="Where this file came from, e.g. 'dynamics'. Declared ONCE "
            "for the whole file rather than as a column: every row in a "
            "D365 export came from D365. Combined with each row's "
            "source id it makes the import RE-RUNNABLE — a second "
            "upload reports every row as already imported instead of "
            "creating a second copy. A per-row source_system column, "
            "where the file has one, still wins. Omit it and the "
            "import behaves exactly as before (not idempotent).",
        ),
    ] = None,
    promise_open_deals: Annotated[
        bool,
        Form(
            description="OPPORTUNITIES ONLY. Count this file's OPEN deals in the "
            "forecast — weighted pipeline, gap and coverage. Off by "
            "default: `has_promise` is a rep's own commitment (RD §G), "
            "so the importer never assumes it, and a migrated book "
            "otherwise shows every deal in the pipeline and nothing in "
            "the forecast. Ticking this records that YOU said it, per "
            "file, on each deal's audit trail. Closed deals are never "
            "promised, whatever this says.",
        ),
    ] = False,
) -> JobSummary:
    contents = await file.read()
    mapping: dict[str, str] | None = None
    if column_mapping:
        # Sent as a form field (the request is multipart because of the file),
        # so it arrives as a JSON string. A malformed mapping is refused here
        # rather than silently ignored - importing with no mapping would drop
        # every column the user just took the trouble to map.
        try:
            parsed = json.loads(column_mapping)
        except json.JSONDecodeError as exc:
            raise Validation("column_mapping must be a JSON object.") from exc
        if not isinstance(parsed, dict) or not all(
            isinstance(k, str) and (v is None or isinstance(v, str)) for k, v in parsed.items()
        ):
            raise Validation(
                "column_mapping must be a JSON object of {header: field}.",
            )
        mapping = {k: v for k, v in parsed.items() if v}
    svc = BulkImportService(session, actor)
    job = await svc.upload_csv(
        entity_type=entity_type,
        file_bytes=contents,
        file_name=file.filename or "upload.csv",
        column_mapping=mapping,
        source_channel=source_channel,
        source_system=source_system,
        promise_open_deals=promise_open_deals,
    )
    return _job_to_summary(job)


@router.get("/jobs", response_model=list[JobSummary])
async def list_jobs(
    actor: CurrentActor,
    session: DbSession,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[JobSummary]:
    svc = BulkImportService(session, actor)
    return [_job_to_summary(j) for j in await svc.list_jobs(limit=limit)]


@router.get("/jobs/{job_id}", response_model=JobSummary)
async def get_job(
    actor: CurrentActor,
    session: DbSession,
    job_id: uuid.UUID,
) -> JobSummary:
    svc = BulkImportService(session, actor)
    return _job_to_summary(await svc.get_job(job_id))


@router.delete(
    "/jobs/{job_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_model=None,
)
async def delete_job(
    actor: CurrentActor,
    session: DbSession,
    job_id: uuid.UUID,
) -> None:
    """Clear one import from the history.

    Gated exactly like review/commit: your own upload, or any if you are an
    admin. The records the import created are NOT affected — see
    `BulkImportService.delete_job`.
    """
    await BulkImportService(session, actor).delete_job(job_id)


@router.get("/jobs/{job_id}/rows", response_model=list[RowSummary])
async def list_rows(
    actor: CurrentActor,
    session: DbSession,
    job_id: uuid.UUID,
    row_status: Annotated[str | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=1000)] = 500,
) -> list[RowSummary]:
    svc = BulkImportService(session, actor)
    rows = await svc.list_rows(job_id, status=row_status, limit=limit)
    return [_row_to_summary(r) for r in rows]


#: Columns this product adds to a returned file. Prefixed and placed AFTER the
#: sender's own columns, so the file still looks like theirs.
_FAILED_META = ("_row", "_status", "_reason")


# R-12 (insider exfiltration), same treatment as the exports router: this
# route emits a FILE containing raw uploaded rows, which is exactly the
# thing worth stealing. The audit row records every download; this stops a
# scripted sweep from making thousands of them. Generous enough that no
# honest user meets it — fixing a sheet takes minutes, not seconds.
_download_throttle = rate_limit_per_actor("import-downloads", limit=30, window_seconds=60)


@router.get(
    "/jobs/{job_id}/failed-rows.csv",
    dependencies=[Depends(_download_throttle)],
)
async def download_failed_rows(
    actor: CurrentActor,
    session: DbSession,
    job_id: uuid.UUID,
    row_status: Annotated[str | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=10000)] = 5000,
) -> StreamingResponse:
    """The rows that did not import, as the sender's own file plus the reason.

    Default is everything still outstanding - refused at upload, refused at
    commit, and held as a possible duplicate - because "what do I still have to
    deal with" is one question, not three. `?status=failed` narrows it.

    Goes through `ExportService.render`, which is the only place in the product
    that emits a file and the only place that writes the `export.generated`
    audit row (R-12). Row 1 is the HEADER row: no banner above it, or Excel
    reads the columns as Column1..N and filtering dies.
    """
    svc = BulkImportService(session, actor)
    job = await svc.get_job(job_id)  # tenancy + who-may-manage
    wanted = (row_status or "").strip().lower()
    statuses = [wanted] if wanted else ["rejected", "failed", "duplicate"]

    collected: list[Any] = []
    for st in statuses:
        collected.extend(await svc.list_rows(job_id, status=st, limit=limit))
    collected.sort(key=lambda r: r.row_number)

    # The row's own columns, ordered the way the MAPPING SCREEN orders them.
    # `raw_data` is a dict whose key order is an artefact of parsing and
    # remapping - not the order of the file - so preserving it would only look
    # deliberate. The catalogue order is the one the user has already read.
    catalogue = [f.field for f in FIELD_CATALOG.get(job.entity_type, ())]
    present = {k for r in collected for k in (r.raw_data or {})}
    sender_columns = [c for c in catalogue if c in present]
    sender_columns += sorted(present - set(sender_columns))

    rows = [
        {
            **{c: (r.raw_data or {}).get(c, "") for c in sender_columns},
            "_row": r.row_number,
            "_status": r.status,
            "_reason": r.validation_error
            or (
                "Possible duplicate of a record already on file" if r.status == "duplicate" else ""
            ),
        }
        for r in collected
    ]

    payload = await ExportService(session, actor).render(
        dataset=f"import-{job.entity_type}-unresolved",
        fmt="csv",
        headers=[*sender_columns, *_FAILED_META],
        rows=rows,
        filters={"job_id": str(job_id), "status": wanted or "unresolved"},
    )
    ts = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    return StreamingResponse(
        io.BytesIO(payload),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{job.entity_type}-import-unresolved-{ts}.csv"',
        },
    )


@router.get("/template/{entity_type}.xlsx")
async def download_template(
    actor: CurrentActor,
    session: DbSession,
    entity_type: EntityTypeLiteral,
) -> StreamingResponse:
    """A blank spreadsheet with this entity's columns, ready to fill in.

    Before this, the only way to learn what a file may contain was to upload
    one and read the mapping screen's verdict on the columns you happened to
    guess. The catalogue was server-side and reached the UI only in the
    `analyze` response — so the answer to "what should my file look like"
    arrived strictly after the file.

    HEADERS ONLY, AND NO EXAMPLE ROW
    --------------------------------
    An example row is the obvious kindness and it is a trap: left in place and
    uploaded, it imports as a real person at a real company. The formats that
    an example would have taught (YYYY-MM-DD dates, amounts without symbols)
    are already stated on the modal's first step, and every field's own hint is
    on the mapping step. So row 1 is the header row and the file ends there —
    also why no banner sits above it, which would make Excel read the columns
    as Column1..N and kill filtering.

    XLSX, NOT CSV
    -------------
    This is a file a person fills in by hand, which is the one case where the
    spreadsheet format earns its weight: `_render_xlsx` bolds row 1 and freezes
    it, so the column you are typing under stays named however far down you
    scroll — and it opens on a double-click without Excel's import wizard
    mangling a long number or a leading zero on the way in. Provenance rides
    the document properties, so row 1 is still the header row.

    The importer reads .csv and .xlsx alike, so handing back the format it
    reads most safely costs the user nothing.

    Rendered through `ExportService.render` like every other file this product
    emits (R-12). A template carries no tenant data, so the audit row it writes
    answers little — but the rule is that there is ONE exit, and a second one
    opened for the harmless case is how the rule stops holding for the rest.
    """
    headers = list(import_rules.template_headers(entity_type))
    payload = await ExportService(session, actor).render(
        dataset=f"import-template-{entity_type}",
        fmt="xlsx",
        headers=headers,
        # No rows: the point is the header row. `render` still writes the audit
        # row, and a zero-row file is an honest description of what left.
        rows=[],
        filters={"entity_type": entity_type},
    )
    return StreamingResponse(
        io.BytesIO(payload),
        media_type=(
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        ),
        headers={
            "Content-Disposition": f'attachment; filename="{entity_type}-import-template.xlsx"',
        },
    )


@router.post("/rows/{row_id}/review", response_model=RowSummary)
async def review_row(
    actor: CurrentActor,
    session: DbSession,
    row_id: uuid.UUID,
    body: ReviewRowRequest,
) -> RowSummary:
    svc = BulkImportService(session, actor)
    row = await svc.review_row(row_id, accept=body.accept)
    return _row_to_summary(row)


@router.post("/jobs/{job_id}/bulk-review", response_model=dict[str, int])
async def bulk_review(
    actor: CurrentActor,
    session: DbSession,
    job_id: uuid.UUID,
    body: BulkReviewRequest,
) -> dict[str, int]:
    svc = BulkImportService(session, actor)
    return await svc.bulk_review(
        job_id,
        accept_all_pending=body.accept_all_pending,
        accept_duplicates=body.accept_duplicates,
    )


@router.post("/jobs/{job_id}/commit", response_model=CommitResponse)
async def commit_job(
    actor: CurrentActor,
    session: DbSession,
    job_id: uuid.UUID,
    limit: Annotated[
        int | None,
        Query(
            ge=1,
            le=5000,
            description="Commit at most this many accepted rows and report how "
            "many remain. Omit to commit them all in one request — "
            "fine for a few hundred rows, not for a migration.",
        ),
    ] = None,
) -> CommitResponse:
    """Materialise the accepted rows.

    A commit costs ~12-18 ms per row, so a 3,000-row file needs ~50 seconds —
    longer than the browser will wait. Pass `limit` and call again while
    `remaining` is non-zero: each request stays short, the user sees progress,
    and no proxy idle timeout can turn a working import into an error message.
    """
    svc = BulkImportService(session, actor)
    result = await svc.commit_job(job_id, limit=limit)
    return CommitResponse(**result)
