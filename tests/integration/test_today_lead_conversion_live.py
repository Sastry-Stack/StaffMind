"""Today's L0 "consider converting" card — AI recommends, human decides.

A qualified, unconverted lead the viewer OWNS surfaces on Today as a
`lead_conversion` card (composition over lead state — no new store, no LLM).
The card only deep-links to the lead; conversion stays the human's governed
action. New/converted leads and other reps' leads never surface.
"""

from __future__ import annotations

import uuid

import pytest

from src.models.lead import LeadStatus, SqlStatus
from src.models.lead_source import LeadSource
from src.services.lead_service import LeadService
from src.services.today_service import TodayService

pytestmark = pytest.mark.integration


async def _lead(session, actor_for, w, *, owner, status=None):
    code = f"src{uuid.uuid4().hex[:6]}"
    session.add(LeadSource(org_id=w.org_a.id, code=code, label="T"))
    await session.flush()
    lead = await LeadService(session, actor_for(owner)).create(
        subject=f"Convert-me {uuid.uuid4().hex[:6]}",
        source_channel=code,
        region_id=w.region_a1.id,
        account_id=w.account_a1.id,
    )
    if status is not None:
        lead.status = status
        # Today's conversion queue selects on the QUALIFICATION attribute since
        # 2026-08-13 (SQL approval stopped writing status=QUALIFIED), so a
        # fixture that only set the stage would no longer be picked up. Setting
        # both keeps the test honest about what the queue actually reads.
        if status == LeadStatus.QUALIFIED:
            lead.sql_status = SqlStatus.APPROVED
        await session.flush()
    return lead


def _conversion_items(queue: dict) -> list[dict]:
    return [
        i for i in (queue["primary"] + queue["more"])
        if i["type"] == "lead_conversion"
    ]


@pytest.mark.asyncio
async def test_qualified_unconverted_lead_surfaces(session, seeded_world, actor_for):
    w = seeded_world
    lead = await _lead(session, actor_for, w, owner=w.user_rep_a1, status=LeadStatus.QUALIFIED)

    queue = await TodayService(session, actor_for(w.user_rep_a1)).queue()
    cards = _conversion_items(queue)
    mine = [c for c in cards if c["fingerprint"] == f"lead_convert:{lead.id}"]
    assert len(mine) == 1
    card = mine[0]
    # The item contract: recommendation only, evidence-carrying, deep link.
    assert card["action"]["kind"] == "open_lead"
    assert card["action"]["lead_id"] == str(lead.id)
    assert f"lead:{lead.id}" in card["evidence_refs"]
    assert card["why_now"]


@pytest.mark.asyncio
async def test_new_and_converted_leads_do_not_surface(session, seeded_world, actor_for):
    w = seeded_world
    fresh = await _lead(session, actor_for, w, owner=w.user_rep_a1)  # status NEW
    done = await _lead(session, actor_for, w, owner=w.user_rep_a1, status=LeadStatus.QUALIFIED)
    done.converted_opportunity_id = uuid.uuid4()  # already converted
    await session.flush()

    queue = await TodayService(session, actor_for(w.user_rep_a1)).queue()
    fps = {c["fingerprint"] for c in _conversion_items(queue)}
    assert f"lead_convert:{fresh.id}" not in fps
    assert f"lead_convert:{done.id}" not in fps


@pytest.mark.asyncio
async def test_self_scoped_never_another_reps_lead(session, seeded_world, actor_for):
    w = seeded_world
    other = await _lead(session, actor_for, w, owner=w.user_rep_a1, status=LeadStatus.QUALIFIED)

    queue = await TodayService(session, actor_for(w.user_rep_a2)).queue()
    fps = {c["fingerprint"] for c in _conversion_items(queue)}
    assert f"lead_convert:{other.id}" not in fps
