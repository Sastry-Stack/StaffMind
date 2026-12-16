"""Transcript + transcript-tag HTTP routes — Phase 2b.

Spec: §05.10, §06.05, §06.16, FR-AN-01..06.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from src.core.deps import CurrentActor, DbSession
from src.models.activity_transcript import TagType
from src.services.transcript_service import TranscriptService
from src.services.transcript_tag_service import TranscriptTagService

router = APIRouter(prefix="/api/v1", tags=["transcripts"])


# ---------- Transcripts ----------

class TranscriptRead(BaseModel):
    id: uuid.UUID
    meeting_id: str | None
    provider: str
    recorded_at: datetime
    processed_status: str
    consent_captured: bool
    object_key: str | None


def _to_transcript_read(t: Any) -> TranscriptRead:
    return TranscriptRead(
        id=t.id,
        meeting_id=t.meeting_id,
        provider=t.provider.value,
        recorded_at=t.recorded_at,
        processed_status=t.processed_status.value,
        consent_captured=t.consent_captured,
        object_key=t.object_key,
    )


@router.get("/transcripts/{transcript_id}", response_model=TranscriptRead)
async def get_transcript(
    actor: CurrentActor, session: DbSession, transcript_id: uuid.UUID
) -> TranscriptRead:
    svc = TranscriptService(session, actor)
    return _to_transcript_read(await svc.get(transcript_id))


@router.post(
    "/transcripts/{transcript_id}/reprocess",
    response_model=dict[str, int],
)
async def reprocess(
    actor: CurrentActor, session: DbSession, transcript_id: uuid.UUID
) -> dict[str, int]:
    svc = TranscriptService(session, actor)
    return await svc.process(transcript_id)


# ---------- Transcript tags (HITL) ----------

class TagRead(BaseModel):
    id: uuid.UUID
    transcript_id: uuid.UUID
    tag_type: str
    tag_content: str | None
    confidence: float
    entity_type: str
    entity_id: uuid.UUID
    approval_status: str


def _to_tag_read(t: Any) -> TagRead:
    return TagRead(
        id=t.id,
        transcript_id=t.transcript_id,
        tag_type=t.tag_type.value,
        tag_content=t.tag_content,
        confidence=float(t.confidence),
        entity_type=t.entity_type,
        entity_id=t.entity_id,
        approval_status=t.approval_status.value,
    )


class TagList(BaseModel):
    items: list[TagRead]
    total: int


@router.get("/transcript-tags/pending", response_model=TagList)
async def list_pending_tags(
    actor: CurrentActor,
    session: DbSession,
    transcript_id: uuid.UUID | None = Query(default=None),
    tag_type: TagType | None = Query(default=None),
) -> TagList:
    svc = TranscriptTagService(session, actor)
    items, total = await svc.list_pending(
        transcript_id=transcript_id, tag_type=tag_type
    )
    return TagList(items=[_to_tag_read(t) for t in items], total=total)


class ApproveTagPayload(BaseModel):
    entity_type: str = Field(..., pattern="^(opportunities|accounts|contacts|leads)$")
    entity_id: uuid.UUID
    broadcast: bool = True
    owner_user_id: uuid.UUID | None = None
    due_date: date | None = None


@router.post("/transcript-tags/{tag_id}/approve", response_model=TagRead)
async def approve_tag(
    actor: CurrentActor,
    session: DbSession,
    tag_id: uuid.UUID,
    body: ApproveTagPayload,
) -> TagRead:
    svc = TranscriptTagService(session, actor)
    return _to_tag_read(await svc.approve(
        tag_id,
        entity_type=body.entity_type,
        entity_id=body.entity_id,
        broadcast=body.broadcast,
        owner_user_id=body.owner_user_id,
        due_date=body.due_date,
    ))


class RejectTagPayload(BaseModel):
    reason: str | None = Field(default=None, max_length=2000)


@router.post("/transcript-tags/{tag_id}/reject", response_model=TagRead)
async def reject_tag(
    actor: CurrentActor,
    session: DbSession,
    tag_id: uuid.UUID,
    body: RejectTagPayload | None = None,
) -> TagRead:
    svc = TranscriptTagService(session, actor)
    return _to_tag_read(await svc.reject(
        tag_id, reason=body.reason if body else None
    ))
