
from __future__ import annotations

import asyncio
import uuid as _uuid
from unittest.mock import AsyncMock, MagicMock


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


def test_consent_false_rejects_and_writes_audit_log_only() -> None:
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

    assert outcome == {
        "accepted": False,
        "reason": "consent_not_captured",
        "transcript_id": None,
    }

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


def test_consent_missing_field_rejects_fail_closed() -> None:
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
        consent_captured=None,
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


def test_consent_true_persists_transcript_with_consent_stamp() -> None:
    from src.models.audit_log import AuditLog
    from src.models.activity_transcript import MeetingTranscript
    from src.services.transcript_service import TranscriptService

    actor = _mk_actor()
    session = _mk_session_capturing_adds()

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

    assert not any(
        a.action == "transcript.rejected_no_consent" for a in audits
    ), "Consented ingest must NOT emit a rejection audit row."
    assert any(a.action == "transcript.received" for a in audits), (
        "Consented ingest still emits the standard transcript.received audit."
    )


def test_rejection_outcome_shape_matches_webhook_router_response() -> None:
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

    assert set(outcome.keys()) >= {"accepted", "reason", "transcript_id"}
    assert outcome["accepted"] is False
    assert outcome["reason"] == "consent_not_captured"
    assert outcome["transcript_id"] is None

    body = {"status": "rejected" if not outcome["accepted"] else "ok",
            "reason": outcome["reason"]}
    assert body == {"status": "rejected", "reason": "consent_not_captured"}


def test_create_pending_refuses_non_consented_call_directly() -> None:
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
