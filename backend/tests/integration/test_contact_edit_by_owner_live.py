
from __future__ import annotations

import uuid

import pytest

from src.core.exceptions import PermissionDenied
from src.services.contact_service import ContactService

pytestmark = pytest.mark.integration


async def _owned_contact(session, actor_for, w):
    return await ContactService(session, actor_for(w.user_rep_a1)).create(
        account_id=w.account_a1.id,
        first_name="Edit",
        last_name=f"Me{uuid.uuid4().hex[:6]}",
        email=f"edit.me.{uuid.uuid4().hex[:6]}@example.com",
        phone="+1 555 000 0000",
    )


@pytest.mark.asyncio
async def test_the_owner_can_change_email_and_phone(session, seeded_world, actor_for):
    w = seeded_world
    svc = ContactService(session, actor_for(w.user_rep_a1))
    c = await _owned_contact(session, actor_for, w)

    updated = await svc.update(
        c.id,
        email="corrected@example.com",
        phone="+1 555 111 2222",
        account_id=c.account_id,
        owner_user_id=c.owner_user_id,
    )

    assert updated.email == "corrected@example.com"
    assert updated.phone == "+1 555 111 2222"


@pytest.mark.asyncio
async def test_the_single_field_path_still_works(session, seeded_world, actor_for):
    w = seeded_world
    svc = ContactService(session, actor_for(w.user_rep_a1))
    c = await _owned_contact(session, actor_for, w)

    updated = await svc.update(c.id, email="inline@example.com")
    assert updated.email == "inline@example.com"


@pytest.mark.asyncio
async def test_a_rep_still_cannot_reassign_the_owner(session, seeded_world, actor_for):
    w = seeded_world
    svc = ContactService(session, actor_for(w.user_rep_a1))
    c = await _owned_contact(session, actor_for, w)

    with pytest.raises(PermissionDenied):
        await svc.update(c.id, owner_user_id=w.user_rep_a2.id)


@pytest.mark.asyncio
async def test_a_rep_still_cannot_reparent_to_another_account(session, seeded_world, actor_for):
    w = seeded_world
    svc = ContactService(session, actor_for(w.user_rep_a1))
    c = await _owned_contact(session, actor_for, w)

    with pytest.raises(PermissionDenied):
        await svc.update(c.id, account_id=w.account_a2.id)


@pytest.mark.asyncio
async def test_a_rep_cannot_edit_a_contact_somebody_else_owns(session, seeded_world, actor_for):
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
