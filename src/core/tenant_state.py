"""Live tenant and principal state, shared across every API instance.

THE PROBLEM THIS SOLVES
-----------------------
An access token is a 15-minute bearer assertion of `org`, `role`, `region` and
`rp`, minted once and never re-checked (`core/deps.py`). That is fine while a
deployment holds one tenant whose only "suspension" is switching the service
off. With two tenants it is not: suspending a customer for non-payment, or
during a security incident, cannot mean "they keep working for another quarter
of an hour on every instance".

LIF-04 requires status to be enforced on every path **within a documented
bound**. This module is that bound, and it is:

    A suspension takes effect on every instance within 10 seconds.
    A refresh is refused immediately.
    Nothing waits for the access token to expire.

Ten seconds is the in-process cache TTL below. It is a deliberate trade: a
Redis round-trip on every authenticated request would be correct and would also
put a network hop in front of all 334 routes. Ten seconds of staleness on an
event that happens a handful of times a year is the better side of that trade —
and it is written down here so nobody has to guess what it is.

WHY NOT LOAD THE ORG ROW PER REQUEST
------------------------------------
Considered and rejected. It makes every authenticated route database-dependent
in order to answer a question whose answer changes maybe twice a year, and it
would not be shared across instances any better than this is.

FAIL CLOSED, NOT OPEN
---------------------
`core/rate_limit.py` fails OPEN when Redis is unreachable, and that is right
for a denial-of-service control: an outage in the limiter must not lock
everyone out of the product. This module must not copy that reflex. If Redis is
unreachable here we fall back to reading `organizations.status` directly —
slower, authoritative, correct. What we never do is assume "active", because
that would turn a cache outage into a window where a suspended tenant is live
again.

IAM-06 (central, cross-instance revocation) rides the same mechanism: a user
who is deactivated, locked, or whose role changed gets a revoke key, so their
next request is refused rather than running on stale claims for 15 minutes.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from dataclasses import dataclass

import redis.asyncio as redis_async
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.access_policy import (
    OWN,
    AccessPolicy,
    deserialize,
    normalize_scope,
    serialize,
)
from src.core.logging import get_logger
from src.core.redis_client import async_redis

log = get_logger(__name__)

#: Set to the non-active status when an org leaves `active`; deleted on
#: reinstate. Presence means deny.
ORG_STATE_PREFIX = "pinacca:orgstate:"

#: Set when a user is deactivated, locked, or has claims that no longer match
#: their token (a role, region or partner-flag change). Presence means the
#: bearer must re-authenticate rather than continue on stale claims.
USER_REVOKE_PREFIX = "pinacca:userrevoke:"

#: The user's CURRENT approval status, cached. Unlike the revoke marker above
#: this is a STATE cache, not a denial marker: absence means "ask the
#: database", never "allowed". See `user_approval_reason` for why that
#: distinction is load-bearing here and not there.
USER_APPROVAL_PREFIX = "pinacca:userapproval:"

#: Backstop expiry on an approval-state key. Approve/reject rewrite the key
#: immediately, so this only bounds how long a status changed by a direct
#: database write can linger, and stops keys accumulating for every user ever
#: seen.
APPROVAL_TTL_SECONDS = 60 * 60

#: The user's CURRENT per-user data-access policy, cached. Same STATE-cache
#: semantics as the approval key above: absence means "ask the database", never
#: "unrestricted".
#:
#: This is deliberately NOT a token claim. `region` is one (`core/security.py`),
#: which is exactly why an administrator narrowing somebody's regions does
#: nothing until that person next signs in — the product would show a setting
#: that had visibly been saved and was not in force. Resolving it per request
#: costs one query per user per TTL and makes the change bite on the next call.
USER_ACCESS_PREFIX = "pinacca:useraccess:"

#: Backstop expiry on an access-policy key. The admin write path rewrites it
#: immediately, so this only bounds a policy changed by a direct database write.
ACCESS_TTL_SECONDS = 60 * 60

#: How long a state lookup is cached in-process. THIS IS THE LIF-04 BOUND.
#: Raising it widens the window in which a suspended tenant still transacts.
STATE_CACHE_TTL_SECONDS = 10

#: Revoke markers outlive the longest access token by a wide margin, so a
#: marker can never expire while a token minted before it is still valid.
REVOKE_TTL_SECONDS = 24 * 60 * 60


#: How long this process stops talking to Redis after a connection failure.
#:
#: `_read` deliberately does not cache a FAILURE, and that reasoning (below) is
#: right for one bad request. It is wrong for an outage. On 2026-12-08 Redis was
#: unreachable for thirty minutes and every request for the whole of it opened a
#: fresh blocking connect -- up to eight per request -- while holding a database
#: connection. The pool is 10 + 5; seventeen minutes in, all fifteen were held by
#: requests frozen on Redis and routes that never touch Redis began failing too.
#:
#: The latch is what stops that: after one failure the process goes straight to
#: the database fallback for a few seconds instead of re-attempting per request.
#: It is deliberately SHORTER than STATE_CACHE_TTL_SECONDS so recovery is quick
#: and the normal-path cache semantics still dominate -- a latch that outlived
#: the cache would make a blip look like an outage.
REDIS_DOWN_LATCH_SECONDS = 5

#: Hard ceiling on ONE Redis operation issued from this module.
#:
#: The shared factory already sets socket timeouts, and in normal operation the
#: socket is what fires -- it gives a better error. This is deliberately a
#: SECOND bound, because of where this code sits: `_read` runs on every
#: authenticated request while a database connection is held, so "how long can
#: this block" must be a property of this module rather than something it
#: inherits from a client somebody constructs correctly. On 2026-12-08 the
#: whole outage came down to one missing socket option; a guarantee that
#: depends on nobody ever forgetting it again is not a guarantee.
#:
#: Set just above the factory's command timeout so the socket normally wins the
#: race and reports the real cause.
REDIS_OP_BUDGET_S = 2.5


@dataclass(frozen=True)
class _CacheEntry:
    value: str | None
    fetched_at: float


_cache: dict[str, _CacheEntry] = {}

#: monotonic deadline until which Redis is presumed unreachable. Process-local
#: on purpose: the DB-backed breaker in `integrations/circuit_breaker.py` needs a
#: tenant, and at this point in the request the tenant is what we are resolving.
_redis_down_until: float = 0.0


def _redis_latched_down() -> bool:
    return time.monotonic() < _redis_down_until


def _latch_redis_down() -> None:
    global _redis_down_until
    _redis_down_until = time.monotonic() + REDIS_DOWN_LATCH_SECONDS


def _org_key(org_id: uuid.UUID | str) -> str:
    return f"{ORG_STATE_PREFIX}{org_id}"


def _user_key(user_id: uuid.UUID | str) -> str:
    return f"{USER_REVOKE_PREFIX}{user_id}"


def _user_approval_key(user_id: uuid.UUID | str) -> str:
    return f"{USER_APPROVAL_PREFIX}{user_id}"


def _user_access_key(user_id: uuid.UUID | str) -> str:
    return f"{USER_ACCESS_PREFIX}{user_id}"


async def _redis() -> redis_async.Redis:
    # Bounded via the shared factory (`core/redis_client`). Before that existed
    # this had no connect timeout, so an unreachable Redis did not fail here --
    # it simply held the request, and every request behind it.
    return async_redis()


def _cached(key: str) -> _CacheEntry | None:
    entry = _cache.get(key)
    if entry is None:
        return None
    if time.monotonic() - entry.fetched_at > STATE_CACHE_TTL_SECONDS:
        _cache.pop(key, None)
        return None
    return entry


def clear_cache() -> None:
    """Drop the in-process cache. For tests, and for a process that has just
    changed state and should not read its own stale entry.

    Also releases the Redis-unreachable latch. A test that injects a fault and
    then restores Redis must not inherit the previous test's latch, or it reads
    a healthy Redis as down for a few seconds and fails somewhere unrelated.
    """
    global _redis_down_until
    _cache.clear()
    _redis_down_until = 0.0


async def _read(key: str) -> tuple[str | None, bool]:
    """Return (value, authoritative). `authoritative` is False when Redis could
    not be reached, so the caller knows to fall back to the database."""
    entry = _cached(key)
    if entry is not None:
        return entry.value, True
    if _redis_latched_down():
        # A recent attempt failed. Do not queue up behind it -- answer
        # "not authoritative" immediately so the caller consults the database,
        # which is where the authoritative answer lives anyway.
        return None, False
    try:
        client = await _redis()
        try:
            value = await asyncio.wait_for(
                client.get(key), timeout=REDIS_OP_BUDGET_S
            )
        finally:
            await client.aclose()
    except Exception as exc:
        # Do NOT cache a failure against this KEY: caching it would extend a
        # transient outage into a guaranteed STATE_CACHE_TTL_SECONDS of
        # blindness for that one org or user.
        #
        # The latch is a different thing and is not in tension with that: it
        # records that the SERVER is unreachable, not that any particular key
        # is absent, and it is what keeps a thirty-minute outage from costing
        # one blocking connect per request. Reads stay correct either way --
        # both paths fall through to the database.
        _latch_redis_down()
        log.warning("tenant_state.redis_unavailable", key=key, error=str(exc))
        return None, False
    _cache[key] = _CacheEntry(value=value, fetched_at=time.monotonic())
    return value, True


async def org_denied_reason(
    org_id: uuid.UUID, session: AsyncSession | None = None
) -> str | None:
    """The reason this org may not transact, or None if it may.

    When Redis is unreachable and a session is available, reads
    `organizations.status` directly rather than assuming the org is fine.
    """
    from src.models.organization import ORG_STATUSES_ADMITTING_USERS, Organization

    value, authoritative = await _read(_org_key(org_id))
    if authoritative and value is not None:
        return None if value in ORG_STATUSES_ADMITTING_USERS else value

    # ABSENCE IS NOT AN ANSWER.
    #
    # This used to return `value` whenever Redis answered, so a MISSING key —
    # which is every org that has never been suspended, and every org that does
    # not exist — read as "no denial on file" and was allowed through. Two ways
    # that bites: a token naming an organization that was never real is served
    # (it needs our signing key, so it is depth rather than a hole), and an org
    # suspended by a direct database write stays live until something happens
    # to write the cache key.
    #
    # The cache now answers "what IS this org's state", not "is a denial
    # recorded". A miss consults the database and writes the answer back, so
    # the extra query happens once per org per TTL rather than per request —
    # and the session is already open, because 336 of 342 routes depend on it.
    if session is None:
        log.error("tenant_state.unresolvable", org_id=str(org_id))
        return "state_unavailable"

    status = (
        await session.execute(
            select(Organization.status).where(Organization.id == org_id)
        )
    ).scalar_one_or_none()
    if status is None:
        # No such organization. Deny — a signed token is not a true one.
        log.warning("tenant_state.unknown_org", org_id=str(org_id))
        return "unknown_org"

    # Best-effort write-back, guarded HERE rather than inside `set_org_state`.
    #
    # This is the line that turned the 2026-12-08 Redis outage into 500s. The
    # read above degrades correctly and the database query succeeds -- and then
    # this raised, straight out of `_resolve_actor`, so the fallback the whole
    # module is built around never actually completed. Its two siblings
    # (`set_user_approval_state`, `set_user_access_policy`) were already
    # wrapped; this one was not, and the asymmetry was not deliberate.
    #
    # The guard belongs at the call site, not in `set_org_state`, because that
    # function is also how an ADMINISTRATOR suspends a tenant. Populating a
    # cache may fail quietly -- the database already holds the truth. Being told
    # a suspension landed when it did not is a different kind of answer, and it
    # must keep raising.
    if not _redis_latched_down():
        try:
            await asyncio.wait_for(
                set_org_state(org_id, status), timeout=REDIS_OP_BUDGET_S
            )
        except Exception as exc:  # pragma: no cover - outage path
            _latch_redis_down()
            log.warning(
                "tenant_state.state_publish_failed", org_id=str(org_id), error=str(exc)
            )
    return None if status in ORG_STATUSES_ADMITTING_USERS else status


async def user_revoked_reason(user_id: uuid.UUID) -> str | None:
    """Why this principal's existing tokens are no longer good, or None.

    Unlike the org check there is no database fallback: the authoritative
    answer lives on the user row, which the caller has usually not loaded, and
    the failure mode of a missed revoke (a demoted user keeps elevated rights
    for <=15 minutes) is materially smaller than the failure mode of a missed
    suspension. A Redis outage therefore degrades this check rather than
    blocking every request in the product.
    """
    value, authoritative = await _read(_user_key(user_id))
    return value if authoritative else None


async def user_approval_reason(
    user_id: uuid.UUID,
    org_id: uuid.UUID,
    session: AsyncSession | None = None,
) -> str | None:
    """Why this principal may not reach business data yet, or None if they may.

    MODELLED ON `org_denied_reason`, DELIBERATELY NOT ON `user_revoked_reason`.

    That choice is the whole safety of this function, so it is written down.
    `user_revoked_reason` has no database fallback and returns None — allow —
    when Redis is unreachable. Its docstring reasons that through and is right
    to: a missed revoke costs at most fifteen minutes of stale privilege for
    somebody who was already a legitimate user.

    A missed approval check is not that. The principal on the other side of
    this one has never been granted anything, and since `sales_rep` reads
    org-wide (`services/base.py:82`), failing open here would hand a stranger
    the entire organization's pipeline, forecast and exports for as long as
    the outage lasts. So absence is not an answer: a cache miss consults the
    database and writes the answer back, costing one query per user per TTL
    rather than one per request.

    Returns the offending status (`pending` / `rejected` / `unknown_user` /
    `state_unavailable`) for the LOG. The caller must not echo it to the
    client beyond the fact of refusal — see IAM-14.
    """
    from src.models.user import ApprovalStatus, User

    value, authoritative = await _read(_user_approval_key(user_id))
    if authoritative and value is not None:
        return None if value == ApprovalStatus.APPROVED.value else value

    if session is None:
        # No way to resolve and no permission to guess.
        log.error("tenant_state.approval_unresolvable", user_id=str(user_id))
        return "state_unavailable"

    # Scoped to the organization the TOKEN names (Iron Rule 4, and the
    # tenancy lint rightly refuses an unscoped read of `users`). It is not
    # only hygiene: a token asserting a user id from one tenant and an org id
    # from another now finds no row and is refused as `unknown_user`, so this
    # check doubles as a consistency test on the claims themselves.
    status = (
        await session.execute(
            select(User.approval_status)
            .where(User.id == user_id)
            .where(User.org_id == org_id)
        )
    ).scalar_one_or_none()
    if status is None:
        # No such user IN THAT ORG. Deny — a signed token is not a true one.
        log.warning(
            "tenant_state.unknown_user", user_id=str(user_id), org_id=str(org_id)
        )
        return "unknown_user"

    await set_user_approval_state(user_id, status)
    return None if status == ApprovalStatus.APPROVED.value else status


async def set_org_state(org_id: uuid.UUID, status: str) -> None:
    """Publish a non-active org status. Takes effect everywhere within the
    documented bound."""
    client = await _redis()
    try:
        await client.set(_org_key(org_id), status)
    finally:
        await client.aclose()
    _cache.pop(_org_key(org_id), None)
    log.info("tenant_state.org_state_set", org_id=str(org_id), status=status)


async def clear_org_state(org_id: uuid.UUID) -> None:
    client = await _redis()
    try:
        await client.delete(_org_key(org_id))
    finally:
        await client.aclose()
    _cache.pop(_org_key(org_id), None)
    log.info("tenant_state.org_state_cleared", org_id=str(org_id))


async def revoke_user(user_id: uuid.UUID, reason: str) -> None:
    """Force this principal's next request to re-authenticate.

    Used for deactivation, locking, and any change to the claims baked into a
    live token (role, region, restricted-partner). The alternative — re-reading
    the user row on every request — costs a query on all 334 routes to catch an
    event that affects one person occasionally.
    """
    client = await _redis()
    try:
        await client.set(_user_key(user_id), reason, ex=REVOKE_TTL_SECONDS)
    finally:
        await client.aclose()
    _cache.pop(_user_key(user_id), None)
    log.info("tenant_state.user_revoked", user_id=str(user_id), reason=reason)


async def clear_user_revoke(user_id: uuid.UUID) -> None:
    client = await _redis()
    try:
        await client.delete(_user_key(user_id))
    finally:
        await client.aclose()
    _cache.pop(_user_key(user_id), None)


async def set_user_approval_state(user_id: uuid.UUID, status: str) -> None:
    """Publish this user's approval status so every instance sees it.

    Called on the read path (populating a miss) and by the approve/reject
    handlers, so a decision takes effect immediately rather than after the
    in-process TTL. Best-effort: if Redis is down the next read falls back to
    the database, which is the authoritative answer anyway.
    """
    # Skip entirely while Redis is known-unreachable: this publish is
    # best-effort, and paying a connect per request during an outage is the
    # exact cost the latch exists to remove from the read path.
    if not _redis_latched_down():
        try:
            client = await _redis()
            try:
                await asyncio.wait_for(
                    client.set(
                        _user_approval_key(user_id), status, ex=APPROVAL_TTL_SECONDS
                    ),
                    timeout=REDIS_OP_BUDGET_S,
                )
            finally:
                await client.aclose()
        except Exception as exc:  # pragma: no cover - outage path
            _latch_redis_down()
            log.warning(
                "tenant_state.approval_publish_failed",
                user_id=str(user_id),
                error=str(exc),
            )
    _cache.pop(_user_approval_key(user_id), None)


async def user_access_policy(
    user_id: uuid.UUID,
    org_id: uuid.UUID,
    session: AsyncSession | None = None,
) -> AccessPolicy | None:
    """This user's per-user data-access policy, or None if it cannot be read.

    SAME CONTRACT AS `user_approval_reason`, AND FOR THE SAME REASON.
    A cache miss consults the database and writes the answer back. Absence is
    not an answer here either: reading "no cache entry" as "unrestricted" would
    mean a Redis outage quietly widened every narrowed user to organisation-wide
    pipeline, forecast and exports for as long as it lasted — which is the
    precise thing an administrator used this feature to prevent.

    Returns None only when there is no session to fall back to, and the caller
    must refuse the request rather than substitute a default. There is no
    "probably fine" reading of an access policy nobody could load.

    WHY THIS IS NOT A TOKEN CLAIM. `region` is one, which is exactly why
    changing a user's region today does nothing until they sign in again. A
    setting an administrator has saved, and can see saved, must be in force. One
    query per user per TTL buys that.
    """
    from src.models.user import User, UserRegion

    raw, authoritative = await _read(_user_access_key(user_id))
    if authoritative:
        cached = deserialize(raw)
        if cached is not None:
            return cached

    if session is None:
        log.error("tenant_state.access_policy_unresolvable", user_id=str(user_id))
        return None

    # Both reads are org-scoped (Iron Rule 4, and the tenancy lint rightly
    # refuses an unscoped read of either table). As with the approval lookup,
    # that doubles as a consistency check on the token: a `sub` from one tenant
    # and an `org` from another finds no row.
    row = (
        await session.execute(
            select(User.data_scope, User.division)
            .where(User.id == user_id)
            .where(User.org_id == org_id)
        )
    ).first()
    scope = row[0] if row is not None else None
    division = row[1] if row is not None else None
    if scope is None:
        # No such user IN THAT ORG. The approval gate answers this case too and
        # refuses; return the restrictive policy rather than None so a caller
        # that reaches here out of order cannot read it as "unrestricted".
        log.warning(
            "tenant_state.access_policy_unknown_user",
            user_id=str(user_id),
            org_id=str(org_id),
        )
        return AccessPolicy(data_scope=OWN, region_ids=frozenset())

    region_rows = (
        await session.execute(
            select(UserRegion.region_id)
            .where(UserRegion.user_id == user_id)
            .where(UserRegion.org_id == org_id)
        )
    ).scalars().all()

    from src.core.division import normalize_division

    policy = AccessPolicy(
        data_scope=normalize_scope(scope),
        region_ids=frozenset(region_rows),
        division=normalize_division(division),
    )
    await set_user_access_policy(user_id, policy)
    return policy


async def set_user_access_policy(user_id: uuid.UUID, policy: AccessPolicy) -> None:
    """Publish this user's policy so every instance sees it.

    Called on the read path (populating a miss) and by the admin write path, so
    an administrator's change takes effect on the user's next request rather
    than after the in-process TTL. Best-effort: if Redis is down the next read
    falls back to the database, which is authoritative anyway.
    """
    if not _redis_latched_down():
        try:
            client = await _redis()
            try:
                await asyncio.wait_for(
                    client.set(
                        _user_access_key(user_id),
                        serialize(policy),
                        ex=ACCESS_TTL_SECONDS,
                    ),
                    timeout=REDIS_OP_BUDGET_S,
                )
            finally:
                await client.aclose()
        except Exception as exc:  # pragma: no cover - outage path
            _latch_redis_down()
            log.warning(
                "tenant_state.access_publish_failed",
                user_id=str(user_id),
                error=str(exc),
            )
    _cache.pop(_user_access_key(user_id), None)


async def clear_user_access_policy(user_id: uuid.UUID) -> None:
    """Drop the cached policy so the next read re-reads the database."""
    try:
        client = await _redis()
        try:
            await client.delete(_user_access_key(user_id))
        finally:
            await client.aclose()
    except Exception as exc:  # pragma: no cover - outage path
        log.warning(
            "tenant_state.access_clear_failed", user_id=str(user_id), error=str(exc)
        )
    _cache.pop(_user_access_key(user_id), None)


async def clear_user_approval_state(user_id: uuid.UUID) -> None:
    """Drop the cached status so the next read re-reads the database."""
    try:
        client = await _redis()
        try:
            await client.delete(_user_approval_key(user_id))
        finally:
            await client.aclose()
    except Exception as exc:  # pragma: no cover - outage path
        log.warning(
            "tenant_state.approval_clear_failed", user_id=str(user_id), error=str(exc)
        )
    _cache.pop(_user_approval_key(user_id), None)


# ── Which divisions an organisation has (migration 0112) ──────────────────────────

#: Cache key for an org's enabled divisions, e.g. "services,staffing".
ORG_DIVISIONS_PREFIX = "pinacca:orgdivisions:"


def _org_divisions_key(org_id: uuid.UUID | str) -> str:
    return f"{ORG_DIVISIONS_PREFIX}{org_id}"


async def org_divisions(org_id: uuid.UUID, session: AsyncSession | None = None) -> frozenset[str]:
    """The divisions this org has enabled (`organizations.enabled_divisions`).

    Same discipline as `org_denied_reason`: the cache
    answers "what IS this org's set", a miss reads the database and writes the
    answer back, and Redis being down falls back to the database rather than
    guessing. With neither, the answer is EMPTY — the caller refuses — never
    "both", which would re-open the StaffMind an administrator turned off.
    """
    from src.core.division import enabled_divisions
    from src.models.organization import Organization

    value, authoritative = await _read(_org_divisions_key(org_id))
    if authoritative and value:
        return enabled_divisions(value.split(","))
    if session is None:
        log.error("tenant_state.org_divisions_unresolvable", org_id=str(org_id))
        return frozenset()
    stored = (
        await session.execute(
            select(Organization.enabled_divisions).where(Organization.id == org_id)
        )
    ).scalar_one_or_none()
    divisions = enabled_divisions(stored)
    if authoritative and divisions:
        await set_org_divisions(org_id, divisions)
    return divisions


async def set_org_divisions(org_id: uuid.UUID, divisions) -> None:
    """Publish an org's enabled divisions; in force on the next request."""
    try:
        client = await _redis()
        try:
            await client.set(_org_divisions_key(org_id), ",".join(sorted(divisions)))
        finally:
            await client.aclose()
    except Exception as exc:  # pragma: no cover - outage path
        log.warning("tenant_state.org_divisions_set_failed", org_id=str(org_id), error=str(exc))
    _cache.pop(_org_divisions_key(org_id), None)
