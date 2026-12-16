"""V&R § 12.2 — transcript consent enforcement (fail-closed).

V&R verbatim: "Meeting transcripts are stored only with explicit consent
and are subject to retention configuration."

These tests lock the fail-closed behaviour of
`TranscriptService.ingest()`:

  * payload with `consent_captured=False`         → rejected, no row
                                                    persisted, audit_log
                                                    rejection emitted
  * payload missing `consent_captured` entirely   → rejected (same as
                                                    False — fail-closed)
  * payload with `consent_captured=True`          → persisted normally
  * rejection outcome is a structured dict the webhook router can
    convert directly to an HTTP response body

The tests use AsyncMock-based session fakes (same pattern as
tests/test_phase5.py) so they do not require a live Postgres connection.
"""

from __future__ import annotations

import asyncio
import uuid as _uuid
from unittest.mock import AsyncMock, MagicMock


# --- helpers ---------------------------------------------------------------


def _mk_actor(role: str = "delivery_pmo_system"):
    from src.services.base import ActorContext

    return ActorContext(
        org_id=_uuid.uuid4(),
        user_id=_uuid.uuid4(),
        role=role,
        region_id=_uuid.uuid4(),
        is_restricted_partner=False,
    )


def _mk_session_capturing_adds():
    """Return an AsyncMock session that records `session.add(...)` calls."""
    session = AsyncMock()
    session.add = MagicMock()
    session.flush = AsyncMock()
    return session


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


# --- 1. consent=False → reject + audit, no persist ------------------------


def test_consent_false_rejects_and_writes_audit_log_only() -> None:
    """consent_captured=False → no MeetingTranscript row added, but an
    AuditLog row with action='transcript.rejected_no_consent' IS added."""
    from src.models.audit_log import AuditLog
    from src.models.activity_transcript import MeetingTranscript
    from src.services.transcript_service import TranscriptService

    actor = _mk_actor()
    session = _mk_session_capturing_adds()
    svc = TranscriptService(session, actor)

    outcome = _run(svc.ingest(
        meeting_id="mtg-abc-1",
        provider="teams_native",
        recording_url=None,
        transcript_url=None,
        occurred_at="2026-05-14T10:00:00Z",
        participants=[],
        consent_captured=False,
        consent_evidence_ref=None,
        source_provider="teams_native",
        external_id="mtg-abc-1",
    ))

    # Structured outcome the webhook router can hand straight back.
    assert outcome == {
        "accepted": False,
        "reason": "consent_not_captured",
        "transcript_id": None,
    }

    # session.add was called — but only with the AuditLog, NOT a transcript.
    added_models = [call.args[0] for call in session.add.call_args_list]
    transcript_adds = [m for m in added_models if isinstance(m, MeetingTranscript)]
    audit_adds = [m for m in added_models if isinstance(m, AuditLog)]

    assert transcript_adds == [], (
        "V&R § 12.2: a non-consented payload must NOT persist a "
        "meeting_transcripts row."
    )
    assert len(audit_adds) == 1, (
        "V&R § 12.2: rejection must leave a single audit_log trail row."
    )
    audit = audit_adds[0]
    assert audit.action == "transcript.rejected_no_consent"
    assert audit.entity_type == "meeting_transcripts"
    assert audit.entity_id is None
    assert audit.context["reason"] == "consent_not_captured"
    assert audit.context["source_provider"] == "teams_native"
    assert audit.context["external_id"] == "mtg-abc-1"
    assert audit.context["recorded_at"] == "2026-05-14T10:00:00Z"


# --- 2. consent missing → reject (same behaviour as False) ----------------


def test_consent_missing_field_rejects_fail_closed() -> None:
    """consent_captured=None (field omitted by the provider) → same
    fail-closed rejection path as consent_captured=False."""
    from src.models.audit_log import AuditLog
    from src.models.activity_transcript import MeetingTranscript
    from src.services.transcript_service import TranscriptService

    actor = _mk_actor()
    session = _mk_session_capturing_adds()
    svc = TranscriptService(session, actor)

    outcome = _run(svc.ingest(
        meeting_id="mtg-missing-1",
        provider="teams_native",
        recording_url=None,
        transcript_url=None,
        occurred_at="2026-05-14T11:00:00Z",
        participants=[],
        consent_captured=None,  # field omitted entirely
        consent_evidence_ref=None,
        source_provider="teams_native",
        external_id="mtg-missing-1",
    ))

    assert outcome["accepted"] is False
    assert outcome["reason"] == "consent_not_captured"
    assert outcome["transcript_id"] is None

    added_models = [call.args[0] for call in session.add.call_args_list]
    assert not any(isinstance(m, MeetingTranscript) for m in added_models), (
        "V&R § 12.2: missing consent_captured field must NOT persist a row."
    )
    assert any(
        isinstance(m, AuditLog) and m.action == "transcript.rejected_no_consent"
        for m in added_models
    ), "V&R § 12.2: missing-consent rejection must still emit an audit_log row."


