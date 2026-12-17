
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

    assert detail["account_id"] == w.account_a1.id
    assert detail["account_name"] == w.account_a1.name
    assert detail["owner_name"]
    assert detail["opportunities_count"] == 1


@pytest.mark.asyncio
async def test_get_detail_opp_count_is_zero_when_none(session, seeded_world, actor_for):
    w = seeded_world
    c = await _contact(session, w.org_a.id, w.account_a1.id, w.user_exec_a.id)

    detail = await ContactService(session, actor_for(w.user_exec_a)).get_detail(c.id)

    assert detail["opportunities_count"] == 0
    assert detail["account_name"] == w.account_a1.name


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
    w = seeded_world
    c = await _contact(session, w.org_a.id, None, w.user_exec_a.id)

    svc = ContactService(session, actor_for(w.user_exec_a))
    detail = await svc.get_detail(c.id)
    rows, _ = await svc.list(limit=200, offset=0)
    listed = next(r for r in rows if r["id"] == c.id)

    assert detail["region_name"] is None
    assert listed["region_name"] is None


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
