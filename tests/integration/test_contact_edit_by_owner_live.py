"""A rep editing their OWN contact must not be refused.

REPORTED FROM PRODUCTION, 2026-10-28: "StaffMind won't let me edit contact details
like email or phone number after I have created them."

The cause was not scoping — not region, not own-records-only, not ownership.
It was two role gates in `ContactService.update` that fired on a field being
PRESENT rather than on its value CHANGING:

    if owner_user_id is not _NOT_SET:   require_role(manager+)
    if account_id   is not _NOT_SET:    require_role(manager+)

`ContactEditDrawer` posts the whole record back — including the account and
owner it had just displayed — and the router uses `exclude_unset=True`, so
both keys arrive as real values on every save. A rep correcting a phone number
was therefore refused for a reassignment they had not made.

It stayed hidden because the product has TWO save paths and only one of them
trips it: the grid's inline cell edit sends a single key (`{email: ...}`) and
has always worked, which is exactly why a local re-test with the same role and
the same restrictions appeared to pass.

So these tests pin the DISTINCTION, not just the happy path: unchanged values
are not a reassignment, changed ones still are.
"""

from __future__ import annotations

import uuid

import pytest

from src.core.exceptions import PermissionDenied
from src.services.contact_service import ContactService

pytestmark = pytest.mark.integration


async def _owned_contact(session, actor_for, w):
    """A contact the rep owns, created the way the UI creates one."""
    return await ContactService(session, actor_for(w.user_rep_a1)).create(
        account_id=w.account_a1.id,
        first_name="Edit",
        last_name=f"Me{uuid.uuid4().hex[:6]}",
        email=f"edit.me.{uuid.uuid4().hex[:6]}@example.com",
        phone="+1 555 000 0000",
    )


@pytest.mark.asyncio
async def test_the_owner_can_change_email_and_phone(session, seeded_world, actor_for):
    """THE reported case, through the path the drawer actually uses.

    The drawer posts account_id and owner_user_id back UNCHANGED alongside the
    edited fields. That must not read as a re-parent or a reassignment.
    """
    w = seeded_world
    svc = ContactService(session, actor_for(w.user_rep_a1))
    c = await _owned_contact(session, actor_for, w)

    updated = await svc.update(
        c.id,
        email="corrected@example.com",
        phone="+1 555 111 2222",
        # Exactly what ContactEditDrawer sends back, unchanged.
        account_id=c.account_id,
        owner_user_id=c.owner_user_id,
    )

    assert updated.email == "corrected@example.com"
    assert updated.phone == "+1 555 111 2222"


@pytest.mark.asyncio
async def test_the_single_field_path_still_works(session, seeded_world, actor_for):
    """The grid's inline cell edit — one key, no account, no owner.

    This ALWAYS worked, which is why the bug survived a re-test. Pinned so a
    future fix cannot quietly trade one path for the other.
    """
    w = seeded_world
    svc = ContactService(session, actor_for(w.user_rep_a1))
    c = await _owned_contact(session, actor_for, w)

    updated = await svc.update(c.id, email="inline@example.com")
    assert updated.email == "inline@example.com"


@pytest.mark.asyncio
async def test_a_rep_still_cannot_reassign_the_owner(session, seeded_world, actor_for):
    """The governance the presence-gate was there to protect, intact.

    Loosening "present" to "changed" must not loosen "changed" to "allowed".
    """
    w = seeded_world
    svc = ContactService(session, actor_for(w.user_rep_a1))
    c = await _owned_contact(session, actor_for, w)

    with pytest.raises(PermissionDenied):
        await svc.update(c.id, owner_user_id=w.user_rep_a2.id)


@pytest.mark.asyncio
async def test_a_rep_still_cannot_reparent_to_another_account(session, seeded_world, actor_for):
    """The other half of the same promise — re-parenting moves a person
    between books of business, so it stays manager+."""
    w = seeded_world
    svc = ContactService(session, actor_for(w.user_rep_a1))
    c = await _owned_contact(session, actor_for, w)

    with pytest.raises(PermissionDenied):
        await svc.update(c.id, account_id=w.account_a2.id)


@pytest.mark.asyncio
async def test_a_rep_cannot_edit_a_contact_somebody_else_owns(session, seeded_world, actor_for):
    """Unchanged by this fix, and worth stating: the owner-lock is a separate
    gate further down, and it still refuses."""
    w = seeded_world
    exec_svc = ContactService(session, actor_for(w.user_exec_a))
    theirs = await exec_svc.create(
        account_id=w.account_a1.id,
        first_name="Not",
        last_name=f"Mine{uuid.uuid4().hex[:6]}",
        email=f"not.mine.{uuid.uuid4().hex[:6]}@example.com",
        owner_user_id=w.user_exec_a.id,
    )

    rep_svc = ContactService(session, actor_for(w.user_rep_a1))
    with pytest.raises(PermissionDenied):
        await rep_svc.update(theirs.id, email="hijacked@example.com")
