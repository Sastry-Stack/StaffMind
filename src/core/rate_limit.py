"""Fixed-window rate limiting (CTO-REVIEW-V1 H-9, and H-8 for the tenant key).

The four anonymous auth endpoints each run bcrypt cost-12 — unbounded,
that is a trivial CPU-exhaustion vector and a free credential-stuffing
lane. This limiter is deliberately small: Redis INCR + EXPIRE per
(identity, bucket) window.

TWO IDENTITIES, AND THE REASON THERE ARE TWO (H-8)
--------------------------------------------------
`rate_limit` keys on the client IP. That is right for an ANONYMOUS endpoint,
where there is no other identity to key on, and it is deliberate that
`X-Forwarded-For` is ignored: trusting a spoofable header would let an attacker
rotate identities per request.

But the same key on an AUTHENTICATED endpoint is a cross-tenant availability
bug. Behind a reverse proxy — which is how this is deployed — every request
presents the ingress's address, so `rl:<bucket>:<ingress-ip>` is ONE bucket
shared by every tenant. `revenue-briefing-refresh` allows 6 per minute: one
customer clicking refresh six times would lock out every other customer, and
nothing in the response would explain why.

So authenticated routes use `rate_limit_per_actor`, keyed on
`(org_id, user_id)`. That needs no trusted header, because the identity comes
from the signed token the request already carries. One tenant exhausting their
budget now affects exactly that tenant.

Degradation policy: rate limiting is defense-in-depth, not the auth gate
itself — when Redis is unreachable the limiter FAILS OPEN with a warning
log (an outage must not lock every user out of sign-in). The `RateLimited`
exception (429) finally has a caller.
"""

from __future__ import annotations

from fastapi import Request

from src.core.deps import CurrentActor
from src.core.exceptions import RateLimited
from src.core.logging import get_logger

log = get_logger(__name__)


def _client_ip(request: Request) -> str:
    # Direct peer address. X-Forwarded-For is spoofable unless a trusted
    # proxy rewrites it — trusting it here would let an attacker rotate
    # identities per request (the review's "rate-limit IP trust" trap).
    return request.client.host if request.client else "unknown"


def _consume(bucket: str, identity: str, *, limit: int, window_seconds: int) -> None:
    """Count one request against `(bucket, identity)`. Shared by both factories
    so the counting, the window and the fail-open policy exist once."""
    try:
        from src.core.config import get_settings
        from src.core.redis_client import sync_redis

        url = getattr(get_settings(), "REDIS_URL", None)
        if not url:
            return
        # Bounded by the shared factory. This path already fails OPEN on error
        # (see below), but without a timeout it could not fail at all — it just
        # held the caller, and the caller is an unauthenticated login attempt.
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
    except Exception as exc:  # — fail open, loudly
        log.warning("rate_limit.degraded", bucket=bucket, error=str(exc))


def rate_limit(bucket: str, *, limit: int, window_seconds: int = 60):
    """At most `limit` requests per `window_seconds` per CLIENT IP.

    For ANONYMOUS endpoints. On an authenticated route this shares one bucket
    across every tenant behind the ingress — use `rate_limit_per_actor` there.
    """

    async def _dependency(request: Request) -> None:
        _consume(bucket, _client_ip(request),
                 limit=limit, window_seconds=window_seconds)

    return _dependency


def rate_limit_per_actor(bucket: str, *, limit: int, window_seconds: int = 60):
    """At most `limit` requests per `window_seconds` per (ORG, USER).

    NOTE ON THE `CurrentActor` IMPORT, WHICH MUST STAY AT MODULE SCOPE.
    It was briefly inside this factory, to avoid importing the auth layer
    early. That silently broke every route using this limiter: with
    `from __future__ import annotations`, `actor: CurrentActor` is stored as
    the STRING "CurrentActor", and FastAPI resolves it with `get_type_hints`
    against this MODULE's globals — not the factory's locals. Resolution
    failed, FastAPI fell back to treating `actor` as a query parameter, and
    all eight export routes answered 422 "Field required: actor".

    Nothing caught it: the export tests call the router functions directly, so
    dependency injection never ran. There is no import cycle to avoid —
    `src.core.deps` does not import this module.

    For AUTHENTICATED endpoints. The identity comes from the signed token, so
    no trusted-proxy configuration is involved and no header is believed.

    Note this resolves the actor, so an unauthenticated caller gets 401 from
    the auth dependency before any counting happens — which is the right order:
    an anonymous request to an authenticated route is not a rate-limit concern.
    """

    async def _dependency(actor: CurrentActor) -> None:
        _consume(bucket, f"{actor.org_id}:{actor.user_id}",
                 limit=limit, window_seconds=window_seconds)

    return _dependency
