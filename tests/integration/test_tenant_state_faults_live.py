"""What the application does when Redis stops answering.

THE REGRESSION SUITE FOR THE OUTAGE OF 2026-12-08.

For thirty minutes the API could not open new connections to Redis. Redis
itself was fine the whole time -- low load, zero server errors, existing
connections serving normally -- so this was the network path between the
Container Apps environment and the cache, not the cache. It became a total
outage anyway, and the reason was entirely ours:

  * every authenticated request makes up to four serial Redis reads in
    `_resolve_actor`, plus up to four cache write-backs;
  * no Redis client in the codebase set a connect timeout, so each of those
    BLOCKED rather than failing;
  * each blocked request was still holding its database connection. The pool
    is 10 + 5. Seventeen minutes in, all fifteen were held by requests frozen
    on Redis and routes that never touch Redis began failing too;
  * and `org_denied_reason`'s database fallback -- the thing this module was
    built around -- never actually completed, because the cache write-back on
    the line after it was unguarded and raised straight out of the request.

WHY THIS FILE EXISTS AND `test_sso_per_org_live.py` DID NOT CATCH IT.

That file already carries the principle, from the 2026-10-05 Redis incident:
"a broken dependency NEVER AGAIN presents as a user mistake". It did not catch
this one because its `_BrokenRedis` RAISES, immediately. Dec 8 was a HANG. A
fake that raises instantly passes every assertion about error handling while
the real system blocks forever, because the thing being tested -- how long we
are prepared to wait -- never happens.

So both fakes live here, side by side, and the distinction is the point.
"""

from __future__ import annotations

import asyncio
import time
import uuid

import pytest

from src.core import tenant_state

pytestmark = pytest.mark.integration


# --------------------------------------------------------------- the fakes


class _RefusingRedis:
    """Connection refused: the failure mode that was already tested."""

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
    """Connection accepted by nothing and refused by nothing -- the packets
    simply go nowhere. THIS is 2026-12-08, and it is the one a raising fake
    cannot stand in for: an error returns, a hang occupies."""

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
    """Every test starts with no cached state and no unreachable-latch, and
    leaves none behind. A latch leaking into the next test would read a healthy
    Redis as down for five seconds and fail something unrelated."""
    tenant_state.clear_cache()
    yield
    tenant_state.clear_cache()


def _install(monkeypatch, fake):
    async def _fake_redis():
        return fake

    monkeypatch.setattr(tenant_state, "_redis", _fake_redis)
    return fake


# ------------------------------------------------- the fallback must finish


@pytest.mark.asyncio
async def test_the_database_fallback_completes_when_redis_refuses(
    session, seeded_world
):
    """The 2026-12-08 defect, stated as an assertion.

    The read already degraded correctly and the database query already
    succeeded. Then the cache write-back on the next line raised, out of
    `org_denied_reason`, out of `_resolve_actor`, and the user got a 500 -- so
    the fallback the whole module is built around never ran to completion. A
    best-effort cache write must not be able to fail an authoritative read.
    """
    with pytest.MonkeyPatch.context() as mp:
        _install(mp, _RefusingRedis())
        denied = await tenant_state.org_denied_reason(seeded_world.org_a.id, session)

    # An active org, resolved from Postgres, with Redis refusing throughout.
    assert denied is None


@pytest.mark.asyncio
async def test_the_database_fallback_completes_when_redis_hangs(
    session, seeded_world
):
    """The same guarantee against the failure mode that actually happened."""
    with pytest.MonkeyPatch.context() as mp:
        _install(mp, _HangingRedis(delay=30.0))
        started = time.monotonic()
        denied = await asyncio.wait_for(
            tenant_state.org_denied_reason(seeded_world.org_a.id, session),
            timeout=10.0,
        )
        elapsed = time.monotonic() - started

    assert denied is None
    # The fake hangs for 30s. Arriving at all means we stopped waiting for it.
    assert elapsed < 10.0


@pytest.mark.asyncio
async def test_a_suspended_org_is_still_refused_with_redis_down(
    session, seeded_world
):
    """Degrading must not mean failing OPEN.

    This is the half that matters more than the outage: the fallback exists so
    a suspended tenant is still refused when the cache cannot say so. If the
    fix above had been "swallow everything and allow", it would have traded a
    availability bug for a tenancy one.
    """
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


# ------------------------------------------------------------- the latch


@pytest.mark.asyncio
async def test_one_failure_spares_the_requests_behind_it(session, seeded_world):
    """The pile-up, which is what actually exhausted the connection pool.

    Without the latch every request for the full thirty minutes opened its own
    blocking connect -- up to eight per request -- while holding a database
    connection. The assertion is not "it still works": it is that the SECOND
    caller does not pay the first caller's cost again.
    """
    with pytest.MonkeyPatch.context() as mp:
        fake = _install(mp, _RefusingRedis())
        for _ in range(10):
            await tenant_state.org_denied_reason(seeded_world.org_a.id, session)

    # Ten calls, one attempt. (The in-process cache is not doing this work:
    # a failed read is deliberately never cached, so without the latch this
    # would be ten.)
    assert fake.attempts == 1, (
        f"expected the latch to absorb 9 of 10 calls, saw {fake.attempts} attempts"
    )


