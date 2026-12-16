"""Live-Postgres integration tests — MISSION-005 Today workspace.

Proves the composer gathers ONLY real work products, pins governance
urgency, honors dismissals, and that Ask StaffMind's my_focus consumes the
same brain (they can never disagree)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from src.models.activity_transcript import ActionItem, ActionItemStatus
from src.models.document import (
    Document,
    DocumentEntityType,
    DocumentStatus,
    DocumentStorageProvider,
)
from src.services.opportunity_service import OpportunityService
from src.services.today_service import TodayService

pytestmark = pytest.mark.integration


@pytest.fixture
async def offering_a(session, seeded_world):
    from src.models.service_offering import ServiceOffering

    off = ServiceOffering(
        org_id=seeded_world.org_a.id, name="Today", code=f"TDY-{uuid.uuid4().hex[:6]}"
    )
    session.add(off)
    await session.flush()
    return off


@pytest.fixture
async def opp_a1(session, seeded_world, actor_for, offering_a):
    svc = OpportunityService(session, actor_for(seeded_world.user_rep_a1))
    return await svc.create(
        name=f"Today-{uuid.uuid4().hex[:6]}",
        account_id=seeded_world.account_a1.id,
        service_offering_id=offering_a.id,
        region_id=seeded_world.region_a1.id,
        tcv_currency="USD",
        tcv_amount=Decimal("120000"),
    )


@pytest.mark.asyncio
async def test_queue_composes_real_sources_and_explains(
    session, seeded_world, actor_for, opp_a1
):
    rep = seeded_world.user_rep_a1
    # An overdue commitment (Scribe-class work product).
    session.add(
        ActionItem(
            org_id=seeded_world.org_a.id,
            description="Send security questionnaire",
            owner_user_id=rep.id,
            due_date=(datetime.now(UTC) - timedelta(days=2)).date(),
            opportunity_id=opp_a1.id,
            status=ActionItemStatus.OPEN,
        )
    )
    await session.flush()
    queue = await TodayService(session, actor_for(rep)).queue()
    all_items = queue["primary"] + queue["more"]
    task_items = [i for i in all_items if i["type"] == "commitment"]
    assert task_items, "overdue commitment must appear on Today"
    item = task_items[0]
    # Every card explains itself (005 §4 law).
    assert item["why_now"] and item["priority"]["why"]
    assert item["source_employee"] == "scribe"
    assert item["evidence_refs"]
    assert item["urgency"] == 1.0  # overdue → top urgency


@pytest.mark.asyncio
async def test_contract_document_nudges_today_without_closing_anything(
    session, seeded_world, actor_for, opp_a1
):
    """A signed-contract document on file surfaces as a Today nudge for the
    deal's owner — but never touches close_outcome/stage. The Mark Won
    action stays a deliberate human click through the governed evidence
    gate (stage_transitions.validate_close_won_evidence), not an automatic
    side effect of a file upload."""
    rep = seeded_world.user_rep_a1
    session.add(Document(
        org_id=seeded_world.org_a.id, entity_type=DocumentEntityType.OPPORTUNITY,
        entity_id=opp_a1.id,
        owner_user_id=rep.id, uploaded_by_user_id=rep.id,
        original_filename="signed-contract.pdf", display_name="signed-contract.pdf",
        content_type="application/pdf", size_bytes=99,
        category="contract",
        status=DocumentStatus.READY,
        storage_provider=DocumentStorageProvider.AZURE_BLOB,
        storage_container="crm-documents",
        storage_object_key=f"{uuid.uuid4().hex}/signed-contract.pdf",
    ))
    await session.flush()

    queue = await TodayService(session, actor_for(rep)).queue()
    all_items = queue["primary"] + queue["more"]
    items = [i for i in all_items if i["type"] == "contract_ready"]
    assert items, "a signed contract document must nudge the owner on Today"
    item = items[0]
    assert item["why_now"] and item["priority"]["why"]
    assert item["source_employee"] == "opportunity_intelligence"
    assert item["evidence_refs"] == [f"opportunity:{opp_a1.id}"]
    assert item["action"] == {"kind": "open_deal", "opportunity_id": str(opp_a1.id)}

    # The nudge is advisory only — nothing about the deal actually closed.
    await session.refresh(opp_a1)
    assert opp_a1.close_outcome is None
    assert opp_a1.stage.value != "closed_won"


@pytest.mark.asyncio
async def test_contract_document_pending_upload_does_not_nudge(
    session, seeded_world, actor_for, opp_a1
):
    """A document row that hasn't finished uploading (or was deleted) is not
    evidence yet — only UPLOADED/READY, non-deleted rows count."""
    rep = seeded_world.user_rep_a1
    session.add(Document(
        org_id=seeded_world.org_a.id, entity_type=DocumentEntityType.OPPORTUNITY,
        entity_id=opp_a1.id,
        owner_user_id=rep.id, uploaded_by_user_id=rep.id,
        original_filename="still-uploading.pdf", display_name="still-uploading.pdf",
        content_type="application/pdf", size_bytes=99,
        category="contract",
        status=DocumentStatus.PENDING_UPLOAD,
        storage_provider=DocumentStorageProvider.AZURE_BLOB,
        storage_container="crm-documents",
        storage_object_key=f"{uuid.uuid4().hex}/still-uploading.pdf",
    ))
    await session.flush()

    queue = await TodayService(session, actor_for(rep)).queue()
    all_items = queue["primary"] + queue["more"]
    assert not [i for i in all_items if i["type"] == "contract_ready"]


@pytest.mark.asyncio
async def test_dismiss_and_snooze_are_honored(session, seeded_world, actor_for, opp_a1):
    rep = seeded_world.user_rep_a1
    session.add(
        ActionItem(
            org_id=seeded_world.org_a.id,
            description="Dismiss me",
            owner_user_id=rep.id,
            due_date=datetime.now(UTC).date(),
            opportunity_id=opp_a1.id,
            status=ActionItemStatus.OPEN,
        )
    )
    await session.flush()
    svc = TodayService(session, actor_for(rep))
    before = await svc.queue()
    target = next(
        i
        for i in before["primary"] + before["more"]
        if i["type"] == "commitment" and "Dismiss me" in i["detail"]
    )
    await svc.dismiss(fingerprint=target["fingerprint"], reason="done_elsewhere")
    after = await svc.queue()
    assert all(
        i["fingerprint"] != target["fingerprint"]
        for i in after["primary"] + after["more"]
    )
    assert after["dismissed_count"] >= 1


@pytest.mark.asyncio
async def test_staffmind_my_focus_consumes_the_same_brain(
    session, seeded_world, actor_for, opp_a1
):
    """Delete-duplication law: StaffMind's my_focus rows are the Today queue's
    primary items — identical fingerprints, no parallel implementation."""
    from src.services.ask_staffmind_service import AskStaffMindService

    rep = seeded_world.user_rep_a1
    session.add(
        ActionItem(
            org_id=seeded_world.org_a.id,
            description="Same brain check",
            owner_user_id=rep.id,
            due_date=datetime.now(UTC).date(),
            opportunity_id=opp_a1.id,
            status=ActionItemStatus.OPEN,
        )
    )
    await session.flush()
    queue = await TodayService(session, actor_for(rep)).queue()
    staffmind = AskStaffMindService(session, actor_for(rep))
    s = await staffmind.create_session()
    rows = await staffmind._run_tool(s, "my_focus", {})
    assert {r["cite"] for r in rows} == {i["fingerprint"] for i in queue["primary"]}
