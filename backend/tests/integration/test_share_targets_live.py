
from __future__ import annotations

import uuid

import pytest

from src.models.user import User, UserRole
from src.routers.users import list_share_targets
from src.services.base import ActorContext

pytestmark = pytest.mark.integration


def _as(user, role="sales_rep") -> ActorContext:
    return ActorContext(
        org_id=user.org_id, user_id=user.id, role=role,
        region_id=user.region_id, is_restricted_partner=False,
    )


@pytest.fixture
async def findable(session, seeded_world):
    w = seeded_world
    tag = uuid.uuid4().hex[:8]
    u = User(
        org_id=w.org_a.id, email=f"zan-{tag}@example.com",
        first_name=f"Zanthe{tag}", last_name="Quillfeather",
        role=UserRole.SALES_REP, region_id=w.region_a1.id, is_active=True,
    )
    session.add(u)
    await session.flush()
    return u


@pytest.mark.asyncio
async def test_a_rep_can_find_a_colleague(session, seeded_world, findable):
    w = seeded_world
    rows = await list_share_targets(
        actor=_as(w.user_rep_a1), session=session,
        q=findable.first_name[:6], limit=15,
    )
    assert findable.id in {r.id for r in rows}


@pytest.mark.asyncio
async def test_it_returns_a_name_and_NOTHING_else(session, seeded_world, findable):
    w = seeded_world
    rows = await list_share_targets(
        actor=_as(w.user_rep_a1), session=session,
        q=findable.first_name[:6], limit=15,
    )
    assert rows, "precondition: the fixture must be findable"
    assert set(rows[0].model_dump()) == {"id", "name"}


@pytest.mark.asyncio
async def test_you_cannot_browse_the_roster(session, seeded_world):
    import inspect

    sig = inspect.signature(list_share_targets)
    q = sig.parameters["q"]
    assert q.default is inspect.Parameter.empty, "q must be REQUIRED"

    declared = str(q.annotation)
    assert "min_length=2" in declared, (
        f"q needs a two-character minimum or this becomes a roster dump; "
        f"declared as {declared!r}"
    )


@pytest.mark.asyncio
async def test_it_excludes_yourself_an_external_partner_and_the_inactive(
    session, seeded_world
):
    w = seeded_world
    tag = uuid.uuid4().hex[:8]
    surname = f"Shareable{tag}"

    gone = User(
        org_id=w.org_a.id, email=f"gone-{tag}@example.com",
        first_name="Inactive", last_name=surname, role=UserRole.SALES_REP,
        region_id=w.region_a1.id, is_active=False,
    )
    partner = User(
        org_id=w.org_a.id, email=f"ext-{tag}@example.com",
        first_name="External", last_name=surname,
        role=UserRole.RESTRICTED_PARTNER, region_id=w.region_a1.id,
        is_active=True, is_restricted_partner=True,
    )
    ok = User(
        org_id=w.org_a.id, email=f"ok-{tag}@example.com",
        first_name="Ordinary", last_name=surname, role=UserRole.SALES_REP,
        region_id=w.region_a1.id, is_active=True,
    )
    session.add_all([gone, partner, ok])
    await session.flush()

    rows = await list_share_targets(
        actor=_as(w.user_rep_a1), session=session, q=surname[:10], limit=25,
    )
    found = {r.id for r in rows}

    assert ok.id in found
    assert gone.id not in found, "an inactive user cannot use a shared view"
    assert partner.id not in found, "an external partner is not a target"
    assert w.user_rep_a1.id not in found, "sharing with yourself is a no-op"


@pytest.mark.asyncio
async def test_it_never_crosses_the_org_boundary(session, seeded_world):
    w = seeded_world
    tag = uuid.uuid4().hex[:8]
    other = User(
        org_id=w.org_b.id, email=f"b-{tag}@example.com",
        first_name=f"Bravo{tag}", last_name="Tenant", role=UserRole.SALES_REP,
        region_id=w.region_b1.id, is_active=True,
    )
    session.add(other)
    await session.flush()

    rows = await list_share_targets(
        actor=_as(w.user_rep_a1), session=session, q=f"Bravo{tag}"[:8], limit=25,
    )
    assert other.id not in {r.id for r in rows}
