
from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import select

from src.models.activity_transcript import (
    MeetingTranscript,
    RecordingProvider,
    TranscriptProcessed,
)
from src.models.audit_log import AuditLog
from src.services.transcript_service import TranscriptService

pytestmark = pytest.mark.integration


class _HangingClient:

    provider = "hang"

    async def complete(self, **_kwargs):
        await asyncio.sleep(5)
        raise AssertionError("should have timed out")

    async def embed(self, **_kwargs):
        return [0.0]


@pytest.mark.asyncio
async def test_extraction_timeout_lands_on_failed(
    session, seeded_world, actor_for, monkeypatch
):
    import src.integrations.llm as llm_mod
    import src.services.transcript_service as ts

    monkeypatch.setattr(ts, "_SCRIBE_EXTRACTION_TIMEOUT_S", 0.05)
    monkeypatch.setattr(llm_mod, "get_llm_client", lambda: _HangingClient())

    w = seeded_world
    t = MeetingTranscript(
        org_id=w.org_a.id,
        meeting_id=f"mtg-{uuid.uuid4().hex[:8]}",
        provider=RecordingProvider.MANUAL_UPLOAD,
        recorded_at=datetime.now(UTC),
        participants={"raw": []},
        transcript_text="Quarterly review. Renewal on track. Send proposal Friday.",
        consent_captured=True,
        processed_status=TranscriptProcessed.PENDING,
    )
    session.add(t)
    await session.flush()

    result = await TranscriptService(session, actor_for(w.user_rep_a1)).process(t.id)

    assert result == {"failed": 1}
    await session.refresh(t)
    assert t.processed_status == TranscriptProcessed.FAILED

    rows = (
        await session.execute(
            select(AuditLog)
            .where(AuditLog.action == "transcript.extraction_failed")
            .where(AuditLog.entity_id == t.id)
        )
    ).scalars().all()
    assert rows, "a timed-out extraction must be audited"
    assert rows[-1].context.get("timed_out") is True


@pytest.mark.asyncio
async def test_unprocessable_transcript_fails_closed_not_pending(
    session, seeded_world, actor_for
):
    w = seeded_world
    t = MeetingTranscript(
        org_id=w.org_a.id,
        meeting_id=f"mtg-{uuid.uuid4().hex[:8]}",
        provider=RecordingProvider.MANUAL_UPLOAD,
        recorded_at=datetime.now(UTC),
        participants={"raw": []},
        transcript_text="",
        object_key=None,
        consent_captured=True,
        processed_status=TranscriptProcessed.PENDING,
    )
    session.add(t)
    await session.flush()

    result = await TranscriptService(session, actor_for(w.user_rep_a1)).process(t.id)

    assert result == {"failed": 1}
    await session.refresh(t)
    assert t.processed_status == TranscriptProcessed.FAILED
    rows = (
        await session.execute(
            select(AuditLog)
            .where(AuditLog.action == "transcript.process_failed")
            .where(AuditLog.entity_id == t.id)
        )
    ).scalars().all()
    assert rows, "an unprocessable transcript must be audited on FAILED"


@pytest.mark.asyncio
async def test_downstream_error_fails_closed_not_pending(
    session, seeded_world, actor_for, monkeypatch
):
    import src.services.transcript_service as ts

    async def _boom(self, *_a, **_k):
        raise ValueError("unexpected extraction bug")

    monkeypatch.setattr(ts.TranscriptService, "_scribe_extract", _boom)

    w = seeded_world
    t = MeetingTranscript(
        org_id=w.org_a.id,
        meeting_id=f"mtg-{uuid.uuid4().hex[:8]}",
        provider=RecordingProvider.MANUAL_UPLOAD,
        recorded_at=datetime.now(UTC),
        participants={"raw": []},
        transcript_text="Renewal on track. Send the proposal Friday.",
        consent_captured=True,
        processed_status=TranscriptProcessed.PENDING,
    )
    session.add(t)
    await session.flush()

    result = await TranscriptService(session, actor_for(w.user_rep_a1)).process(t.id)

    assert result == {"failed": 1}
    await session.refresh(t)
    assert t.processed_status == TranscriptProcessed.FAILED
    rows = (
        await session.execute(
            select(AuditLog)
            .where(AuditLog.action == "transcript.process_failed")
            .where(AuditLog.entity_id == t.id)
        )
    ).scalars().all()
    assert rows, "a downstream bug must be audited on FAILED"
    assert rows[-1].context.get("error_type") == "ValueError"
