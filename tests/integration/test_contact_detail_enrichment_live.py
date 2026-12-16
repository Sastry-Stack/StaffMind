"""Contact detail read must be ENRICHED (QA #4 + #7).

`GET /contacts/{id}` returned a bare Contact, so the detail page showed a blank
Account section, no last-interaction, and Opportunities stuck at 0. `get_detail`
now returns the denormalized shape (account name, owner, last activity, latest
lead status) PLUS a real open-opportunities count.
"""

from __future__ import annotations

import uuid

import pytest

from src.models.contact import Contact
from src.models.service_offering import ServiceOffering
from src.services.contact_service import ContactService
from src.services.opportunity_service import OpportunityService

pytestmark = pytest.mark.integration


async def _offering(session, org_id):
    off = ServiceOffering(org_id=org_id, name="Det", code=f"DET-{uuid.uuid4().hex[:6]}")
    session.add(off)
    await session.flush()
    return off


async def _contact(session, org_id, account_id, owner_id):
    c = Contact(
        org_id=org_id, account_id=account_id, first_name="Dana", last_name="Detail",
        email=f"dd-{uuid.uuid4().hex[:6]}@x.test", owner_user_id=owner_id,
    )
    session.add(c)
    await session.flush()
    return c


@pytest.mark.asyncio
async def test_get_detail_enriches_account_owner_and_counts_open_opps(
    session, seeded_world, actor_for
):
    w = seeded_world
    offering = await _offering(session, w.org_a.id)
    c = await _contact(session, w.org_a.id, w.account_a1.id, w.user_exec_a.id)

    opp_svc = OpportunityService(session, actor_for(w.user_exec_a))
    await opp_svc.create(
        name="Open deal on Dana",
        account_id=w.account_a1.id,
        primary_contact_id=c.id,
        service_offering_id=offering.id,
        region_id=w.region_a1.id,
        tcv_currency="USD",
    )
    await session.flush()

    detail = await ContactService(session, actor_for(w.user_exec_a)).get_detail(c.id)

    # #4 — Account + owner now reflect (were blank).
    assert detail["account_id"] == w.account_a1.id
    assert detail["account_name"] == w.account_a1.name
    assert detail["owner_name"]  # resolved to a non-empty name
    # #7 — Opportunities is real, not hardcoded 0.
    assert detail["opportunities_count"] == 1


@pytest.mark.asyncio
async def test_get_detail_opp_count_is_zero_when_none(session, seeded_world, actor_for):
    w = seeded_world
    c = await _contact(session, w.org_a.id, w.account_a1.id, w.user_exec_a.id)

    detail = await ContactService(session, actor_for(w.user_exec_a)).get_detail(c.id)

    assert detail["opportunities_count"] == 0
    assert detail["account_name"] == w.account_a1.name  # still enriched with zero opps


# ─── Region (2026-11-23) ─────────────────────────────────────────────────────
#
# Reported from use: every contact in the product displayed its region as
# "Global". Nothing was mis-resolving it — the API returned NO region field at
# all, and the frontend adapter's `str(r.region, 'Global')` fallback supplied
# the word. A hardcoded default stood in for data that was never sent, which is
# worse than a blank: it reads as an answer.
#
# A contact has no region column; the region belongs to its ACCOUNT. So this
# pins that both reads resolve it through the account, and that an account-less
# contact reports NOTHING rather than a substitute.


@pytest.mark.asyncio
async def test_detail_carries_the_region_resolved_through_the_account(
    session, seeded_world, actor_for
):
    w = seeded_world
    c = await _contact(session, w.org_a.id, w.account_a1.id, w.user_exec_a.id)

    detail = await ContactService(session, actor_for(w.user_exec_a)).get_detail(c.id)

    assert detail["region_name"] == "A-Region-1"


