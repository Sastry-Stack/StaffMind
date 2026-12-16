"""Net-new-company lead visibility (2026-07-10 review).

A lead on the net-new-company branch has account_id NULL by design (rule
11's canonical scenario). The activity/action-item scoping joins were
INNER joins on the resolved account — the coalesce came back NULL and the
row was dropped for every region-scoped role: a rep logged a call on
their own lead and their own timeline rendered empty (leadership saw
everything; Today disagreed with the Tasks tab).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest

from src.models.activity_transcript import ActivityType
from src.services.activity_service import ActivityService
from src.services.lead_service import LeadService

pytestmark = pytest.mark.integration


@pytest.mark.asyncio
async def test_null_account_lead_activity_visible_to_owner(
    session, seeded_world, actor_for
):
    from src.models.lead_source import LeadSource

    w = seeded_world
    rep = actor_for(w.user_rep_a1)
    session.add(LeadSource(org_id=w.org_a.id, code="referral", label="Referral"))
    await session.flush()
    lead = await LeadService(session, rep).create(
        subject=f"NetNew-{uuid.uuid4().hex[:6]}",
        source_channel="referral",
        region_id=w.region_a1.id,
        # No account — the explicit net-new-company branch.
    )
    assert lead.account_id is None

    asvc = ActivityService(session, rep)
    act = await asvc.create(
        activity_type=ActivityType.CALL,
        occurred_at=datetime.now(UTC),
        subject="First call on my net-new lead",
        lead_id=lead.id,
    )
    rows, total = await asvc.list(lead_id=lead.id)
    assert any(a.id == act.id for a in rows), (
        "the OWNER's own logged call must be visible on a NULL-account lead"
    )
    assert total >= 1

    # And the same for a task anchored to that lead.
    ai = await asvc.create_action_item(
        description="Follow up with the net-new company",
        owner_user_id=rep.user_id,
        owner_role=None,
        due_date=None,
        lead_id=lead.id,
    )
    items, _ = await asvc.list_action_items(lead_id=lead.id)
    assert any(i.id == ai.id for i in items)

    # Cross-region rep still sees neither (region held via the lead's own
    # region_id).
    other = ActivityService(session, actor_for(w.user_pre_sales_a2))
    rows2, _ = await other.list(lead_id=lead.id)
    assert all(a.id != act.id for a in rows2)
