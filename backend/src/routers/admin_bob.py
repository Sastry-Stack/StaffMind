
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
    csv_bytes = await file.read()
    svc = BobSnapshotService(session, actor)
    result = await svc.upload_csv(csv_bytes, source_reference)
    return CsvUploadResponse(
        rows_processed=result["rows_processed"],
        rows_inserted=result["rows_inserted"],
        rows_updated=result["rows_updated"],
        errors=[CsvUploadError(**e) for e in result["errors"]],
    )