@pytest.mark.asyncio
async def test_the_list_agrees_with_the_detail_about_the_region(
    session, seeded_world, actor_for
):
    """Two different statements build these. The grid and the record page
    disagreeing about where a company sits is the same shape of bug as a KPI
    deck disagreeing with the grid beneath it."""
    w = seeded_world
    c = await _contact(session, w.org_a.id, w.account_a2.id, w.user_exec_a.id)

    svc = ContactService(session, actor_for(w.user_exec_a))
    rows, _ = await svc.list(limit=200, offset=0)
    listed = next(r for r in rows if r["id"] == c.id)
    detail = await svc.get_detail(c.id)

    assert listed["region_name"] == "A-Region-2"
    assert listed["region_name"] == detail["region_name"]


@pytest.mark.asyncio
async def test_a_contact_with_no_account_reports_no_region_at_all(
    session, seeded_world, actor_for
):
    """`None`, not a word. An unparented contact (the D365 import produced
    1,771 of them) genuinely has no region, and the UI omits the row rather
    than asserting one nobody chose."""
    w = seeded_world
    c = await _contact(session, w.org_a.id, None, w.user_exec_a.id)

    svc = ContactService(session, actor_for(w.user_exec_a))
    detail = await svc.get_detail(c.id)
    rows, _ = await svc.list(limit=200, offset=0)
    listed = next(r for r in rows if r["id"] == c.id)

    assert detail["region_name"] is None
    assert listed["region_name"] is None


# ─── Notes (2026-11-23, migration 0096) ──────────────────────────────────────
#
# A contact had nowhere to record what you know about the person — the sentence
# a seller needs on the next call. It is STANDING CONTEXT, not an event, which
# is why it is a column and not a synthesised Activity: a NOTE activity is
# dated evidence that contact happened, and writing a note to yourself is not
# contact. The last test pins that distinction, because collapsing the two is
# the obvious "improvement" somebody will make later.


@pytest.mark.asyncio
async def test_notes_are_written_read_back_and_editable(
    session, seeded_world, actor_for
):
    w = seeded_world
    svc = ContactService(session, actor_for(w.user_exec_a))

    c = await svc.create(
        account_id=w.account_a1.id,
        first_name="Noted",
        last_name="Person",
        email=f"noted-{uuid.uuid4().hex[:6]}@example.com",
        notes="Reports to the CFO. Hates morning slots.",
    )
    await session.flush()

    detail = await svc.get_detail(c.id)
    assert detail["notes"] == "Reports to the CFO. Hates morning slots."

    rows, _ = await svc.list(limit=200, offset=0)
    assert next(r for r in rows if r["id"] == c.id)["notes"] == detail["notes"]

    await svc.update(c.id, notes="Moved to the Singapore office.")
    await session.flush()
    assert (await svc.get_detail(c.id))["notes"] == "Moved to the Singapore office."


@pytest.mark.asyncio
async def test_a_note_can_be_cleared_not_only_replaced(
    session, seeded_world, actor_for
):
    """`None` clears. A field you can fill and never empty is a trap — the
    wrong note stays on the record forever."""
    w = seeded_world
    svc = ContactService(session, actor_for(w.user_exec_a))
    c = await svc.create(
        account_id=w.account_a1.id,
        first_name="Clear",
        last_name="Me",
        email=f"clear-{uuid.uuid4().hex[:6]}@example.com",
        notes="Written in error.",
    )
    await session.flush()

    await svc.update(c.id, notes=None)
    await session.flush()

    assert (await svc.get_detail(c.id))["notes"] is None


@pytest.mark.asyncio
async def test_a_note_is_not_evidence_that_anybody_was_contacted(
    session, seeded_world, actor_for
):
    """Relationship health scores LOGGED ACTIVITY. A note is something you
    wrote to yourself, so a thoroughly documented contact must not read as a
    thoroughly worked one — it stays `unestablished` until a real interaction
    is logged."""
    w = seeded_world
    svc = ContactService(session, actor_for(w.user_exec_a))
    c = await svc.create(
        account_id=w.account_a1.id,
        first_name="Only",
        last_name="Notes",
        email=f"onlynotes-{uuid.uuid4().hex[:6]}@example.com",
        notes="Lots of detail here, none of it an interaction.",
    )
    await session.flush()

    health = await svc.relationship_health(c.id)
    assert health["score"] is None
    assert health["band"] == "unestablished"
