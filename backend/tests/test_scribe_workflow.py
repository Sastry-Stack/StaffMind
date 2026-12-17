
from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from src.core.exceptions import Validation
from src.services import transcript_service as ts
from src.services.base import ActorContext


def _svc() -> ts.TranscriptService:
    actor = ActorContext(
        org_id=uuid.uuid4(), user_id=uuid.uuid4(), role="sales_rep",
        region_id=uuid.uuid4(), is_restricted_partner=False,
    )
    return ts.TranscriptService(session=None, actor=actor)


def test_workflow_declares_the_ordered_steps():
    assert ts.SCRIBE_STEPS == (
        "validate", "anchor", "ensure_text", "extract", "embed",
        "persist_pending_tags", "post_meeting", "notify_owner",
        "reassess_coach", "complete",
    )


def test_extraction_is_time_bounded():
    assert ts._SCRIBE_EXTRACTION_TIMEOUT_S > 0


def test_validate_rejects_a_transcript_with_no_text_source():
    t = SimpleNamespace(transcript_text=None, object_key=None)
    with pytest.raises(Validation):
        _svc()._validate_processable(t)


def test_validate_accepts_inline_text_or_object_key():
    _svc()._validate_processable(SimpleNamespace(transcript_text="hi", object_key=None))
    _svc()._validate_processable(SimpleNamespace(transcript_text=None, object_key="k"))


def test_process_is_the_thin_governed_entrypoint():
    import inspect

    proc = inspect.getsource(ts.TranscriptService.process)
    assert "_validate_processable" in proc
    assert "_run_scribe_workflow" in proc
