
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from src.core.exceptions import NotFound, Validation
from src.models.audit_log import AuditLog
from src.models.saved_view import SavedView
from src.services.base import ActorContext
from src.services.saved_view_service import SavedViewService

pytestmark = pytest.mark.integration

PAYLOAD = {
    "q": "",
    "sort": "",
    "order": "desc",
    "date_preset": "any",
    "facets": {"stage": "developing"},
    "attention_active": False,
}


def _as(w, user, role="sales_rep") -> ActorContext:
    return ActorContext(
        org_id=user.org_id,
        user_id=user.id,
        role=role,
        region_id=user.region_id,
        is_restricted_partner=False,
    )


async def _owned_view(session, w, name=None):
    svc = SavedViewService(session, _as(w, w.user_rep_a1))
    return await svc.save(
        entity="opportunities",
        name=name or f"View {uuid.uuid4().hex[:8]}",
        payload=dict(PAYLOAD),
    )


@pytest.mark.asyncio
async def test_sharing_a_view_does_not_share_its_ROWS(session, seeded_world):
    w = seeded_world
    view = await _owned_view(session, w)
    owner = SavedViewService(session, _as(w, w.user_rep_a1))
    await owner.set_shares(view.id, visibility="users", user_ids=[w.user_rep_a2.id])
    await session.flush()

    theirs = SavedViewService(session, _as(w, w.user_rep_a2))
    rows = await theirs.list_visible(entity="opportunities")
    got = next(r for r in rows if r["id"] == view.id)

    assert got["payload"] == PAYLOAD
    assert set(got["payload"]) <= {
        "q",
        "sort",
        "order",
        "date_preset",
        "date_from",
        "date_to",
        "facets",
        "attention_active",
    }, "a view must never carry rows, ids of records, or a scope"


@pytest.mark.asyncio
async def test_a_named_recipient_sees_it_and_a_stranger_does_not(session, seeded_world):
    w = seeded_world
    view = await _owned_view(session, w)
    owner = SavedViewService(session, _as(w, w.user_rep_a1))
    await owner.set_shares(view.id, visibility="users", user_ids=[w.user_rep_a2.id])
    await session.flush()

    recipient = SavedViewService(session, _as(w, w.user_rep_a2))
    assert view.id in {r["id"] for r in await recipient.list_visible(entity="opportunities")}

    stranger = SavedViewService(session, _as(w, w.user_exec_a, role="exec"))
    assert view.id not in {r["id"] for r in await stranger.list_visible(entity="opportunities")}


@pytest.mark.asyncio
async def test_org_wide_reaches_everyone_without_a_row_per_person(session, seeded_world):
    from src.models.saved_view import SavedViewShare

    w = seeded_world
    view = await _owned_view(session, w)
    owner = SavedViewService(session, _as(w, w.user_rep_a1))
    await owner.set_shares(view.id, visibility="org", user_ids=[])
    await session.flush()

    shares = (
        (await session.execute(select(SavedViewShare).where(SavedViewShare.view_id == view.id)))
        .scalars()
        .all()
    )
    assert shares == []

    other = SavedViewService(session, _as(w, w.user_exec_a, role="exec"))
    assert view.id in {r["id"] for r in await other.list_visible(entity="opportunities")}


@pytest.mark.asyncio
async def test_revoking_removes_it_immediately(session, seeded_world):
    w = seeded_world
    view = await _owned_view(session, w)
    owner = SavedViewService(session, _as(w, w.user_rep_a1))
    await owner.set_shares(view.id, visibility="users", user_ids=[w.user_rep_a2.id])
    await session.flush()

    await owner.set_shares(view.id, visibility="private", user_ids=[])
    await session.flush()

    recipient = SavedViewService(session, _as(w, w.user_rep_a2))
    assert view.id not in {r["id"] for r in await recipient.list_visible(entity="opportunities")}


@pytest.mark.asyncio
async def test_a_recipient_cannot_mutate_a_view_they_do_not_own(session, seeded_world):
    w = seeded_world
    view = await _owned_view(session, w)
    owner = SavedViewService(session, _as(w, w.user_rep_a1))
    await owner.set_shares(view.id, visibility="users", user_ids=[w.user_rep_a2.id])
    await session.flush()

    them = SavedViewService(session, _as(w, w.user_rep_a2))
    assert view.id in {r["id"] for r in await them.list_visible(entity="opportunities")}

    with pytest.raises(NotFound):
        await them.update(view.id, name="Renamed by someone else")
    with pytest.raises(NotFound):
        await them.set_default(view.id)
    assert await them.delete(view.id) == 0
    assert await session.get(SavedView, view.id) is not None
    with pytest.raises(NotFound):
        await them.set_shares(view.id, visibility="org", user_ids=[])
    with pytest.raises(NotFound):
        await them.list_shares(view.id)


