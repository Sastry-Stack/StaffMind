"""User.timezone preference — persistence + resolver (Core commit 1), real DB.

Proves the additive column round-trips and that the resolver reads it correctly
(the real read path used by every server-side surface). Endpoint-level
validation (`normalize_timezone`, clear-on-null) is fully covered by the pure
suite tests/test_timezone.py; here we prove storage + resolution on Postgres.
"""

from __future__ import annotations

import pytest

from src.services.timezone import resolve_tz_name

pytestmark = pytest.mark.integration


@pytest.mark.asyncio
async def test_timezone_defaults_unset_and_resolves_utc(session, seeded_world):
    user = seeded_world.user_rep_a1
    # Additive + nullable: existing/seeded users have no preference…
    assert user.timezone is None
    # …and the resolver falls back to UTC (never guesses, never crashes).
    assert resolve_tz_name(user) == "UTC"


@pytest.mark.asyncio
async def test_timezone_persists_and_resolves(session, seeded_world):
    user = seeded_world.user_rep_a1
    user.timezone = "Asia/Kolkata"
    await session.flush()
    await session.refresh(user)  # reload from the DB (async)
    assert user.timezone == "Asia/Kolkata"
    assert resolve_tz_name(user) == "Asia/Kolkata"


@pytest.mark.asyncio
async def test_stored_but_invalid_zone_degrades_to_utc(session, seeded_world):
    # A value that later became an unknown zone must not break read paths.
    user = seeded_world.user_rep_a1
    user.timezone = "Bad/Zone"  # persisted directly (bypassing the set-path guard)
    await session.flush()
    assert resolve_tz_name(user) == "UTC"


@pytest.mark.asyncio
async def test_resolve_user_tz_loads_target_from_db(session, seeded_world, actor_for):
    """Server-rendered surfaces (worker/exports/notifications) resolve a target
    user's tz from the DB — the recipient/owner is often NOT the actor."""
    from src.services.base import TenantScopedService

    w = seeded_world
    w.user_rep_a2.timezone = "America/New_York"
    await session.flush()

    svc = TenantScopedService(session, actor_for(w.user_rep_a1))  # a DIFFERENT actor
    assert await svc.resolve_user_tz(w.user_rep_a2.id) == "America/New_York"
    # Defaults to the actor (rep_a1, unset) → UTC.
    assert await svc.resolve_user_tz() == "UTC"
