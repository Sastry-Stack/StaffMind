
from __future__ import annotations

import pytest

from src.core.exceptions import NotFound, Validation
from src.routers.saved_views import _fresh, _serialize
from src.services.saved_view_service import SavedViewService

pytestmark = pytest.mark.integration


def _payload(**over):
    base = {
        "q": "",
        "sort": "created_at",
        "order": "desc",
        "date_from": None,
        "date_to": None,
        "facets": {},
        "attention_active": False,
        "hidden_columns": [],
        "column_order": [],
    }
    base.update(over)
    return base


@pytest.mark.asyncio
async def test_save_and_list_my_own(session, seeded_world, actor_for):
    w = seeded_world
    svc = SavedViewService(session, actor_for(w.user_rep_a1))

    await svc.save(
        entity="opportunities",
        name="My commit review",
        payload=_payload(facets={"stage": "closing"}, hidden_columns=["heat"]),
    )
    rows = await svc.list_mine(entity="opportunities")
    assert [r.name for r in rows] == ["My commit review"]
    assert rows[0].payload["facets"]["stage"] == "closing"
    assert rows[0].payload["hidden_columns"] == ["heat"]


@pytest.mark.asyncio
async def test_views_are_per_grid(session, seeded_world, actor_for):
    w = seeded_world
    svc = SavedViewService(session, actor_for(w.user_rep_a1))
    await svc.save(entity="leads", name="Hot inbound", payload=_payload())
    await svc.save(entity="opportunities", name="Slipping", payload=_payload())

    assert [r.name for r in await svc.list_mine(entity="leads")] == ["Hot inbound"]
    assert [r.name for r in await svc.list_mine(entity="opportunities")] == ["Slipping"]


@pytest.mark.asyncio
async def test_saving_the_same_name_overwrites_rather_than_duplicating(
    session, seeded_world, actor_for
):
    w = seeded_world
    svc = SavedViewService(session, actor_for(w.user_rep_a1))

    first = await svc.save(entity="leads", name="Mine", payload=_payload(q="a"))
    again = await svc.save(entity="leads", name="Mine", payload=_payload(q="b"))

    assert first.id == again.id
    rows = await svc.list_mine(entity="leads")
    assert len(rows) == 1
    assert rows[0].payload["q"] == "b"


@pytest.mark.asyncio
async def test_another_users_view_is_invisible_and_untouchable(
    session, seeded_world, actor_for
):
    w = seeded_world
    mine = SavedViewService(session, actor_for(w.user_rep_a1))
    theirs = SavedViewService(session, actor_for(w.user_rep_a2))

    row = await mine.save(entity="leads", name="Private", payload=_payload())

    assert await theirs.list_mine(entity="leads") == []
    with pytest.raises(NotFound):
        await theirs.update(row.id, name="Hijacked")
    with pytest.raises(NotFound):
        await theirs.set_default(row.id)
    assert await theirs.delete(row.id) == 0

    assert [r.name for r in await mine.list_mine(entity="leads")] == ["Private"]


@pytest.mark.asyncio
async def test_a_rep_needs_no_elevated_role(session, seeded_world, actor_for):
    w = seeded_world
    svc = SavedViewService(session, actor_for(w.user_rep_a1))
    row = await svc.save(entity="opportunities", name="Rep view", payload=_payload())
    assert row.id is not None


@pytest.mark.asyncio
async def test_only_one_default_per_grid(session, seeded_world, actor_for):
    w = seeded_world
    svc = SavedViewService(session, actor_for(w.user_rep_a1))

    a = await svc.save(entity="opportunities", name="A", payload=_payload())
    b = await svc.save(entity="opportunities", name="B", payload=_payload())

    await svc.set_default(a.id)
    rows = {r.name: r.is_default for r in await svc.list_mine(entity="opportunities")}
    assert rows == {"A": True, "B": False}

    await svc.set_default(b.id)
    rows = {r.name: r.is_default for r in await svc.list_mine(entity="opportunities")}
    assert rows == {"A": False, "B": True}, "the previous default must be cleared"


@pytest.mark.asyncio
async def test_a_default_on_one_grid_does_not_touch_another(
    session, seeded_world, actor_for
):
    w = seeded_world
    svc = SavedViewService(session, actor_for(w.user_rep_a1))
    lead_default = await svc.save(
        entity="leads", name="L", payload=_payload(), is_default=True
    )
    opp_default = await svc.save(
        entity="opportunities", name="O", payload=_payload(), is_default=True
    )
    assert lead_default.is_default and opp_default.is_default


