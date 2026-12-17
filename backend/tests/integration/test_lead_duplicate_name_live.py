
from __future__ import annotations

import uuid

import pytest

from src.core.exceptions import Conflict
from src.models.lead_source import LeadSource
from src.services.lead_service import LeadService

pytestmark = pytest.mark.integration


async def _source(session, w) -> str:
    code = f"src{uuid.uuid4().hex[:6]}"
    session.add(LeadSource(org_id=w.org_a.id, code=code, label="T"))
    await session.flush()
    return code


async def _lead(session, svc, w, subject: str):
    return await svc.create(
        subject=subject,
        source_channel=await _source(session, w),
        region_id=w.region_a1.id,
        account_id=w.account_a1.id,
    )


@pytest.mark.asyncio
async def test_create_refuses_a_name_another_lead_already_has(
    session, seeded_world, actor_for
):
    w = seeded_world
    svc = LeadService(session, actor_for(w.user_rep_a1))
    name = f"Duplicate probe {uuid.uuid4().hex[:6]}"
    await _lead(session, svc, w, name)

    with pytest.raises(Conflict) as err:
        await _lead(session, svc, w, name)
    assert err.value.details.get("field") == "subject"


@pytest.mark.asyncio
async def test_rename_onto_an_existing_name_is_refused(
    session, seeded_world, actor_for
):
    w = seeded_world
    svc = LeadService(session, actor_for(w.user_rep_a1))
    taken = f"Taken {uuid.uuid4().hex[:6]}"
    await _lead(session, svc, w, taken)
    other = await _lead(session, svc, w, f"Other {uuid.uuid4().hex[:6]}")

    with pytest.raises(Conflict):
        await svc.update(other.id, subject=taken)


@pytest.mark.asyncio
async def test_case_and_whitespace_do_not_make_a_name_unique(
    session, seeded_world, actor_for
):
    w = seeded_world
    svc = LeadService(session, actor_for(w.user_rep_a1))
    base = f"Casing probe {uuid.uuid4().hex[:6]}"
    await _lead(session, svc, w, base)
    other = await _lead(session, svc, w, f"Other {uuid.uuid4().hex[:6]}")

    with pytest.raises(Conflict):
        await svc.update(other.id, subject=f"   {base.upper()}   ")


@pytest.mark.asyncio
async def test_a_lead_may_be_saved_under_its_own_name(
    session, seeded_world, actor_for
):
    w = seeded_world
    svc = LeadService(session, actor_for(w.user_rep_a1))
    name = f"Self probe {uuid.uuid4().hex[:6]}"
    lead = await _lead(session, svc, w, name)

    same = await svc.update(lead.id, subject=name)
    assert same.subject == name
    moved = await svc.update(lead.id, source_channel=await _source(session, w))
    assert moved.subject == name


@pytest.mark.asyncio
async def test_a_soft_deleted_lead_still_reserves_its_name(
    session, seeded_world, actor_for
):
    w = seeded_world
    svc = LeadService(session, actor_for(w.user_exec_a))
    name = f"Recycled {uuid.uuid4().hex[:6]}"
    lead = await _lead(session, svc, w, name)
    await svc.delete(lead.id)

    with pytest.raises(Conflict):
        await _lead(session, svc, w, name)


@pytest.mark.asyncio
async def test_renaming_onto_a_converted_lead_is_refused(
    session, seeded_world, actor_for
):
    w = seeded_world
    svc = LeadService(session, actor_for(w.user_exec_a))
    taken = f"Converted probe {uuid.uuid4().hex[:6]}"
    gone = await _lead(session, svc, w, taken)
    await svc.delete(gone.id)
    live = await _lead(session, svc, w, f"Live {uuid.uuid4().hex[:6]}")

    with pytest.raises(Conflict) as err:
        await svc.update(live.id, subject=taken)
    assert err.value.details.get("conflicting_is_deleted") is True


@pytest.mark.asyncio
async def test_primary_contact_can_be_cleared_but_omitting_it_changes_nothing(
    session, seeded_world, actor_for
):
    from src.models.contact import Contact

    w = seeded_world
    svc = LeadService(session, actor_for(w.user_rep_a1))
    contact = Contact(
        org_id=w.org_a.id, account_id=w.account_a1.id,
        first_name="Clear", last_name="Probe",
        email=f"clear-{uuid.uuid4().hex[:6]}@example.com",
    )
    session.add(contact)
    await session.flush()

    lead = await svc.create(
        subject=f"Contact clear {uuid.uuid4().hex[:6]}",
        source_channel=await _source(session, w),
        region_id=w.region_a1.id,
        account_id=w.account_a1.id,
        primary_contact_id=contact.id,
    )
    assert lead.primary_contact_id == contact.id

    untouched = await svc.update(lead.id, subject=f"Renamed {uuid.uuid4().hex[:6]}")
    assert untouched.primary_contact_id == contact.id

    cleared = await svc.update(lead.id, primary_contact_id=None)
    assert cleared.primary_contact_id is None

    reset = await svc.update(lead.id, primary_contact_id=contact.id)
    assert reset.primary_contact_id == contact.id
