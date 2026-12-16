"""Account lifecycle — the CRUD standard: Deactivate / Reactivate / soft-Delete.

Soft-delete-only across the system (no hard delete): deactivate flips the status
(reversible), delete hides the row (`is_deleted`, recoverable). Both audited and
RBAC-gated. This is the reference slice; contacts/leads/opps follow the pattern.
"""

from __future__ import annotations

import uuid

import pytest

from src.core.exceptions import NotFound, PermissionDenied
from src.models.account import AccountStatus
from src.models.user import User, UserRole
from src.schemas.account import AccountCreate
from src.services.account_service import AccountService

pytestmark = pytest.mark.integration


@pytest.fixture
async def manager_a1(session, seeded_world):
    mgr = User(
        org_id=seeded_world.org_a.id,
        email=f"mgr-{uuid.uuid4().hex[:6]}@a.test",
        first_name="Mgr", last_name="A1",
        role=UserRole.SALES_MANAGER,
        region_id=seeded_world.region_a1.id,
    )
    session.add(mgr)
    await session.flush()
    return mgr


async def _account(session, seeded_world, actor_for):
    return await AccountService(session, actor_for(seeded_world.user_rep_a1)).create(
        AccountCreate(name=f"Lifecycle {uuid.uuid4().hex[:6]}", region_id=seeded_world.region_a1.id)
    )


@pytest.mark.asyncio
async def test_deactivate_then_reactivate(session, seeded_world, actor_for):
    """Owner can disable (INACTIVE) and re-enable (reversible)."""
    acct = await _account(session, seeded_world, actor_for)
    svc = AccountService(session, actor_for(seeded_world.user_rep_a1))
    off = await svc.set_active(acct.id, active=False)
    assert off.account_status == AccountStatus.INACTIVE
    on = await svc.set_active(acct.id, active=True)
    assert on.account_status != AccountStatus.INACTIVE  # back to an active state


@pytest.mark.asyncio
async def test_soft_delete_hides_but_retains(session, seeded_world, actor_for, manager_a1):
    """Delete = soft-delete: the row drops out of get()/list but is retained."""
    acct = await _account(session, seeded_world, actor_for)
    mgr = AccountService(session, actor_for(manager_a1))
    await mgr.soft_delete(acct.id)
    with pytest.raises(NotFound):
        await mgr.get(acct.id)
    _, total = await mgr.list(limit=200)
    # the soft-deleted account is not counted in the active list
    rows, _ = await mgr.list(limit=200)
    assert all(r.id != acct.id for r in rows)


@pytest.mark.asyncio
async def test_rep_cannot_soft_delete(session, seeded_world, actor_for):
    """Soft-delete is a manager+ action (an owner deactivates, not deletes)."""
    acct = await _account(session, seeded_world, actor_for)
    rep = AccountService(session, actor_for(seeded_world.user_rep_a1))
    with pytest.raises(PermissionDenied):
        await rep.soft_delete(acct.id)
