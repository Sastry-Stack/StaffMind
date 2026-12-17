
from __future__ import annotations

import asyncio
import time
import uuid

import pytest

from src.core import tenant_state

pytestmark = pytest.mark.integration


class _RefusingRedis:

    def __init__(self) -> None:
        self.attempts = 0

    async def get(self, *a, **kw):
        self.attempts += 1
        raise ConnectionError("Error 111 connecting to redis: Connection refused")

    async def set(self, *a, **kw):
        self.attempts += 1
        raise ConnectionError("Error 111 connecting to redis: Connection refused")

    async def aclose(self) -> None:
        return None


class _HangingRedis:

    def __init__(self, delay: float = 30.0) -> None:
        self.attempts = 0
        self._delay = delay

    async def get(self, *a, **kw):
        self.attempts += 1
        await asyncio.sleep(self._delay)
        raise AssertionError("unreachable — the caller should have given up")

    async def set(self, *a, **kw):
        self.attempts += 1
        await asyncio.sleep(self._delay)
        raise AssertionError("unreachable — the caller should have given up")

    async def aclose(self) -> None:
        return None


@pytest.fixture(autouse=True)
def _clean_latch():
    tenant_state.clear_cache()
    yield
    tenant_state.clear_cache()


def _install(monkeypatch, fake):
    async def _fake_redis():
        return fake

    monkeypatch.setattr(tenant_state, "_redis", _fake_redis)
    return fake


@pytest.mark.asyncio
async def test_the_database_fallback_completes_when_redis_refuses(
    session, seeded_world
):
    with pytest.MonkeyPatch.context() as mp:
        _install(mp, _RefusingRedis())
        denied = await tenant_state.org_denied_reason(seeded_world.org_a.id, session)

    assert denied is None


@pytest.mark.asyncio
async def test_the_database_fallback_completes_when_redis_hangs(
    session, seeded_world
):
    with pytest.MonkeyPatch.context() as mp:
        _install(mp, _HangingRedis(delay=30.0))
        started = time.monotonic()
        denied = await asyncio.wait_for(
            tenant_state.org_denied_reason(seeded_world.org_a.id, session),
            timeout=10.0,
        )
        elapsed = time.monotonic() - started

    assert denied is None
    assert elapsed < 10.0


@pytest.mark.asyncio
async def test_a_suspended_org_is_still_refused_with_redis_down(
    session, seeded_world
):
    from src.models.organization import Organization

    org = await session.get(Organization, seeded_world.org_a.id)
    prior, org.status = org.status, "suspended"
    await session.flush()
    try:
        with pytest.MonkeyPatch.context() as mp:
            _install(mp, _RefusingRedis())
            denied = await tenant_state.org_denied_reason(org.id, session)
        assert denied == "suspended"
    finally:
        org.status = prior
        await session.flush()


@pytest.mark.asyncio
async def test_one_failure_spares_the_requests_behind_it(session, seeded_world):
    with pytest.MonkeyPatch.context() as mp:
        fake = _install(mp, _RefusingRedis())
        for _ in range(10):
            await tenant_state.org_denied_reason(seeded_world.org_a.id, session)

    assert fake.attempts == 1, (
        f"expected the latch to absorb 9 of 10 calls, saw {fake.attempts} attempts"
    )


@pytest.mark.asyncio
async def test_callers_arriving_after_a_fault_do_not_queue_behind_it(
    session, seeded_world
):
    with pytest.MonkeyPatch.context() as mp:
        fake = _install(mp, _HangingRedis(delay=30.0))

        async def one():
            return await tenant_state.org_denied_reason(
                seeded_world.org_a.id, session
            )

        started = time.monotonic()
        assert await one() is None
        first = time.monotonic() - started
        assert first < tenant_state.REDIS_OP_BUDGET_S + 2.0
        assert fake.attempts == 1

        results = await asyncio.wait_for(
            asyncio.gather(*(one() for _ in range(20))), timeout=10.0
        )

    assert all(r is None for r in results)
    assert fake.attempts == 1, (
        f"the 20 callers behind the fault made {fake.attempts - 1} further attempts"
    )


@pytest.mark.asyncio
async def test_a_simultaneous_burst_is_bounded_even_though_the_latch_cannot_help(
    session, seeded_world
):
    with pytest.MonkeyPatch.context() as mp:
        fake = _install(mp, _HangingRedis(delay=30.0))

        async def one():
            return await tenant_state.org_denied_reason(
                seeded_world.org_a.id, session
            )

        started = time.monotonic()
        results = await asyncio.wait_for(
            asyncio.gather(*(one() for _ in range(20))),
            timeout=tenant_state.REDIS_OP_BUDGET_S + 8.0,
        )
        elapsed = time.monotonic() - started

    assert all(r is None for r in results)
    assert elapsed < tenant_state.REDIS_OP_BUDGET_S + 8.0
    assert fake.attempts <= 20


@pytest.mark.asyncio
async def test_the_latch_releases_so_recovery_needs_no_restart(
    session, seeded_world, monkeypatch
):
    monkeypatch.setattr(tenant_state, "REDIS_DOWN_LATCH_SECONDS", 0.2)

    with pytest.MonkeyPatch.context() as mp:
        fake = _install(mp, _RefusingRedis())
        await tenant_state.org_denied_reason(seeded_world.org_a.id, session)
        assert fake.attempts == 1

        tenant_state.clear_cache()
        tenant_state._latch_redis_down()
        await asyncio.sleep(0.3)

        await tenant_state.org_denied_reason(seeded_world.org_a.id, session)

    assert fake.attempts == 2


@pytest.mark.asyncio
async def test_a_redis_fault_does_not_sign_the_user_out(session, seeded_world):
    from src.core.exceptions import DegradedMode, Unauthorized
    from src.services import auth_service

    async def _fake_redis():
        return _RefusingRedis()

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(auth_service, "_redis", _fake_redis)
        with pytest.raises(DegradedMode) as caught:
            await auth_service.refresh_tokens(session, "any-token-at-all")

    assert caught.value.details.get("integration") == "redis"
    assert not isinstance(caught.value, Unauthorized)


@pytest.mark.asyncio
async def test_a_connect_to_a_black_hole_gives_up_quickly():
    from redis.exceptions import RedisError

    from src.core.redis_client import CONNECT_TIMEOUT_S, async_redis

    client = async_redis("redis://10.255.255.1:6379/0")
    started = time.monotonic()
    try:
        with pytest.raises((RedisError, OSError, asyncio.TimeoutError)):
            await client.get(f"never-read-{uuid.uuid4()}")
    finally:
        await client.aclose()
    elapsed = time.monotonic() - started

    assert elapsed < CONNECT_TIMEOUT_S + 4.0, (
        f"connect took {elapsed:.1f}s — the socket timeout is not being applied"
    )
