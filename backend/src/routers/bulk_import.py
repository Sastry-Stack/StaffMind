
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


class MappingSuggestion(BaseModel):

    header: str
    field: str | None
    score: float
    basis: str
    confident: bool
    not_importable: str | None = None


class FieldOption(BaseModel):

    field: str
    label: str
    kind: str
    required: bool
    hint: str


class RowIssue(BaseModel):

    code: str
    label: str
    count: int


class AccountPlan(BaseModel):

    matched: list[str]
    will_create: list[str]
    unmatched_effect: str


class RowError(BaseModel):

    row: int
    field: str
    message: str


class DuplicateRow(BaseModel):

    row: int
    value: str
    reason: str


class AnalyzeResponse(BaseModel):
    entity_type: str
    file_name: str
    total_rows: int
    account_plan: AccountPlan
    importable_rows: int
    duplicate_rows: list[DuplicateRow]
    duplicate_note: str | None = None
    row_errors: list[RowError]
    row_errors_truncated: bool = 0
    row_issues: list[RowIssue] = []
    headers: list[str]
    suggestions: list[MappingSuggestion]
    missing_required: list[str]
    unmapped_headers: list[str]
    sample: list[dict[str, Any]]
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


_FAILED_META = ("_row", "_status", "_reason")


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
    svc = BulkImportService(session, actor)
    job = await svc.get_job(job_id)
    wanted = (row_status or "").strip().lower()
    statuses = [wanted] if wanted else ["rejected", "failed", "duplicate"]

    collected: list[Any] = []
    for st in statuses:
        collected.extend(await svc.list_rows(job_id, status=st, limit=limit))
    collected.sort(key=lambda r: r.row_number)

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
    headers = list(import_rules.template_headers(entity_type))
    payload = await ExportService(session, actor).render(
        dataset=f"import-template-{entity_type}",
        fmt="xlsx",
        headers=headers,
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
    svc = BulkImportService(session, actor)
    result = await svc.commit_job(job_id, limit=limit)
    return CommitResponse(**result)
