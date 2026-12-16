"""Scribe governed workflow — the timeout governance path, on real Postgres.

Proves the model-bound extraction step is time-bounded: a hung provider lands
the transcript on FAILED with an audited, timed_out reason — never an infinite
PENDING retry. (Behaviour parity for the happy path + the degraded path is
covered by test_journey_001_live / test_transcript_extraction_degraded_live.)
"""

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
    """A provider whose completion never returns in time."""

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

    # Tiny bound + a hanging provider → the extract step must time out.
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

    # Honest failure, not a crash or an infinite PENDING.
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
    """Input validation: empty inline text and no object_key. process() must
    FAIL-CLOSED to FAILED (never raise) — a raise out of process() would leave
    the row PENDING when run under the Celery task (no commit on the raised
    exit), and sweep_pending_transcripts would re-enqueue it every 15 minutes
    forever. FAILED is the honest terminal state (the sweep does NOT retry it).
    The _validate_processable METHOD still raises — the orchestration catches
    it (proven by test_scribe_workflow.py::test_validate_rejects_...)."""
    w = seeded_world
    t = MeetingTranscript(
        org_id=w.org_a.id,
        meeting_id=f"mtg-{uuid.uuid4().hex[:8]}",
        provider=RecordingProvider.MANUAL_UPLOAD,
        recorded_at=datetime.now(UTC),
        participants={"raw": []},
        transcript_text="",  # empty (NOT NULL satisfied) + no object_key
        object_key=None,
        consent_captured=True,
        processed_status=TranscriptProcessed.PENDING,
    )
    session.add(t)
    await session.flush()

    result = await TranscriptService(session, actor_for(w.user_rep_a1)).process(t.id)

    assert result == {"failed": 1}
    await session.refresh(t)
    assert t.processed_status == TranscriptProcessed.FAILED  # NOT left PENDING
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
    """A non-degraded, non-timeout bug anywhere in the workflow (here: an
    unexpected error raised by the extraction step) must also land the row on
    FAILED — never escape process() to become an infinite PENDING retry. This
    is the backstop the fetch/extraction handlers alone did not cover."""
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