@pytest.mark.asyncio
async def test_default_first_then_alphabetical(session, seeded_world, actor_for):
    w = seeded_world
    svc = SavedViewService(session, actor_for(w.user_rep_a1))
    for name in ["Zebra", "Apple", "Middle"]:
        await svc.save(entity="leads", name=name, payload=_payload())
    rows = await svc.list_mine(entity="leads")
    assert [r.name for r in rows] == ["Apple", "Middle", "Zebra"]

    zebra = next(r for r in rows if r.name == "Zebra")
    await svc.set_default(zebra.id)
    rows = await svc.list_mine(entity="leads")
    assert rows[0].name == "Zebra", "the default is the one the picker highlights"
    assert [r.name for r in rows[1:]] == ["Apple", "Middle"]


@pytest.mark.asyncio
async def test_rename_refuses_a_name_the_user_already_has(
    session, seeded_world, actor_for
):
    w = seeded_world
    svc = SavedViewService(session, actor_for(w.user_rep_a1))
    await svc.save(entity="leads", name="One", payload=_payload())
    two = await svc.save(entity="leads", name="Two", payload=_payload())

    with pytest.raises(Validation, match="One"):
        await svc.update(two.id, name="One")

    same = await svc.update(two.id, name="Two")
    assert same.name == "Two"


@pytest.mark.asyncio
async def test_delete_is_idempotent(session, seeded_world, actor_for):
    w = seeded_world
    svc = SavedViewService(session, actor_for(w.user_rep_a1))
    row = await svc.save(entity="leads", name="Gone", payload=_payload())
    assert await svc.delete(row.id) == 1
    assert await svc.delete(row.id) == 0
    assert await svc.list_mine(entity="leads") == []


@pytest.mark.asyncio
async def test_an_unknown_grid_is_refused(session, seeded_world, actor_for):
    w = seeded_world
    svc = SavedViewService(session, actor_for(w.user_rep_a1))
    with pytest.raises(Validation, match="saved views"):
        await svc.save(entity="spaceships", name="X", payload=_payload())
    with pytest.raises(Validation):
        await svc.list_mine(entity="spaceships")


@pytest.mark.asyncio
async def test_a_blank_name_is_refused(session, seeded_world, actor_for):
    w = seeded_world
    svc = SavedViewService(session, actor_for(w.user_rep_a1))
    with pytest.raises(Validation, match="name"):
        await svc.save(entity="leads", name="   ", payload=_payload())


@pytest.mark.asyncio
async def test_a_freshly_created_view_serialises(session, seeded_world, actor_for):
    w = seeded_world
    svc = SavedViewService(session, actor_for(w.user_rep_a1))
    row = await svc.save(entity="leads", name="Created", payload=_payload())
    await session.commit()
    out = _serialize(await _fresh(session, row))
    assert out["name"] == "Created"
    assert out["created_at"] and out["updated_at"]


@pytest.mark.asyncio
async def test_serialising_after_SET_DEFAULT_does_not_raise(
    session, seeded_world, actor_for
):
    w = seeded_world
    svc = SavedViewService(session, actor_for(w.user_rep_a1))
    row = await svc.save(entity="opportunities", name="Def", payload=_payload())
    await session.commit()

    row = await svc.set_default(row.id)
    await session.commit()
    out = _serialize(await _fresh(session, row))
    assert out["is_default"] is True
    assert out["updated_at"], "updated_at must be readable after an UPDATE"


@pytest.mark.asyncio
async def test_serialising_after_CLEARING_default_does_not_raise(
    session, seeded_world, actor_for
):
    w = seeded_world
    svc = SavedViewService(session, actor_for(w.user_rep_a1))
    row = await svc.save(
        entity="opportunities", name="Def2", payload=_payload(), is_default=True
    )
    await session.commit()

    row = await svc.update(row.id, is_default=False)
    await session.commit()
    out = _serialize(await _fresh(session, row))
    assert out["is_default"] is False


@pytest.mark.asyncio
async def test_serialising_after_OVERWRITING_an_existing_view_does_not_raise(
    session, seeded_world, actor_for
):
    w = seeded_world
    svc = SavedViewService(session, actor_for(w.user_rep_a1))
    await svc.save(entity="leads", name="Same", payload=_payload(q="one"))
    await session.commit()

    row = await svc.save(entity="leads", name="Same", payload=_payload(q="two"))
    await session.commit()
    out = _serialize(await _fresh(session, row))
    assert out["payload"]["q"] == "two"


@pytest.mark.asyncio
async def test_serialising_after_a_RENAME_does_not_raise(
    session, seeded_world, actor_for
):
    w = seeded_world
    svc = SavedViewService(session, actor_for(w.user_rep_a1))
    row = await svc.save(entity="leads", name="Before", payload=_payload())
    await session.commit()

    row = await svc.update(row.id, name="After")
    await session.commit()
    out = _serialize(await _fresh(session, row))
    assert out["name"] == "After"
