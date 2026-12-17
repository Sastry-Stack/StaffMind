
from __future__ import annotations

import uuid

import pytest

from src.core.exceptions import Validation
from src.services.bookmark_service import BookmarkService

pytestmark = pytest.mark.integration


@pytest.mark.asyncio
async def test_add_list_remove_roundtrip(session, seeded_world, actor_for):
    w = seeded_world
    svc = BookmarkService(session, actor_for(w.user_rep_a1))
    acc_id = w.account_a1.id

    await svc.add(entity_type="account", entity_id=acc_id, label="A1 Inc")
    mine = await svc.list_mine()
    assert [(b.entity_type, b.entity_id) for b in mine] == [("account", acc_id)]
    assert mine[0].label == "A1 Inc"

    removed = await svc.remove(entity_type="account", entity_id=acc_id)
    assert removed == 1
    assert await svc.list_mine() == []
    assert await svc.remove(entity_type="account", entity_id=acc_id) == 0


@pytest.mark.asyncio
async def test_add_is_idempotent_and_refreshes_label(session, seeded_world, actor_for):
    w = seeded_world
    svc = BookmarkService(session, actor_for(w.user_rep_a1))
    acc_id = w.account_a1.id
    await svc.add(entity_type="account", entity_id=acc_id, label="Old Name")
    await svc.add(entity_type="account", entity_id=acc_id, label="New Name")
    mine = await svc.list_mine()
    assert len(mine) == 1
    assert mine[0].label == "New Name"


@pytest.mark.asyncio
async def test_unknown_type_refused(session, seeded_world, actor_for):
    w = seeded_world
    svc = BookmarkService(session, actor_for(w.user_rep_a1))
    with pytest.raises(Validation):
        await svc.add(entity_type="invoice", entity_id=uuid.uuid4(), label="x")


@pytest.mark.asyncio
async def test_bookmarks_are_self_scoped(session, seeded_world, actor_for):
    w = seeded_world
    await BookmarkService(session, actor_for(w.user_rep_a1)).add(
        entity_type="account", entity_id=w.account_a1.id, label="A1 Inc",
    )
    other = await BookmarkService(session, actor_for(w.user_rep_a2)).list_mine()
    assert other == []
