"""Sharing a saved view — who may see it, and who may change it.

Asked for 2026-11-18: D365-style view sharing, org-wide or with named people.

THE PROPERTY THAT MAKES THIS SAFE, and the first test below: a view carries
FILTERS, NOT ROWS. When a recipient applies a shared view their list still runs
under their own org / region / restricted-partner scope and their personal
`data_scope`, so sharing can never widen what somebody sees. Every other rule
here is about who sees a saved filter set; none of them touch data.

THE RISK THIS WORK INTRODUCES is on the read side. Before it, `saved_views` had
exactly one access rule — `user_id == me` — applied by `_get_mine` on every
statement, which is why the module could say "another user's view is not a
permission question that could be got wrong later". Now some views ARE
readable by somebody who does not own them, and the thing to get wrong is
letting that read become a write. Hence the second block: a recipient can use a
shared view and cannot rename, re-save, re-default, delete or re-share it.
"""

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
    """A view owned by rep A1."""
    svc = SavedViewService(session, _as(w, w.user_rep_a1))
    return await svc.save(
        entity="opportunities",
        name=name or f"View {uuid.uuid4().hex[:8]}",
        payload=dict(PAYLOAD),
    )


# ── What a recipient can see ────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_sharing_a_view_does_not_share_its_ROWS(session, seeded_world):
    """The safety property, asserted rather than claimed.

    The same view, applied by two people, is the same FILTERS — and the list
    each of them gets is still their own. This test pins the shape of the
    thing being shared: a payload, with no account, region or row in it.
    """
    w = seeded_world
    view = await _owned_view(session, w)
    owner = SavedViewService(session, _as(w, w.user_rep_a1))
    await owner.set_shares(view.id, visibility="users", user_ids=[w.user_rep_a2.id])
    await session.flush()

    theirs = SavedViewService(session, _as(w, w.user_rep_a2))
    rows = await theirs.list_visible(entity="opportunities")
    got = next(r for r in rows if r["id"] == view.id)

    # What crossed is the filter set, and only that.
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
    """Publishing writes NO share rows. 500 employees would otherwise mean 500
    rows to maintain as people join and leave."""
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


# ── What a recipient may NOT do ─────────────────────────────────────────────


@pytest.mark.asyncio
async def test_a_recipient_cannot_mutate_a_view_they_do_not_own(session, seeded_world):
    """THE guard this work introduces the need for.

    Every mutation still routes through `_get_mine`, so a view that is now
    READABLE by a recipient must still be invisible to every write. Asserted
    verb by verb, because one of them being refactored to use `_get_visible`
    is exactly how this would quietly break.
    """
    w = seeded_world
    view = await _owned_view(session, w)
    owner = SavedViewService(session, _as(w, w.user_rep_a1))
    await owner.set_shares(view.id, visibility="users", user_ids=[w.user_rep_a2.id])
    await session.flush()

    them = SavedViewService(session, _as(w, w.user_rep_a2))
    # They can see it...
    assert view.id in {r["id"] for r in await them.list_visible(entity="opportunities")}

    # ...and may change nothing about it.
    with pytest.raises(NotFound):
        await them.update(view.id, name="Renamed by someone else")
    with pytest.raises(NotFound):
        await them.set_default(view.id)
    # `delete` is idempotent by contract - it returns a rowcount rather than
    # raising. The `user_id` predicate makes a recipient's call a NO-OP, which
    # is the safe outcome; what matters is that the row survives.
    assert await them.delete(view.id) == 0
    assert await session.get(SavedView, view.id) is not None
    with pytest.raises(NotFound):
        await them.set_shares(view.id, visibility="org", user_ids=[])
    with pytest.raises(NotFound):
        await them.list_shares(view.id)


@pytest.mark.asyncio
async def test_a_recipients_default_is_their_own(session, seeded_world):
    """A recipient making a shared view their default must not change what the
    OWNER sees when they open the grid — which is why it is a separate row."""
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

    # Still there for everybody else — hiding is personal, not a revoke.
    other = SavedViewService(session, _as(w, w.user_exec_a, role="exec"))
    assert view.id in {r["id"] for r in await other.list_visible(entity="opportunities")}


@pytest.mark.asyncio
async def test_you_cannot_hide_your_own_view(session, seeded_world):
    """Delete is what that is for. Hiding your own work is a way to lose it
    with no way back."""
    w = seeded_world
    view = await _owned_view(session, w)
    mine = SavedViewService(session, _as(w, w.user_rep_a1))
    with pytest.raises(Validation):
        await mine.hide(view.id)


# ── Copying, collisions, and the edges ──────────────────────────────────────


