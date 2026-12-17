
from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # pragma: no cover - typing only
    import redis as _redis_sync
    import redis.asyncio as _redis_async

CONNECT_TIMEOUT_S = 1.0

COMMAND_TIMEOUT_S = 2.0


def _timeout_kwargs(overrides: dict[str, Any]) -> dict[str, Any]:
    kwargs: dict[str, Any] = {
        "socket_connect_timeout": CONNECT_TIMEOUT_S,
        "socket_timeout": COMMAND_TIMEOUT_S,
    }
    kwargs.update(overrides)
    return kwargs


def async_redis(url: str | None = None, **overrides: Any) -> _redis_async.Redis:
    import redis.asyncio as redis_async

    from src.core.config import get_settings

    overrides.setdefault("decode_responses", True)
    return redis_async.from_url(
        url or get_settings().REDIS_URL, **_timeout_kwargs(overrides)
    )


def sync_redis(url: str | None = None, **overrides: Any) -> _redis_sync.Redis:
    import redis

    from src.core.config import get_settings

    overrides.setdefault("decode_responses", True)
    return redis.Redis.from_url(
        url or get_settings().REDIS_URL, **_timeout_kwargs(overrides)
    )
