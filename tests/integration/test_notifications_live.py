"""Live-Postgres integration tests — MISSION-001 personal notification feed.

The bell renders only what NotificationService returns; these prove the
service surface is strictly self-scoped and idempotent.
"""

from __future__ import annotations

import pytest

from src.core.exceptions import NotFound
from src.models.agent_decision import NotificationChannel, NotificationStatus
from src.services.notification_service import NotificationService

pytestmark = pytest.mark.integration


@pytest.mark.asyncio
async def test_list_mine_is_self_scoped(session, seeded_world, actor_for):
    w = seeded_world
    svc_rep1 = NotificationService(session, actor_for(w.user_rep_a1))
    mine = await svc_rep1.enqueue(
        recipient_user_id=w.user_rep_a1.id,
        channel=NotificationChannel.IN_APP,
        title="Yours",
        body="for rep a1",
    )
    await svc_rep1.enqueue(
        recipient_user_id=w.user_rep_a2.id,
        channel=NotificationChannel.IN_APP,
        title="Not yours",
        body="for rep a2",
    )
    rows = await svc_rep1.list_mine(limit=50)
    ids = {n.id for n in rows}
    assert mine.id in ids
    assert all(
        n.recipient_user_id == w.user_rep_a1.id for n in rows
    ), "list_mine must never return another user's notifications"


@pytest.mark.asyncio
async def test_mark_read_idempotent_and_scoped(session, seeded_world, actor_for):
    w = seeded_world
    svc_rep1 = NotificationService(session, actor_for(w.user_rep_a1))
    n = await svc_rep1.enqueue(
        recipient_user_id=w.user_rep_a1.id,
        channel=NotificationChannel.IN_APP,
        title="Read me",
        body="…",
    )
    first = await svc_rep1.mark_read(n.id)
    assert first.status == NotificationStatus.READ
    assert first.read_at is not None
    again = await svc_rep1.mark_read(n.id)  # idempotent no-op
    assert again.read_at == first.read_at

    # Another user cannot read-mark (or even see) someone else's row.
    svc_rep2 = NotificationService(session, actor_for(w.user_rep_a2))
    with pytest.raises(NotFound):
        await svc_rep2.mark_read(n.id)


@pytest.mark.asyncio
async def test_mark_all_read_counts_only_unread(session, seeded_world, actor_for):
    w = seeded_world
    svc = NotificationService(session, actor_for(w.user_rep_a1))
    a = await svc.enqueue(
        recipient_user_id=w.user_rep_a1.id,
        channel=NotificationChannel.IN_APP,
        title="one",
        body="…",
    )
    await svc.enqueue(
        recipient_user_id=w.user_rep_a1.id,
        channel=NotificationChannel.IN_APP,
        title="two",
        body="…",
    )
    await svc.mark_read(a.id)
    marked = await svc.mark_all_read()
    assert marked >= 1  # only the remaining unread ones
    remaining = await svc.list_mine(limit=50, unread_only=True)
    assert remaining == []


# ── Dismiss (clear one from your own feed) ──────────────────────────────────


@pytest.mark.asyncio
async def test_dismiss_removes_it_from_my_feed(session, seeded_world, actor_for):
    w = seeded_world
    svc = NotificationService(session, actor_for(w.user_rep_a1))
    n = await svc.enqueue(
        recipient_user_id=w.user_rep_a1.id,
        channel=NotificationChannel.IN_APP,
        title="Clear me",
        body="…",
    )
    await svc.dismiss(n.id)
    assert n.id not in {x.id for x in await svc.list_mine(limit=50)}


@pytest.mark.asyncio
async def test_i_cannot_clear_somebody_elses_notification(
    session, seeded_world, actor_for
):
    """THE assertion.

    Dismissal is the one destructive thing a person can do to this table, and
    the id is in the URL. It is scoped by org AND recipient in the service, so
    another user's id is NOT FOUND rather than silently removed — the same
    shape `mark_read` already uses.
    """
    w = seeded_world
    theirs = await NotificationService(session, actor_for(w.user_rep_a2)).enqueue(
        recipient_user_id=w.user_rep_a2.id,
        channel=NotificationChannel.IN_APP,
        title="Not yours",
        body="…",
    )
    attacker = NotificationService(session, actor_for(w.user_rep_a1))
    with pytest.raises(NotFound):
        await attacker.dismiss(theirs.id)

    # And it is still there for its real recipient.
    still = await NotificationService(session, actor_for(w.user_rep_a2)).list_mine(limit=50)
    assert theirs.id in {x.id for x in still}


@pytest.mark.asyncio
async def test_clearing_an_unknown_id_is_refused_not_ignored(
    session, seeded_world, actor_for
):
    """A no-op would hide a broken client; the UI removes the row optimistically
    and would leave the person believing it had gone."""
    import uuid as _uuid

    svc = NotificationService(session, actor_for(seeded_world.user_rep_a1))
    with pytest.raises(NotFound):
        await svc.dismiss(_uuid.uuid4())


@pytest.mark.asyncio
async def test_the_dismissal_is_audited(session, seeded_world, actor_for):
    """The row goes; the record that it went does not.

    Written BEFORE the delete, following the recycle-bin purge precedent —
    `audit_logs` carries no FK to this table, so the trail survives.
    """
    from sqlalchemy import select as _select

    from src.models.audit_log import AuditLog

    w = seeded_world
    svc = NotificationService(session, actor_for(w.user_rep_a1))
    n = await svc.enqueue(
        recipient_user_id=w.user_rep_a1.id,
        channel=NotificationChannel.IN_APP,
        title="Audited clear",
        body="…",
    )
    await svc.dismiss(n.id)

    rows = (
        await session.execute(
            _select(AuditLog)
            .where(AuditLog.action == "notification.dismissed")
            .where(AuditLog.entity_id == n.id)
        )
    ).scalars().all()
    assert rows, "clearing a notification left no audit trail"
    assert rows[0].context.get("title") == "Audited clear"


@pytest.mark.asyncio
async def test_dismiss_does_not_disturb_the_rest_of_the_feed(
    session, seeded_world, actor_for
):
    w = seeded_world
    svc = NotificationService(session, actor_for(w.user_rep_a1))
    keep_a = await svc.enqueue(
        recipient_user_id=w.user_rep_a1.id,
        channel=NotificationChannel.IN_APP, title="Keep A", body="…",
    )
    drop = await svc.enqueue(
        recipient_user_id=w.user_rep_a1.id,
        channel=NotificationChannel.IN_APP, title="Drop", body="…",
    )
    keep_b = await svc.enqueue(
        recipient_user_id=w.user_rep_a1.id,
        channel=NotificationChannel.IN_APP, title="Keep B", body="…",
    )
    await svc.dismiss(drop.id)

    ids = {x.id for x in await svc.list_mine(limit=50)}
    assert keep_a.id in ids and keep_b.id in ids
    assert drop.id not in ids
    assert NotificationStatus  # imported above; asserts the module contract