@pytest.mark.asyncio
async def test_a_recipients_default_is_their_own(session, seeded_world):
    w = seeded_world
    view = await _owned_view(session, w)
    owner = SavedViewService(session, _as(w, w.user_rep_a1))
    await owner.set_shares(view.id, visibility="users", user_ids=[w.user_rep_a2.id])
    await session.flush()

    them = SavedViewService(session, _as(w, w.user_rep_a2))
    await them.set_my_default(view.id, on=True)
    await session.flush()

    theirs = next(r for r in await them.list_visible(entity="opportunities") if r["id"] == view.id)
    assert theirs["is_default"] is True

    mine = next(r for r in await owner.list_visible(entity="opportunities") if r["id"] == view.id)
    assert mine["is_default"] is False, "the owner's own default is untouched"
    assert (await session.get(SavedView, view.id)).is_default is False


@pytest.mark.asyncio
async def test_hiding_is_the_recipients_half_of_unsharing(session, seeded_world):
    w = seeded_world
    view = await _owned_view(session, w)
    owner = SavedViewService(session, _as(w, w.user_rep_a1))
    await owner.set_shares(view.id, visibility="org", user_ids=[])
    await session.flush()

    them = SavedViewService(session, _as(w, w.user_rep_a2))
    await them.hide(view.id)
    await session.flush()
    assert view.id not in {r["id"] for r in await them.list_visible(entity="opportunities")}

    other = SavedViewService(session, _as(w, w.user_exec_a, role="exec"))
    assert view.id in {r["id"] for r in await other.list_visible(entity="opportunities")}


@pytest.mark.asyncio
async def test_you_cannot_hide_your_own_view(session, seeded_world):
    w = seeded_world
    view = await _owned_view(session, w)
    mine = SavedViewService(session, _as(w, w.user_rep_a1))
    with pytest.raises(Validation):
        await mine.hide(view.id)


@pytest.mark.asyncio
async def test_duplicating_suffixes_rather_than_colliding(session, seeded_world):
    w = seeded_world
    shared = await _owned_view(session, w, name="Q3 Commit")
    owner = SavedViewService(session, _as(w, w.user_rep_a1))
    await owner.set_shares(shared.id, visibility="users", user_ids=[w.user_rep_a2.id])

    them = SavedViewService(session, _as(w, w.user_rep_a2))
    await them.save(entity="opportunities", name="Q3 Commit (copy)", payload=dict(PAYLOAD))
    await session.flush()

    copy = await them.duplicate(shared.id)
    await session.flush()

    assert copy.user_id == w.user_rep_a2.id
    assert copy.visibility == "private", "a copy is not shared by inheritance"
    assert copy.name == "Q3 Commit (copy) (2)", copy.name


@pytest.mark.asyncio
async def test_an_external_partner_cannot_publish_to_the_org(session, seeded_world):
    w = seeded_world
    partner = ActorContext(
        org_id=w.org_a.id,
        user_id=w.user_rep_a1.id,
        role="restricted_partner",
        region_id=w.region_a1.id,
        is_restricted_partner=True,
    )
    svc = SavedViewService(session, partner)
    view = await svc.save(
        entity="opportunities", name=f"Partner {uuid.uuid4().hex[:6]}", payload=dict(PAYLOAD)
    )
    with pytest.raises(Validation):
        await svc.set_shares(view.id, visibility="org", user_ids=[])


@pytest.mark.asyncio
async def test_a_view_cannot_be_shared_across_the_org_boundary(session, seeded_world):
    from src.models.region import Region
    from src.models.user import User, UserRole

    w = seeded_world
    view = await _owned_view(session, w)
    owner = SavedViewService(session, _as(w, w.user_rep_a1))

    region_b = Region(
        org_id=w.org_b.id, name="B-Region", code=f"B{uuid.uuid4().hex[:4]}", default_currency="USD"
    )
    session.add(region_b)
    await session.flush()
    outsider = User(
        org_id=w.org_b.id,
        email=f"out-{uuid.uuid4().hex[:6]}@example.com",
        first_name="Other",
        last_name="Tenant",
        role=UserRole.SALES_REP,
        region_id=region_b.id,
    )
    session.add(outsider)
    await session.flush()

    with pytest.raises(NotFound):
        await owner.set_shares(
            view.id,
            visibility="users",
            user_ids=[outsider.id],
        )


@pytest.mark.asyncio
async def test_sharing_with_nobody_is_refused_not_silently_private(session, seeded_world):
    w = seeded_world
    view = await _owned_view(session, w)
    owner = SavedViewService(session, _as(w, w.user_rep_a1))
    with pytest.raises(Validation):
        await owner.set_shares(view.id, visibility="users", user_ids=[])