# --- 3. consent=True → persisted normally ---------------------------------


def test_consent_true_persists_transcript_with_consent_stamp() -> None:
    """consent_captured=True → MeetingTranscript row added with
    consent_captured=True stamped on it; no rejection audit row."""
    from src.models.audit_log import AuditLog
    from src.models.activity_transcript import MeetingTranscript
    from src.services.transcript_service import TranscriptService

    actor = _mk_actor()
    session = _mk_session_capturing_adds()

    # `create_pending` first runs SELECT-by-meeting_id (idempotency check);
    # return None so it proceeds to insert.
    existing_res = MagicMock()
    existing_res.scalar_one_or_none = MagicMock(return_value=None)
    session.execute = AsyncMock(return_value=existing_res)

    svc = TranscriptService(session, actor)

    outcome = _run(svc.ingest(
        meeting_id="mtg-ok-1",
        provider="teams_native",
        recording_url="https://example/rec",
        transcript_url=None,
        occurred_at="2026-05-14T12:00:00Z",
        participants=[{"email": "a@b.c"}],
        consent_captured=True,
        consent_evidence_ref="banner-v1",
        source_provider="teams_native",
        external_id="mtg-ok-1",
    ))

    assert outcome["accepted"] is True
    assert outcome["reason"] is None
    assert outcome["transcript_id"] is not None

    added_models = [call.args[0] for call in session.add.call_args_list]
    transcripts = [m for m in added_models if isinstance(m, MeetingTranscript)]
    audits = [m for m in added_models if isinstance(m, AuditLog)]

    assert len(transcripts) == 1, (
        "Consented ingest must persist exactly one MeetingTranscript row."
    )
    t = transcripts[0]
    assert t.consent_captured is True, (
        "Persisted row must carry consent_captured=True (V&R § 12.2)."
    )
    assert t.consent_evidence_ref == "banner-v1"

    # The only audit row on the happy path is transcript.received — never
    # transcript.rejected_no_consent.
    assert not any(
        a.action == "transcript.rejected_no_consent" for a in audits
    ), "Consented ingest must NOT emit a rejection audit row."
    assert any(a.action == "transcript.received" for a in audits), (
        "Consented ingest still emits the standard transcript.received audit."
    )


# --- 4. rejection payload is router-shaped --------------------------------


def test_rejection_outcome_shape_matches_webhook_router_response() -> None:
    """The rejection outcome must be a dict the webhook router can
    convert straight into HTTP 202 body {status: rejected, reason: ...}."""
    from src.services.transcript_service import TranscriptService

    actor = _mk_actor()
    session = _mk_session_capturing_adds()
    svc = TranscriptService(session, actor)

    outcome = _run(svc.ingest(
        meeting_id="mtg-shape-1",
        provider="fireflies",
        recording_url=None,
        transcript_url=None,
        occurred_at=None,
        participants=[],
        consent_captured=False,
        consent_evidence_ref=None,
        source_provider="fireflies",
        external_id="ff-1234",
    ))

    # Required keys for the router to build its 202 response.
    assert set(outcome.keys()) >= {"accepted", "reason", "transcript_id"}
    assert outcome["accepted"] is False
    assert outcome["reason"] == "consent_not_captured"
    assert outcome["transcript_id"] is None

    # The webhook router's actual response body string — prove it's
    # buildable from the outcome alone, without further lookups.
    body = {"status": "rejected" if not outcome["accepted"] else "ok",
            "reason": outcome["reason"]}
    assert body == {"status": "rejected", "reason": "consent_not_captured"}


# --- 5. create_pending defence in depth ----------------------------------


def test_create_pending_refuses_non_consented_call_directly() -> None:
    """Defence in depth: even if a future caller bypasses ingest() and
    invokes create_pending() with consent_captured=False, it must raise
    rather than silently persist."""
    import pytest

    from src.core.exceptions import Validation
    from src.services.transcript_service import TranscriptService

    actor = _mk_actor()
    session = _mk_session_capturing_adds()
    svc = TranscriptService(session, actor)

    with pytest.raises(Validation):
        _run(svc.create_pending(
            meeting_id="mtg-direct-1",
            provider="teams_native",
            recording_url=None,
            transcript_url=None,
            occurred_at=None,
            participants=[],
            consent_captured=False,
            consent_evidence_ref=None,
        ))
