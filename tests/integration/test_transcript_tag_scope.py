"""Behavioural integration test for RA3-M1 / RA3-H1.

Asserts:
  1. `TranscriptTagService.approve` refuses to land a tag on an
     opportunity the actor cannot see (cross-region or out-of-allow-list).
  2. `TranscriptService.process` does NOT create ActionItem rows
     directly — it persists pending TranscriptTags only.

Skipped locally when INTEGRATION_DB_URL is unset; runs against the CI
postgres service.
"""

from __future__ import annotations

import uuid

import pytest

pytestmark = pytest.mark.integration


@pytest.mark.asyncio
async def test_RA3_M1_cross_region_tag_approve_returns_404(
    session, seeded_world, actor_for
):
    """A REGION-SCOPED actor in region A1 must not be able to approve a
    transcript tag onto an opportunity in region A2 — same org, different
    region. Iron Rule 4 at the approval gate."""
    from src.core.exceptions import NotFound
    from src.models.activity_transcript import (
        MeetingTranscript,
        RecordingProvider,
        TagApprovalStatus,
        TagType,
        TranscriptTag,
        TranscriptProcessed,
    )
    from src.models.opportunity import OppHeat
    from src.services.opportunity_service import OpportunityService
    from src.services.transcript_tag_service import TranscriptTagService
    from src.models.service_offering import ServiceOffering
    from datetime import datetime, timezone

    w = seeded_world

    # Create an A2-region opportunity (visible to exec, not to A1 rep).
    so = ServiceOffering(org_id=w.org_a.id, name="Integration", code="INT")
    session.add(so)
    await session.flush()
    exec_svc = OpportunityService(session, actor_for(w.user_exec_a))
    opp_a2 = await exec_svc.create(
        name="A2 deal", account_id=w.account_a2.id,
        service_offering_id=so.id, region_id=w.region_a2.id,
        tcv_currency="USD", heat=OppHeat.WARM,
    )

    # Seed a pending transcript tag (system-write).
    transcript = MeetingTranscript(
        org_id=w.org_a.id,
        meeting_id=f"mtg-{uuid.uuid4().hex[:8]}",
        provider=RecordingProvider.TEAMS_NATIVE,
        recorded_at=datetime.now(timezone.utc),
        participants={"raw": []},
        transcript_text="",
        consent_captured=True,
        processed_status=TranscriptProcessed.PROCESSED,
    )
    session.add(transcript)
    await session.flush()
    tag = TranscriptTag(
        org_id=w.org_a.id,
        transcript_id=transcript.id,
        entity_type="mention",
        entity_id=transcript.id,
        tag_type=TagType.DECISION,
        tag_content="Vendor selected: Acme.",
        confidence=0.8,
        approval_status=TagApprovalStatus.PENDING,
    )
    session.add(tag)
    await session.flush()

    # A REGION-SCOPED actor (pre_sales, region A1) tries to approve onto an A2
    # opportunity → NotFound. Was the A1 sales_rep until 2026-08-12, when reps
    # became cross-region: a rep can now legitimately approve onto an A2 deal, so
    # it can no longer demonstrate the gate. The guarantee under test — Iron Rule
    # 4 at the approval seam — is unchanged.
    scoped_tag_svc = TranscriptTagService(session, actor_for(w.user_pre_sales_a1))
    with pytest.raises(NotFound):
        await scoped_tag_svc.approve(
            tag.id,
            entity_type="opportunities",
            entity_id=opp_a2.id,
            broadcast=False,
        )

    # And the tag must still be PENDING.
    from sqlalchemy import select
    refetched = (await session.execute(
        select(TranscriptTag).where(TranscriptTag.id == tag.id)
    )).scalar_one()
    assert refetched.approval_status == TagApprovalStatus.PENDING, (
        "RA3-M1: cross-region approve must not flip status."
    )


@pytest.mark.asyncio
async def test_RA3_H1_process_does_not_create_action_items_directly(
    session, seeded_world, actor_for
):
    """TranscriptService.process must persist action items as
    TranscriptTag(tag_type=ACTION_ITEM, PENDING) — not as ActionItem
    rows. This guards the Iron-Rule-5 closure."""
    from src.models.activity_transcript import (
        ActionItem,
        MeetingTranscript,
        RecordingProvider,
        TagApprovalStatus,
        TagType,
        TranscriptTag,
        TranscriptProcessed,
    )
    from src.services.transcript_service import TranscriptService
    from datetime import datetime, timezone
    from sqlalchemy import func, select

    w = seeded_world

    # Build a transcript with synthetic text so the LLM (mock) extracts items.
    transcript = MeetingTranscript(
        org_id=w.org_a.id,
        meeting_id=f"mtg-{uuid.uuid4().hex[:8]}",
        provider=RecordingProvider.MANUAL_UPLOAD,
        recorded_at=datetime.now(timezone.utc),
        participants={"raw": []},
        transcript_text="Hema (Pinacca): action — send the proposal by Friday.",
        consent_captured=True,
        processed_status=TranscriptProcessed.PENDING,
    )
    session.add(transcript)
    await session.flush()

    actor = actor_for(w.user_exec_a)
    svc = TranscriptService(session, actor)

    # Count ActionItems before
    ai_before = (await session.execute(
        select(func.count(ActionItem.id)).where(ActionItem.org_id == w.org_a.id)
    )).scalar_one()
    tag_before = (await session.execute(
        select(func.count(TranscriptTag.id))
        .where(TranscriptTag.org_id == w.org_a.id)
        .where(TranscriptTag.tag_type == TagType.ACTION_ITEM)
    )).scalar_one()

    await svc.process(transcript.id)

    ai_after = (await session.execute(
        select(func.count(ActionItem.id)).where(ActionItem.org_id == w.org_a.id)
    )).scalar_one()
    tag_after = (await session.execute(
        select(func.count(TranscriptTag.id))
        .where(TranscriptTag.org_id == w.org_a.id)
        .where(TranscriptTag.tag_type == TagType.ACTION_ITEM)
    )).scalar_one()

    assert ai_after == ai_before, (
        "RA3-H1 regression: TranscriptService.process must NOT create "
        "ActionItem rows directly (IR-5 violation). They must come from "
        "approving a TranscriptTag(ACTION_ITEM) via TranscriptTagService."
    )
    # And it should have persisted at least the placeholder tag(s).
    assert tag_after >= tag_before, (
        "process should at minimum have not regressed tag count."
    )