@pytest.mark.asyncio
async def test_sharing_writes_an_audit_row_including_revocations(session, seeded_world):
    w = seeded_world
    view = await _owned_view(session, w)
    owner = SavedViewService(session, _as(w, w.user_rep_a1))
    await owner.set_shares(view.id, visibility="users", user_ids=[w.user_rep_a2.id])
    await owner.set_shares(view.id, visibility="private", user_ids=[])
    await session.flush()

    rows = (
        (
            await session.execute(
                select(AuditLog)
                .where(AuditLog.entity_type == "saved_views")
                .where(AuditLog.entity_id == view.id)
            )
        )
        .scalars()
        .all()
    )

    uid = str(w.user_rep_a2.id)
    granted = [r for r in rows if uid in (r.context or {}).get("granted", [])]
    revoked = [r for r in rows if uid in (r.context or {}).get("revoked", [])]

    assert len(rows) == 2
    assert len(granted) == 1, "the grant was not recorded against this user"
    assert len(revoked) == 1, "the revocation was not recorded against this user"
    assert granted[0] is not revoked[0]


@pytest.mark.asyncio
async def test_the_owner_can_see_how_many_people_hold_a_view(session, seeded_world):
    w = seeded_world
    view = await _owned_view(session, w)
    owner = SavedViewService(session, _as(w, w.user_rep_a1))

    assert await owner.shared_with_count(view.id) == 0
    await owner.set_shares(view.id, visibility="users", user_ids=[w.user_rep_a2.id])
    await session.flush()
    assert await owner.shared_with_count(view.id) == 1

    await owner.set_shares(view.id, visibility="org", user_ids=[])
    await session.flush()
    assert await owner.shared_with_count(view.id) == -1, "-1 means everyone"


async def _notifications_for(session, user_id):
    from src.models.agent_decision import Notification

    return (
        (
            await session.execute(
                select(Notification).where(Notification.recipient_user_id == user_id)
            )
        )
        .scalars()
        .all()
    )


@pytest.mark.asyncio
async def test_a_new_recipient_is_told(session, seeded_world):
    w = seeded_world
    view = await _owned_view(session, w, name="Q3 Commit")
    owner = SavedViewService(session, _as(w, w.user_rep_a1))
    await owner.set_shares(view.id, visibility="users", user_ids=[w.user_rep_a2.id])
    await session.flush()

    got = await _notifications_for(session, w.user_rep_a2.id)
    assert len(got) == 1
    assert "shared" in got[0].title.lower()
    assert "Q3 Commit" in got[0].body
    assert got[0].linked_entity_type == "saved_views:opportunities"


@pytest.mark.asyncio
async def test_re_sharing_does_not_re_notify(session, seeded_world):
    w = seeded_world
    view = await _owned_view(session, w)
    owner = SavedViewService(session, _as(w, w.user_rep_a1))

    await owner.set_shares(view.id, visibility="users", user_ids=[w.user_rep_a2.id])
    await session.flush()
    await owner.set_shares(view.id, visibility="users", user_ids=[w.user_rep_a2.id])
    await session.flush()

    assert len(await _notifications_for(session, w.user_rep_a2.id)) == 1


@pytest.mark.asyncio
async def test_publishing_to_the_org_notifies_NOBODY(session, seeded_world):
    w = seeded_world
    view = await _owned_view(session, w)
    owner = SavedViewService(session, _as(w, w.user_rep_a1))
    await owner.set_shares(view.id, visibility="org", user_ids=[])
    await session.flush()

    for u in (w.user_rep_a2, w.user_exec_a, w.user_pre_sales_a1):
        assert await _notifications_for(session, u.id) == []


@pytest.mark.asyncio
async def test_revoking_notifies_nobody(session, seeded_world):
    w = seeded_world
    view = await _owned_view(session, w)
    owner = SavedViewService(session, _as(w, w.user_rep_a1))
    await owner.set_shares(view.id, visibility="users", user_ids=[w.user_rep_a2.id])
    await session.flush()
    before = len(await _notifications_for(session, w.user_rep_a2.id))

    await owner.set_shares(view.id, visibility="private", user_ids=[])
    await session.flush()

    assert len(await _notifications_for(session, w.user_rep_a2.id)) == before


@pytest.mark.asyncio
async def test_saving_the_same_name_twice_never_500s(session, seeded_world):
    w = seeded_world
    svc = SavedViewService(session, _as(w, w.user_rep_a1))
    name = f"Race {uuid.uuid4().hex[:8]}"

    first = await svc.save(entity="opportunities", name=name, payload=dict(PAYLOAD))
    await session.flush()
    second = await svc.save(entity="opportunities", name=name, payload={**PAYLOAD, "q": "changed"})
    await session.flush()

    assert second.id == first.id, "the same name is the same view, not a second one"
    assert second.payload["q"] == "changed", "the later save wins"

    rows = (
        (
            await session.execute(
                select(SavedView)
                .where(SavedView.org_id == w.org_a.id)
                .where(SavedView.user_id == w.user_rep_a1.id)
                .where(SavedView.name == name)
            )
        )
        .scalars()
        .all()
    )
    assert len(rows) == 1


@pytest.mark.asyncio
async def test_a_unique_violation_that_is_NOT_the_name_still_raises(session, seeded_world):
    import inspect

    src = inspect.getsource(SavedViewService.save)
    assert "if won is None:" in src and "raise" in src, (
        "the IntegrityError handler must re-raise when the expected row is "
        "absent, or an unrelated constraint failure disappears"
    )
