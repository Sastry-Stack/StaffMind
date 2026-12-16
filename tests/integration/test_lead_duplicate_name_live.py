"""No two live leads in an org may carry the same name.

The org reported a Leads list with two rows both called "TEst 1" — created
independently, then made worse by the new inline row editor, which let a lead be
RENAMED onto a name another lead already had. Nothing on either path said a
word.

What these pin, and why each one is here rather than assumed:

  * CREATE and UPDATE are both guarded. The reported case was a rename, and the
    grid's inline editor + the edit drawer only ever PATCH — so a guard on
    create alone would have left the actual complaint unfixed.
  * The comparison is case- and whitespace-insensitive. Two rows reading
    "TEst 1" and "test 1" are the same name to whoever is scanning the list; a
    raw string compare would let one through on a single capital and make the
    rule look broken.
  * A lead may be saved under its OWN name. Self-exclusion is the difference
    between "unique" and "no lead can ever be edited again".
  * Soft-deleted leads DO reserve their name. A converted lead is soft-deleted
    by design yet still shown in the list, and soft-delete is recoverable — so
    freeing the name would either show two identical rows or resurrect a
    duplicate on restore. Only a purge frees it.

This file also carries the PATCH null-vs-omitted contract for
`primary_contact_id`. It sits here rather than in its own file because both
defects have the same shape: a write path that could not express what the user
was asking for, and said nothing about it.
"""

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
    # The refusal names the field so a form can point at it.
    assert err.value.details.get("field") == "subject"


@pytest.mark.asyncio
async def test_rename_onto_an_existing_name_is_refused(
    session, seeded_world, actor_for
):
    """The reported defect: the inline editor renamed one lead onto another."""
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
    """Self-exclusion. Without it the guard would block every subsequent edit
    of a lead — including edits that never touch the subject."""
    w = seeded_world
    svc = LeadService(session, actor_for(w.user_rep_a1))
    name = f"Self probe {uuid.uuid4().hex[:6]}"
    lead = await _lead(session, svc, w, name)

    same = await svc.update(lead.id, subject=name)
    assert same.subject == name
    # And an unrelated field still saves while the subject stays put.
    moved = await svc.update(lead.id, source_channel=await _source(session, w))
    assert moved.subject == name


@pytest.mark.asyncio
async def test_a_soft_deleted_lead_still_reserves_its_name(
    session, seeded_world, actor_for
):
    """The bug the first cut of this guard shipped with.

    Soft-deleted leads were excluded, so a CONVERTED lead — which is
    soft-deleted by design and still SHOWN in the Leads list — did not reserve
    its name. A user renamed a live lead onto a converted one and got exactly
    the two identical rows this guard exists to prevent.

    Soft-delete is also recoverable, so a name freed here would resurrect a
    duplicate the moment the lead came back out of the recycle bin. Only a
    purge removes the row, and only a purge frees the name.
    """
    w = seeded_world
    # Soft-delete is manager+; exec is the leadership actor in this world.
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
    """The reported case, end to end: a converted lead is soft-deleted AND
    visible in the list, so its name is taken as far as anyone reading the
    screen is concerned."""
    w = seeded_world
    svc = LeadService(session, actor_for(w.user_exec_a))
    taken = f"Converted probe {uuid.uuid4().hex[:6]}"
    gone = await _lead(session, svc, w, taken)
    await svc.delete(gone.id)  # stands in for convert's soft-delete
    live = await _lead(session, svc, w, f"Live {uuid.uuid4().hex[:6]}")

    with pytest.raises(Conflict) as err:
        await svc.update(live.id, subject=taken)
    # The refusal says WHERE the name went, so nobody hunts for a row they
    # can't find in the default view.
    assert err.value.details.get("conflicting_is_deleted") is True


@pytest.mark.asyncio
async def test_primary_contact_can_be_cleared_but_omitting_it_changes_nothing(
    session, seeded_world, actor_for
):
    """PATCH must tell an OMITTED field from an explicit null.

    Every optional argument on `update` defaulted to None, which collapsed
    "leave it alone" and "clear it" into the same value — so detaching a
    contact from a lead was impossible: the picker sent null, the service read
    it as unchanged, and the field silently stayed put. The fix is a `_UNSET`
    sentinel, and these two halves are the contract it buys:

      omit the key   → the contact survives
      send null      → the contact is cleared

    Both are asserted together on purpose. Making null clear the field is easy;
    doing it without turning every unrelated PATCH into an accidental wipe is
    the part worth pinning.
    """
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

    # Omitting the field must not disturb it — the regression this could cause.
    untouched = await svc.update(lead.id, subject=f"Renamed {uuid.uuid4().hex[:6]}")
    assert untouched.primary_contact_id == contact.id

    # An explicit null detaches it. This is what the picker sends.
    cleared = await svc.update(lead.id, primary_contact_id=None)
    assert cleared.primary_contact_id is None

    # And it can be set again afterwards.
    reset = await svc.update(lead.id, primary_contact_id=contact.id)
    assert reset.primary_contact_id == contact.id
