"""Manual meeting capture — the human door into the Scribe pipeline.

`POST /api/v1/meetings/capture` lets any authenticated seller paste real
meeting notes / a transcript from ANY source (Zoom, phone, in-person) and
get the identical AI treatment as an autonomous Teams meeting: summary,
commitments, a follow-up draft queued for approval, and a Deal Coach
reassessment. Dual-path by design — manual on top of autonomy — and it
needs no external integration, so it works in production the day you deploy.

Processing is async: we persist the transcript and enqueue the same
`process_transcript` Celery task the Teams webhook uses (one brain). The
15-minute `sweep_pending_transcripts` beat re-enqueues any dropped hand-off,
so processing is delayed at worst, never lost. Poll
`GET /api/v1/transcripts/{id}` for `processed_status`, or watch the owner's
Today queue — the Scribe surfaces its work there.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, status
from pydantic import BaseModel, Field

from src.core.deps import CurrentActor, DbSession
from src.core.logging import get_logger
from src.services.transcript_service import TranscriptService

log = get_logger(__name__)

router = APIRouter(prefix="/api/v1/meetings", tags=["meetings"])


class Participant(BaseModel):
    name: str | None = None
    email: str | None = None


class MeetingCaptureRequest(BaseModel):
    """Everything a rep types after a call. Only `transcript_text` and the
    `consent_attested` checkbox are required; a deal can be picked explicitly
    or left to auto-anchor from participant emails."""

    transcript_text: str = Field(
        min_length=1,
        description="The meeting notes / transcript, pasted as plain text.",
    )
    title: str | None = Field(
        default=None, description="Optional human label, e.g. 'Pilot kickoff call'."
    )
    participants: list[Participant] = Field(
        default_factory=list,
        description=(
            "Who was in the room. Emails let the Scribe auto-anchor the "
            "meeting to a deal and address the follow-up."
        ),
    )
    occurred_at: str | None = Field(
        default=None, description="ISO-8601 timestamp of the meeting (optional)."
    )
    opportunity_id: uuid.UUID | None = Field(
        default=None,
        description=(
            "Anchor explicitly to this deal. Omit to let the pipeline "
            "resolve it from participant emails (auto-anchor)."
        ),
    )
    consent_attested: bool = Field(
        description=(
            "You confirm the meeting participants consented to this note "
            "being stored and processed. Required (fail-closed)."
        ),
    )


class MeetingCaptureResponse(BaseModel):
    transcript_id: uuid.UUID
    status: str
    anchored_opportunity_id: uuid.UUID | None = None


@router.post(
    "/capture",
    response_model=MeetingCaptureResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def capture_meeting(
    actor: CurrentActor,
    session: DbSession,
    body: MeetingCaptureRequest,
) -> MeetingCaptureResponse:
    """Capture a meeting manually and run it through the Scribe.

    202 Accepted: the transcript is persisted and queued for processing.
    The AI results (summary, commitments, follow-up draft) land shortly
    after and notify the deal owner.
    """
    svc = TranscriptService(session, actor)
    transcript = await svc.capture_manual(
        transcript_text=body.transcript_text,
        participants=[p.model_dump(exclude_none=True) for p in body.participants],
        occurred_at=body.occurred_at,
        opportunity_id=body.opportunity_id,
        consent_attested=body.consent_attested,
        title=body.title,
    )

    # Enqueue the same async processing the Teams webhook uses. Best-effort:
    # the sweep_pending_transcripts beat re-enqueues stale PENDING rows, so a
    # dropped hand-off is delayed, never lost (H-11).
    try:
        from src.jobs.tasks import process_transcript

        process_transcript.delay(str(actor.org_id), str(transcript.id))
    except Exception as exc:  # broker may be down in dev
        # Not silent (IR-8): the sweep_pending_transcripts beat re-enqueues
        # stale PENDING rows, so a dropped hand-off is delayed, never lost.
        log.warning(
            "meeting_capture.enqueue_failed",
            transcript_id=str(transcript.id),
            error=str(exc),
        )

    return MeetingCaptureResponse(
        transcript_id=transcript.id,
        status="processing",
        anchored_opportunity_id=body.opportunity_id,
    )
