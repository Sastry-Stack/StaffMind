
from __future__ import annotations

import uuid
from datetime import datetime, timezone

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


@pytest.mark.asyncio
async def test_extraction_degraded_mode_marks_failed_not_stuck_pending(
    session, seeded_world, actor_for, monkeypatch
):
    from src.core.exceptions import DegradedMode

    class _BrokenLLMClient:
        async def complete(self, *args, **kwargs):
            raise DegradedMode("ANTHROPIC_API_KEY not configured.")

    monkeypatch.setattr(
        "src.integrations.llm.get_llm_client", lambda: _BrokenLLMClient()
    )

    w = seeded_world
    transcript = MeetingTranscript(
        org_id=w.org_a.id,
        meeting_id=f"mtg-{uuid.uuid4().hex[:8]}",
        provider=RecordingProvider.MANUAL_UPLOAD,
        recorded_at=datetime.now(timezone.utc),
        participants={"raw": []},
        transcript_text="Met with the customer about renewal terms.",
        consent_captured=True,
        processed_status=TranscriptProcessed.PENDING,
    )
    session.add(transcript)
    await session.flush()

    svc = TranscriptService(session, actor_for(w.user_exec_a))
    await svc.process(transcript.id)

    await session.refresh(transcript)
    assert transcript.processed_status == TranscriptProcessed.FAILED, (
        "A transcript whose extraction degrades must land on FAILED — "
        "never stuck at PENDING (which the 15-minute sweep retries forever)."
    )

    audit = (
        await session.execute(
            select(AuditLog).where(
                AuditLog.entity_id == transcript.id,
                AuditLog.action == "transcript.extraction_failed",
            )
        )
    ).scalars().first()
    assert audit is not None, "The degraded-mode failure must be audited, not silent."
