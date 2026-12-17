
from __future__ import annotations

import pytest

from src.services.timezone import resolve_tz_name

pytestmark = pytest.mark.integration


@pytest.mark.asyncio
async def test_timezone_defaults_unset_and_resolves_utc(session, seeded_world):
    user = seeded_world.user_rep_a1
    assert user.timezone is None
    assert resolve_tz_name(user) == "UTC"


@pytest.mark.asyncio
async def test_timezone_persists_and_resolves(session, seeded_world):
    user = seeded_world.user_rep_a1
    user.timezone = "Asia/Kolkata"
    await session.flush()
    await session.refresh(user)
    assert user.timezone == "Asia/Kolkata"
    assert resolve_tz_name(user) == "Asia/Kolkata"


@pytest.mark.asyncio
async def test_stored_but_invalid_zone_degrades_to_utc(session, seeded_world):
    user = seeded_world.user_rep_a1
    user.timezone = "Bad/Zone"
    await session.flush()
    assert resolve_tz_name(user) == "UTC"


@pytest.mark.asyncio
async def test_resolve_user_tz_loads_target_from_db(session, seeded_world, actor_for):
    from src.services.base import TenantScopedService

    w = seeded_world
    w.user_rep_a2.timezone = "America/New_York"
    await session.flush()

    svc = TenantScopedService(session, actor_for(w.user_rep_a1))
    assert await svc.resolve_user_tz(w.user_rep_a2.id) == "America/New_York"
    assert await svc.resolve_user_tz() == "UTC"
