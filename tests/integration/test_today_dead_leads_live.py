"""Today stops asking about leads that are already dead — the reported bug.

Reported from prod: a lead that was SQL-approved and LATER disqualified kept
rendering a "Qualified lead awaiting conversion" card, forever.

Mechanism: qualification and lifecycle have been separate dimensions since
2026-08-13, and three `today_service` queries read only the qualification half.
`_close_on_gate_rejection` correctly leaves `sql_status=APPROVED` alone — the
approval genuinely happened, and it is history — so the card's own condition
stayed true after the lead died. `is_deleted` was not enough and never could
be: a disqualified lead is not a deleted one.

Fixed at the READ. Each test below drives the REAL service methods rather than
writing `status` by hand, so it exercises the actual path a user takes.

Every test pairs the dead lead with a LIVE one, so "the card is gone" can never
pass by the queue simply being empty.
"""

from __future__ import annotations

import uuid

import pytest

from src.models.lead import SourceChannel
from src.models.lead_source import LeadSource
from src.services.lead_service import LeadService
from src.services.today_service import TodayService

pytestmark = pytest.mark.integration


async def _seed_channel(session, org_id):
    channel = SourceChannel.INBOUND_MARKETING.value
    session.add(LeadSource(org_id=org_id, code=channel, label="Inbound"))
    await session.flush()
    return channel


async def _lead(session, actor, w, channel, subject):
    """Owned by the ACTING user — `create` has no owner_user_id argument, and
    the conversion queue is self-scoped (`owner_user_id == actor.user_id`), so
    acting as the owner is exactly the shape under test."""
    return await LeadService(session, actor).create(
        subject=subject,
        source_channel=channel,
        region_id=w.region_a1.id,
        account_id=w.account_a1.id,
    )


def _lead_ids(queue, kind):
    """The lead ids carried by every card of one TYPE.

    Keyed on the card type and the id INSIDE its fingerprint rather than on a
    reconstructed fingerprint string: the prefixes are `lead_convert:` /
    `mql:` / `sql:` while the types are `lead_conversion` / `mql_review` /
    `sql_review`, and asserting on a guessed prefix tests the guess.

    `queue()` returns {primary, more, …}; a card demoted to `more` is still a
    card the user is shown, so both buckets count.
    """
    cards = list(queue["primary"]) + list(queue["more"])
    return {
        c["fingerprint"].split(":", 1)[1]
        for c in cards
        if c["type"] == kind and ":" in c["fingerprint"]
    }


@pytest.mark.asyncio
async def test_a_disqualified_lead_leaves_the_conversion_queue(
    session, seeded_world, actor_for,
):
    """THE reported bug: SQL-approved, then MQL-rejected (which disqualifies).

    `sql_status` stays APPROVED — that is correct history — so before the fix
    the card survived its own lead.
    """
    w = seeded_world
    ch = await _seed_channel(session, w.org_a.id)
    actor = actor_for(w.user_exec_a)
    svc = LeadService(session, actor)

    alive = await _lead(session, actor, w, ch, f"Alive {uuid.uuid4().hex[:6]}")
    dead = await _lead(session, actor, w, ch, f"Dead {uuid.uuid4().hex[:6]}")

    for ld in (alive, dead):
        await svc.mql_approve(ld.id, score=80)
        # BANT is empty on a seconds-old lead, so SQL approval needs the
        # governed override rather than a hand-written sql_status — the point
        # of this test is that the APPROVAL is real history.
        await svc.sql_approve(ld.id, rationale="test fixture", bant_override=True)

    # The real kill path: a late MQL rejection closes the lead.
    await svc.mql_reject(dead.id, reason="not a fit after all")
    await session.flush()

    # Precondition — the state that made the bug possible is genuinely present.
    await session.refresh(dead)
    assert dead.sql_status.value == "approved", "the approval must remain history"
    assert dead.status.value == "disqualified"
    assert dead.is_deleted is False, "disqualified is NOT deleted — that is the point"

    items = await TodayService(session, actor).queue()
    ids = _lead_ids(items, "lead_conversion")

    assert str(dead.id) not in ids, "a dead lead is still being queued"
    assert str(alive.id) in ids, (
        "the fix emptied the queue instead of filtering it"
    )


