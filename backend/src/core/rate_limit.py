
from __future__ import annotations

from fastapi import Request

from src.core.deps import CurrentActor
from src.core.exceptions import RateLimited
from src.core.logging import get_logger

log = get_logger(__name__)


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _consume(bucket: str, identity: str, *, limit: int, window_seconds: int) -> None:
    try:
        from src.core.config import get_settings
        from src.core.redis_client import sync_redis

        url = getattr(get_settings(), "REDIS_URL", None)
        if not url:
            return
        client = sync_redis(url)
        key = f"rl:{bucket}:{identity}"
        count = client.incr(key)
        if count == 1:
            client.expire(key, window_seconds)
        if count > limit:
            raise RateLimited(
                "Too many attempts. Please wait a minute and try again."
            )
    except RateLimited:
        raise
    except Exception as exc:
        log.warning("rate_limit.degraded", bucket=bucket, error=str(exc))


def rate_limit(bucket: str, *, limit: int, window_seconds: int = 60):

    async def _dependency(request: Request) -> None:
        _consume(bucket, _client_ip(request),
                 limit=limit, window_seconds=window_seconds)

    return _dependency


def rate_limit_per_actor(bucket: str, *, limit: int, window_seconds: int = 60):

    async def _dependency(actor: CurrentActor) -> None:
        _consume(bucket, f"{actor.org_id}:{actor.user_id}",
                 limit=limit, window_seconds=window_seconds)

    return _dependency