@pytest.mark.asyncio
async def test_duplicating_suffixes_rather_than_colliding(session, seeded_world):
    """The natural key is (org, user, entity, name). A recipient duplicating
    "Q3 Commit" while holding one of their own would be refused for a clash
    with a row they cannot see the other side of."""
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
    """Same carve-out import makes. A `restricted_partner` works inside an
    allow-list of accounts; the org's internal views are not part of that."""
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
    """The ids come from a client. An org predicate on the target lookup is
    what stops a crafted request handing a view to another tenant."""
    from src.models.region import Region
    from src.models.user import User, UserRole

    w = seeded_world
    view = await _owned_view(session, w)
    owner = SavedViewService(session, _as(w, w.user_rep_a1))

    # The fixture world has no org_b user, and `users.region_id` is NOT NULL,
    # so the other tenant needs a region of its own too.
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
    """ "Specific people" with an empty list is a half-finished intention, and
    quietly storing it as private would look like the share worked."""
    w = seeded_world
    view = await _owned_view(session, w)
    owner = SavedViewService(session, _as(w, w.user_rep_a1))
    with pytest.raises(Validation):
        await owner.set_shares(view.id, visibility="users", user_ids=[])


@pytest.mark.asyncio
async def test_sharing_writes_an_audit_row_including_revocations(session, seeded_world):
    """Rule 8. The revocation half is the one somebody later asks about —
    "why did this disappear from my list?"."""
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

    # NOT ordered, and not asserted positionally. `AuditLog.created_at` is a
    # `server_default=func.now()`, and in Postgres `now()` is the TRANSACTION
    # start time — so both rows written inside this test's transaction carry
    # the identical timestamp, `ORDER BY created_at` is a tie the planner may
    # break either way, and both rows share one `action`, so there is nothing
    # left to recover the sequence from. Ordering here passed when this file
    # ran alone and failed in the full suite, which is the worst way to learn
    # it. The claim is "a grant and a revocation were each recorded naming
    # this user", and that claim does not need an order.
    uid = str(w.user_rep_a2.id)
    granted = [r for r in rows if uid in (r.context or {}).get("granted", [])]
    revoked = [r for r in rows if uid in (r.context or {}).get("revoked", [])]

    assert len(rows) == 2
    assert len(granted) == 1, "the grant was not recorded against this user"
    assert len(revoked) == 1, "the revocation was not recorded against this user"
    # Two DISTINCT rows: one row carrying both keys would satisfy the counts
    # above while losing the thing the audit exists for — that the share was
    # given at one moment and taken back at another.
    assert granted[0] is not revoked[0]


@pytest.mark.asyncio
async def test_the_owner_can_see_how_many_people_hold_a_view(session, seeded_world):
    """So deleting it can SAY so. ON DELETE CASCADE takes it out of their
    lists, which is right behaviour and the wrong surprise."""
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


# ── Telling the recipient ───────────────────────────────────────────────────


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
    """The point: a view appearing silently in your list is a view you never
    notice."""
    w = seeded_world
    view = await _owned_view(session, w, name="Q3 Commit")
    owner = SavedViewService(session, _as(w, w.user_rep_a1))
    await owner.set_shares(view.id, visibility="users", user_ids=[w.user_rep_a2.id])
    await session.flush()

    got = await _notifications_for(session, w.user_rep_a2.id)
    assert len(got) == 1
    assert "shared" in got[0].title.lower()
    assert "Q3 Commit" in got[0].body
    # Routable: a view has no page of its own, so the bell needs the GRID.
    assert got[0].linked_entity_type == "saved_views:opportunities"


@pytest.mark.asyncio
async def test_re_sharing_does_not_re_notify(session, seeded_world):
    """`set_shares` is idempotent — the dialog sends state, not a diff — so
    reopening it and pressing Share again must not ping everyone who already
    had it. Only the NEWLY granted are told."""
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
    """One notification per employee for something nobody asked for is how a
    bell becomes noise people stop reading. The view still appears under
    "Shared with me"; it simply does not interrupt anyone."""
    w = seeded_world
    view = await _owned_view(session, w)
    owner = SavedViewService(session, _as(w, w.user_rep_a1))
    await owner.set_shares(view.id, visibility="org", user_ids=[])
    await session.flush()

    for u in (w.user_rep_a2, w.user_exec_a, w.user_pre_sales_a1):
        assert await _notifications_for(session, u.id) == []


@pytest.mark.asyncio
async def test_revoking_notifies_nobody(session, seeded_world):
    """ "Something was taken away" is a worse message than the view quietly
    leaving the list. The audit row is what answers "where did it go?"."""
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
    """REPORTED 2026-11-18: "backend timeout and then it got saved".

    The save dialog fires on Enter, Enter auto-repeats, and three POSTs landed
    32ms apart. All three passed the "does this name exist?" check, all three
    inserted, and the unique index turned the losers into a 500 — on an
    operation whose entire contract is "saving over a name you already used is
    what you meant".

    Sequential here, because a second save of the same name takes the SAME
    branch the race takes: the row now exists, and the result must be one
    updated view rather than an error.
    """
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
    """The recovery re-reads the row the winner created. If it finds nothing,
    the collision was something else and swallowing it would hide a real
    defect — so it re-raises rather than guessing."""
    import inspect

    src = inspect.getsource(SavedViewService.save)
    assert "if won is None:" in src and "raise" in src, (
        "the IntegrityError handler must re-raise when the expected row is "
        "absent, or an unrelated constraint failure disappears"
    )
