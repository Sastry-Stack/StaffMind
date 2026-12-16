"""Reliability tombstones (2026-07-10 review).

  * Notification poison-pill: one notification to a deactivated recipient
    used to raise out of dispatch_pending — the batch is created_at ASC, so
    the same row crashed every subsequent run and ALL delivery for the org
    (and every org after it in the beat loop) halted forever.
  * Multi-org duplicate email: the same address in two orgs (schema-legal)
    made local-login/forgot-password raise MultipleResultsFound → 500 for
    BOTH users.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from src.models.agent_decision import NotificationChannel, NotificationStatus
from src.models.user import User, UserRole
from src.services.notification_service import NotificationService

pytestmark = pytest.mark.integration


@pytest.mark.asyncio
async def test_poison_notification_does_not_stall_the_batch(
    session, seeded_world, actor_for, monkeypatch
):
    w = seeded_world
    svc = NotificationService(session, actor_for(w.user_exec_a))

    # A notification to a user who is later DEACTIVATED (poison row, oldest
    # in the batch) followed by a healthy one.
    ghost = User(
        org_id=w.org_a.id, email=f"ghost-{uuid.uuid4().hex[:6]}@a.test",
        first_name="Gone", last_name="User", role=UserRole.SALES_REP,
        region_id=w.region_a1.id,
    )
    session.add(ghost)
    await session.flush()
    poison = await svc.enqueue(
        recipient_user_id=ghost.id,
        channel=NotificationChannel.IN_APP,
        title="to a ghost", body="x",
    )
    ghost.is_active = False
    healthy = await svc.enqueue(
        recipient_user_id=w.user_rep_a1.id,
        channel=NotificationChannel.IN_APP,
        title="to a live user", body="y",
    )
    await session.flush()

    res = await svc.dispatch_pending(max_batch=50)
    assert res["sent"] >= 1
    await session.refresh(poison)
    await session.refresh(healthy)
    # The poison row lands FAILED (audited), the healthy one DELIVERS —
    # the old flow raised at the poison row and delivered nothing, forever.
    assert poison.status == NotificationStatus.FAILED
    assert healthy.status == NotificationStatus.SENT


@pytest.mark.asyncio
async def test_duplicate_email_across_orgs_does_not_500_login(
    session, seeded_world,
):
    """Two orgs, one email — login must pick deterministically, not crash."""
    from unittest.mock import MagicMock

    from src.routers.auth import LocalLoginBody, local_login

    w = seeded_world
    email = f"dup-{uuid.uuid4().hex[:6]}@shared-example.com"
    u1 = User(org_id=w.org_a.id, email=email, first_name="A", last_name="One",
              role=UserRole.SALES_REP, region_id=w.region_a1.id)
    u2 = User(org_id=w.org_b.id, email=email, first_name="B", last_name="Two",
              role=UserRole.SALES_REP, region_id=w.region_b1.id)
    session.add_all([u1, u2])
    await session.flush()

    req = MagicMock()
    req.client.host = "127.0.0.1"
    req.headers = {}
    # Either honest outcome is fine (401 refusal, or a dev-mock success for
    # hash-less users) — MultipleResultsFound (a 500 for BOTH users) is the
    # defect this test pins.
    from src.core.exceptions import Unauthorized

    try:
        await local_login(
            LocalLoginBody(email=email, password="definitely-wrong"),
            session,
            req,
        )
    except Unauthorized:
        pass  # equally honest
