"""Found live: a meeting transcript whose LLM extraction call fails (e.g.
LLM_PROVIDER=claude with no ANTHROPIC_API_KEY, an Anthropic outage, a rate
limit) crashed `process()` with an unhandled DegradedMode — unlike Deal
Coach / Revenue Controller, which narrate-with-fallback on the same error.

The crash left `processed_status` stuck at PENDING forever, and
`sweep_pending_transcripts` re-enqueues any row still PENDING after 15
minutes — so a persistent misconfiguration turned every meeting capture
into a silently, infinitely-retried no-op: no summary, no commitments, no
follow-up, and the submitting rep sees nothing wrong (the capture endpoint
already returned 202).

Fix: catch DegradedMode around the extraction calls, write an honest audit
row, and land on the existing (previously unused) FAILED status — so the
transcript stops being swept and the failure is visible in the audit trail.
"""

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
    # Must NOT raise — a degraded LLM provider is an honest failure mode,
    # not a crash. The Celery task wrapping this must be able to complete.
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
