"""The ONE place a Redis client is built, and the ONE place its timeouts live.

Why this module exists
----------------------
On 2026-12-08 the API could not open new connections to Redis for ~30 minutes.
Redis itself was healthy the whole time -- low load, zero server errors, existing
connections fine -- so this was the network path, not the cache. It became a
total outage anyway, because of how the application waited:

  * every authenticated request makes up to four serial Redis reads in
    `_resolve_actor` (`core/deps.py`), plus up to four cache write-backs;
  * NO Redis client in the codebase set a connect timeout, so each of those
    BLOCKED instead of failing;
  * each blocked request was still holding its database connection, and the
    pool is 10 + 5. Seventeen minutes later all fifteen were held by requests
    frozen on Redis, and every route failed -- including the ones that never
    touch Redis at all.

A dependency with no timeout is not a dependency, it is a liability shared by
every request in the process. The timeouts below are the fix; they belong in one
module because eight call sites spelled them out separately is exactly how one
site gets missed, and the one that is missed is the one that hangs.

Choosing the numbers
--------------------
The browser gives up at 15s (`frontend/src/lib/api/client.ts`, API_TIMEOUT_MS).
A single authenticated request can touch Redis up to eight times, so the connect
timeout has to be small enough that the worst case still fits inside the budget
the user is actually willing to wait: 8 x 1.0s leaves headroom for the database
work either side. `tenant_state` layers a short unreachable-latch on top, so in a
real outage a request pays this cost roughly once, not eight times.

Deliberately NOT set: `retry_on_timeout`. Retrying a connect that just timed out
doubles the time the caller is held, for a failure mode -- an unreachable host --
that a retry does not fix. Fail fast and let the caller degrade honestly.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # pragma: no cover - typing only
    import redis as _redis_sync
    import redis.asyncio as _redis_async

#: How long to wait for the TCP/TLS connection itself. This is the number that
#: mattered on 2026-12-08: `from_url()` is lazy, so the block always lands on
#: the first COMMAND, where establishing the connection had no bound at all.
CONNECT_TIMEOUT_S = 1.0

#: How long to wait for a command on an ESTABLISHED connection. Larger than the
#: connect timeout because a reachable-but-busy server is worth waiting for a
#: moment longer than an unreachable one.
COMMAND_TIMEOUT_S = 2.0


def _timeout_kwargs(overrides: dict[str, Any]) -> dict[str, Any]:
    """Our defaults, with any caller override winning.

    A caller may legitimately want a different bound -- the health probe wants a
    tighter one -- but it must say so, rather than inheriting no bound at all.
    """
    kwargs: dict[str, Any] = {
        "socket_connect_timeout": CONNECT_TIMEOUT_S,
        "socket_timeout": COMMAND_TIMEOUT_S,
    }
    kwargs.update(overrides)
    return kwargs


def async_redis(url: str | None = None, **overrides: Any) -> _redis_async.Redis:
    """An async client, bounded. Close it when you are done with it.

    `redis` is imported lazily so modules that merely reference this helper
    still import cleanly without the package installed -- the convention
    `core/rate_limit.py` already follows.
    """
    import redis.asyncio as redis_async

    from src.core.config import get_settings

    overrides.setdefault("decode_responses", True)
    return redis_async.from_url(
        url or get_settings().REDIS_URL, **_timeout_kwargs(overrides)
    )


def sync_redis(url: str | None = None, **overrides: Any) -> _redis_sync.Redis:
    """The blocking twin, for the paths that are not async (the rate limiter and
    the action-item reminder sweep)."""
    import redis

    from src.core.config import get_settings

    overrides.setdefault("decode_responses", True)
    return redis.Redis.from_url(
        url or get_settings().REDIS_URL, **_timeout_kwargs(overrides)
    )