@pytest.mark.asyncio
async def test_callers_arriving_after_a_fault_do_not_queue_behind_it(
    session, seeded_world
):
    """The outage in miniature: requests arriving while Redis hangs.

    Each one used to take a full unbounded connect while holding a pool
    connection. Fifteen of those and the API is down. Once the fault has been
    OBSERVED, the arrivals behind it must not touch the dead socket at all.
    """
    with pytest.MonkeyPatch.context() as mp:
        fake = _install(mp, _HangingRedis(delay=30.0))

        async def one():
            return await tenant_state.org_denied_reason(
                seeded_world.org_a.id, session
            )

        # The first caller discovers the fault. It pays the module's budget --
        # bounded, and far short of the 30s the fake would otherwise hold it.
        started = time.monotonic()
        assert await one() is None
        first = time.monotonic() - started
        assert first < tenant_state.REDIS_OP_BUDGET_S + 2.0
        assert fake.attempts == 1

        results = await asyncio.wait_for(
            asyncio.gather(*(one() for _ in range(20))), timeout=10.0
        )

    assert all(r is None for r in results)
    # Twenty arrivals, and not one of them went near the dead socket.
    assert fake.attempts == 1, (
        f"the 20 callers behind the fault made {fake.attempts - 1} further attempts"
    )


@pytest.mark.asyncio
async def test_a_simultaneous_burst_is_bounded_even_though_the_latch_cannot_help(
    session, seeded_world
):
    """The latch's honest limit, written down so nobody assumes more of it.

    Callers already IN FLIGHT when the fault is discovered cannot be spared by
    it -- they all passed the check before the first one failed. The latch
    spares the requests that arrive AFTERWARDS, which during a thirty-minute
    outage is essentially all of them.

    So the guarantee for a simultaneous burst is a different one, and it is the
    one that actually prevents pool exhaustion: every caller is BOUNDED. On
    2026-12-08 they were not, and fifteen of them held the whole pool until the
    client gave up.
    """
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

    # Every one of them still got a correct answer, from the database.
    assert all(r is None for r in results)
    # They waited once, together — not 20 x 30s, and not forever.
    assert elapsed < tenant_state.REDIS_OP_BUDGET_S + 8.0
    assert fake.attempts <= 20


@pytest.mark.asyncio
async def test_the_latch_releases_so_recovery_needs_no_restart(
    session, seeded_world, monkeypatch
):
    """A latch that did not expire would turn a blip into an outage of our own
    making. Recovery has to be automatic and quick -- it is deliberately set
    shorter than the state cache TTL."""
    monkeypatch.setattr(tenant_state, "REDIS_DOWN_LATCH_SECONDS", 0.2)

    with pytest.MonkeyPatch.context() as mp:
        fake = _install(mp, _RefusingRedis())
        await tenant_state.org_denied_reason(seeded_world.org_a.id, session)
        assert fake.attempts == 1

        tenant_state.clear_cache()
        tenant_state._latch_redis_down()  # re-arm with the patched short window
        await asyncio.sleep(0.3)

        await tenant_state.org_denied_reason(seeded_world.org_a.id, session)

    # It tried again of its own accord. Nobody restarted anything.
    assert fake.attempts == 2


# ----------------------------------------- a fault is not the user's fault


@pytest.mark.asyncio
async def test_a_redis_fault_does_not_sign_the_user_out(session, seeded_world):
    """`refresh_tokens` is the function in the production traceback.

    It was the one Redis path that did not follow the `DegradedMode` precedent
    its own neighbours in this module already used, so an unreachable session
    store surfaced as a raw 500 -- and, one layer up, as a sign-out. Three
    people were signed out on Dec 8 by an infrastructure fault they had no part
    in. A store that cannot be READ has not told us the token is bad; it has
    told us nothing, and nothing must not be reported as a verdict.
    """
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


# ------------------------------------------- the timeouts are really applied


@pytest.mark.asyncio
async def test_a_connect_to_a_black_hole_gives_up_quickly():
    """The one test that exercises a REAL socket.

    Everything above monkeypatches the client, so none of it can prove the
    thing that was actually missing on Dec 8: a connect timeout. This points a
    real client at an address that neither answers nor refuses -- packets go
    nowhere, which is precisely what the production network path did -- and
    asserts we stop waiting. Before `core/redis_client` existed, this call
    would have hung until something else gave up first.
    """
    from redis.exceptions import RedisError

    from src.core.redis_client import CONNECT_TIMEOUT_S, async_redis

    client = async_redis("redis://10.255.255.1:6379/0")
    started = time.monotonic()
    try:
        # `RedisError` covers both shapes the client can raise here (a timeout
        # and a connection error); which one arrives depends on the host's
        # network stack, and the test is about the CLOCK, not the class.
        with pytest.raises((RedisError, OSError, asyncio.TimeoutError)):
            await client.get(f"never-read-{uuid.uuid4()}")
    finally:
        await client.aclose()
    elapsed = time.monotonic() - started

    # Generous upper bound: the assertion is "bounded at all", not the exact
    # number. An unbounded connect is the defect; a slow CI box is not.
    assert elapsed < CONNECT_TIMEOUT_S + 4.0, (
        f"connect took {elapsed:.1f}s — the socket timeout is not being applied"
    )
