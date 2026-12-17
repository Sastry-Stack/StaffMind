
from __future__ import annotations

import uuid
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from src.core.deps import CurrentActor, DbSession
from src.services.document_service import DocumentService
from src.services.storage import get_storage_provider
from src.services.storage.base import UploadGrant

router = APIRouter(prefix="/api/v1/documents", tags=["documents"])

EntityType = Literal["account", "contact", "lead", "opportunity"]


def _require_browser_uploadable_storage() -> None:
    if not get_storage_provider().supports_browser_upload:
        raise HTTPException(
            status_code=503,
            detail=(
                "Document storage is not configured in this environment, so "
                "uploads cannot be accepted. Set DOCUMENT_STORAGE_PROVIDER "
                "(azure with AZURE_STORAGE_ACCOUNT_URL, or azurite with "
                "AZURE_STORAGE_CONNECTION_STRING) and restart the API."
            ),
        )


def _grant_out(g: UploadGrant) -> dict[str, Any]:
    return {
        "url": g.url,
        "method": g.method,
        "headers": g.headers,
        "expires_in_seconds": g.expires_in_seconds,
    }


class InitiateBody(BaseModel):
    entity_type: EntityType
    entity_id: uuid.UUID
    filename: str = Field(min_length=1, max_length=512)
    content_type: str = Field(min_length=1, max_length=255)
    size_bytes: int = Field(gt=0)
    checksum_sha256: str | None = Field(default=None, max_length=64)
    category: str | None = Field(default=None, max_length=32)
    tags: list[str] | None = None


class UpdateBody(BaseModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=255)
    category: str | None = Field(default=None, max_length=32)
    tags: list[str] | None = None


@router.get("")
async def list_documents(
    actor: CurrentActor,
    session: DbSession,
    entity_type: EntityType = Query(...),
    entity_id: uuid.UUID = Query(...),
) -> dict[str, Any]:
    rows = await DocumentService(session, actor).list_for_record(
        entity_type=entity_type, entity_id=entity_id
    )
    return {
        "items": [
            DocumentService.to_dict(
                r,
                mirrored=(r.entity_type.value != entity_type or r.entity_id != entity_id),
            )
            for r in rows
        ]
    }


@router.post("/initiate", status_code=201)
async def initiate_upload(
    actor: CurrentActor, session: DbSession, body: InitiateBody
) -> dict[str, Any]:
    _require_browser_uploadable_storage()
    doc, grant = await DocumentService(session, actor).initiate_upload(
        entity_type=body.entity_type,
        entity_id=body.entity_id,
        filename=body.filename,
        content_type=body.content_type,
        size_bytes=body.size_bytes,
        checksum_sha256=body.checksum_sha256,
        category=body.category,
        tags=body.tags,
    )
    return {"document": DocumentService.to_dict(doc), "upload": _grant_out(grant)}


@router.post("/{document_id}/complete")
async def complete_upload(
    actor: CurrentActor, session: DbSession, document_id: uuid.UUID
) -> dict[str, Any]:
    doc = await DocumentService(session, actor).complete_upload(document_id=document_id)
    return {"document": DocumentService.to_dict(doc)}


@router.post("/{document_id}/retry")
async def retry_upload(
    actor: CurrentActor, session: DbSession, document_id: uuid.UUID
) -> dict[str, Any]:
    _require_browser_uploadable_storage()
    doc, grant = await DocumentService(session, actor).retry_failed(
        document_id=document_id
    )
    return {"document": DocumentService.to_dict(doc), "upload": _grant_out(grant)}


@router.get("/{document_id}")
async def get_document(
    actor: CurrentActor, session: DbSession, document_id: uuid.UUID
) -> dict[str, Any]:
    doc = await DocumentService(session, actor).get(document_id)
    return {"document": DocumentService.to_dict(doc)}


@router.get("/{document_id}/download")
async def download_document(
    actor: CurrentActor, session: DbSession, document_id: uuid.UUID
) -> dict[str, Any]:
    _, grant = await DocumentService(session, actor).create_download_access(
        document_id=document_id
    )
    return {"url": grant.url, "expires_in_seconds": grant.expires_in_seconds}


@router.patch("/{document_id}")
async def update_document(
    actor: CurrentActor, session: DbSession, document_id: uuid.UUID, body: UpdateBody
) -> dict[str, Any]:
    fs = body.model_fields_set
    kwargs: dict[str, Any] = {}
    if "display_name" in fs:
        kwargs["display_name"] = body.display_name
    if "category" in fs:
        kwargs["category"] = body.category
    if "tags" in fs:
        kwargs["tags"] = body.tags
    doc = await DocumentService(session, actor).update_metadata(
        document_id=document_id, **kwargs
    )
    return {"document": DocumentService.to_dict(doc)}


@router.post("/{document_id}/archive")
async def archive_document(
    actor: CurrentActor, session: DbSession, document_id: uuid.UUID
) -> dict[str, Any]:
    doc = await DocumentService(session, actor).archive(document_id=document_id)
    return {"document": DocumentService.to_dict(doc)}


@router.post("/{document_id}/restore")
async def restore_document(
    actor: CurrentActor, session: DbSession, document_id: uuid.UUID
) -> dict[str, Any]:
    doc = await DocumentService(session, actor).restore(document_id=document_id)
    return {"document": DocumentService.to_dict(doc)}


@router.delete("/{document_id}", status_code=204, response_model=None)
async def delete_document(
    actor: CurrentActor, session: DbSession, document_id: uuid.UUID
) -> None:
    await DocumentService(session, actor).soft_delete(document_id=document_id)