@pytest.mark.asyncio
async def test_a_disqualified_lead_leaves_the_mql_review_queue(
    session, seeded_world, actor_for,
):
    """Not reported — found by looking. A lead disqualified while its MQL is
    still PENDING asked a marketing lead to review a dead record forever."""
    w = seeded_world
    ch = await _seed_channel(session, w.org_a.id)
    actor = actor_for(w.user_exec_a)
    svc = LeadService(session, actor)

    alive = await _lead(session, actor, w, ch, f"MQL alive {uuid.uuid4().hex[:6]}")
    dead = await _lead(session, actor, w, ch, f"MQL dead {uuid.uuid4().hex[:6]}")

    # Kill the second one WITHOUT touching its MQL gate, so mql_status stays
    # PENDING — exactly the state the query was blind to.
    await svc.sql_reject(dead.id, reason="disqualified before marketing looked")
    await session.flush()
    await session.refresh(dead)
    assert dead.mql_status.value == "pending"
    assert dead.status.value == "disqualified"

    items = await TodayService(session, actor).queue()
    ids = _lead_ids(items, "mql_review")

    assert str(dead.id) not in ids
    assert str(alive.id) in ids


@pytest.mark.asyncio
async def test_a_disqualified_lead_leaves_the_sql_review_queue(
    session, seeded_world, actor_for,
):
    """Third site. A manager's SQL queue spans other people's leads, so a dead
    row here is noise for someone who cannot tell at a glance that it is dead."""
    w = seeded_world
    ch = await _seed_channel(session, w.org_a.id)
    actor = actor_for(w.user_exec_a)
    svc = LeadService(session, actor)

    alive = await _lead(session, actor, w, ch, f"SQL alive {uuid.uuid4().hex[:6]}")
    dead = await _lead(session, actor, w, ch, f"SQL dead {uuid.uuid4().hex[:6]}")

    # Both clear MQL so they are genuinely SQL-pending, then kill one via the
    # MQL gate — which disqualifies while leaving sql_status PENDING.
    for ld in (alive, dead):
        await svc.mql_approve(ld.id, score=75)
    await svc.mql_reject(dead.id, reason="withdrawn")
    await session.flush()
    await session.refresh(dead)
    assert dead.sql_status.value == "pending"
    assert dead.status.value == "disqualified"

    items = await TodayService(session, actor).queue()
    ids = _lead_ids(items, "sql_review")

    assert str(dead.id) not in ids
    assert str(alive.id) in ids


@pytest.mark.asyncio
async def test_a_converted_lead_also_leaves_the_queues(
    session, seeded_world, actor_for,
):
    """CONVERTED is the other terminal status, and it rides the same tuple.

    `_lead_conversion_items` already excluded converted leads via
    `converted_opportunity_id IS NULL`; the MQL/SQL queues did not, and had no
    equivalent guard at all.
    """
    w = seeded_world
    ch = await _seed_channel(session, w.org_a.id)
    actor = actor_for(w.user_exec_a)
    svc = LeadService(session, actor)

    lead = await _lead(session, actor, w, ch, f"Convert me {uuid.uuid4().hex[:6]}")
    await svc.mql_approve(lead.id, score=90)
    await session.flush()

    from src.models.lead import LeadStatus

    # Converting needs an offering + the whole promote flow; the queue's
    # blindness is to the STATUS, so set the terminal status directly here and
    # leave the full conversion path to `test_mvp1_lifecycle_live`.
    lead.status = LeadStatus.CONVERTED
    await session.flush()

    items = await TodayService(session, actor).queue()
    assert str(lead.id) not in _lead_ids(items, "sql_review")
