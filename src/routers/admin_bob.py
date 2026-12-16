"""Admin BoB-snapshot routes — V&R FR-T-04 operational.

Manual CSV-upload fallback for the BoB snapshot feed. The Delivery PMO
integration may not be ready Day-1 of pilot; without this fallback the
BoB cockpit silently shows ``Gap = Target`` because no BoB rows exist.

Iron Rule 3: write to ``bob_snapshots`` is restricted. The service
layer enforces ``delivery_pmo_system / admin / org_admin / super_admin``
gating; this router is just a thin transport adapter for multipart
file uploads.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, File, Form, UploadFile
from pydantic import BaseModel

from src.core.deps import CurrentActor, DbSession
from src.services.bob_snapshot_service import BobSnapshotService

router = APIRouter(prefix="/api/v1/admin/bob", tags=["admin-bob"])


class CsvUploadError(BaseModel):
    row: int
    message: str


class CsvUploadResponse(BaseModel):
    rows_processed: int
    rows_inserted: int
    rows_updated: int
    errors: list[CsvUploadError]


@router.post("/upload-csv", response_model=CsvUploadResponse)
async def upload_bob_csv(
    actor: CurrentActor,
    session: DbSession,
    file: Annotated[UploadFile, File(description="CSV file with BoB rows")],
    source_reference: Annotated[str, Form()],
) -> CsvUploadResponse:
    """Manual CSV-upload fallback for the BoB snapshot feed.

    Expected columns (header row required, order-independent):
      ``salesperson_email, service_offering_code, period_start,
      period_end, bob_amount, currency``

    Returns counts + a per-row error list (request-level shape errors,
    e.g. missing columns, raise 422; per-row issues like an unknown
    email do NOT abort the upload — they appear in ``errors`` so the
    operator can fix and re-upload).
    """
    csv_bytes = await file.read()
    svc = BobSnapshotService(session, actor)
    result = await svc.upload_csv(csv_bytes, source_reference)
    return CsvUploadResponse(
        rows_processed=result["rows_processed"],
        rows_inserted=result["rows_inserted"],
        rows_updated=result["rows_updated"],
        errors=[CsvUploadError(**e) for e in result["errors"]],
    )
