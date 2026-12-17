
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

ORG_STATE_PREFIX = "pinacca:orgstate:"

USER_REVOKE_PREFIX = "pinacca:userrevoke:"

USER_APPROVAL_PREFIX = "pinacca:userapproval:"

APPROVAL_TTL_SECONDS = 60 * 60

USER_ACCESS_PREFIX = "pinacca:useraccess:"

ACCESS_TTL_SECONDS = 60 * 60

STATE_CACHE_TTL_SECONDS = 10

REVOKE_TTL_SECONDS = 24 * 60 * 60


REDIS_DOWN_LATCH_SECONDS = 5

REDIS_OP_BUDGET_S = 2.5


@dataclass(frozen=True)
class _CacheEntry:
    value: str | None
    fetched_at: float


_cache: dict[str, _CacheEntry] = {}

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
    global _redis_down_until
    _cache.clear()
    _redis_down_until = 0.0


async def _read(key: str) -> tuple[str | None, bool]:
    entry = _cached(key)
    if entry is not None:
        return entry.value, True
    if _redis_latched_down():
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
        _latch_redis_down()
        log.warning("tenant_state.redis_unavailable", key=key, error=str(exc))
        return None, False
    _cache[key] = _CacheEntry(value=value, fetched_at=time.monotonic())
    return value, True


async def org_denied_reason(
    org_id: uuid.UUID, session: AsyncSession | None = None
) -> str | None:
    from src.models.organization import ORG_STATUSES_ADMITTING_USERS, Organization

    value, authoritative = await _read(_org_key(org_id))
    if authoritative and value is not None:
        return None if value in ORG_STATUSES_ADMITTING_USERS else value

    if session is None:
        log.error("tenant_state.unresolvable", org_id=str(org_id))
        return "state_unavailable"

    status = (
        await session.execute(
            select(Organization.status).where(Organization.id == org_id)
        )
    ).scalar_one_or_none()
    if status is None:
        log.warning("tenant_state.unknown_org", org_id=str(org_id))
        return "unknown_org"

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
    value, authoritative = await _read(_user_key(user_id))
    return value if authoritative else None


async def user_approval_reason(
    user_id: uuid.UUID,
    org_id: uuid.UUID,
    session: AsyncSession | None = None,
) -> str | None:
    from src.models.user import ApprovalStatus, User

    value, authoritative = await _read(_user_approval_key(user_id))
    if authoritative and value is not None:
        return None if value == ApprovalStatus.APPROVED.value else value

    if session is None:
        log.error("tenant_state.approval_unresolvable", user_id=str(user_id))
        return "state_unavailable"

    status = (
        await session.execute(
            select(User.approval_status)
            .where(User.id == user_id)
            .where(User.org_id == org_id)
        )
    ).scalar_one_or_none()
    if status is None:
        log.warning(
            "tenant_state.unknown_user", user_id=str(user_id), org_id=str(org_id)
        )
        return "unknown_user"

    await set_user_approval_state(user_id, status)
    return None if status == ApprovalStatus.APPROVED.value else status


async def set_org_state(org_id: uuid.UUID, status: str) -> None:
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
    from src.models.user import User, UserRegion

    raw, authoritative = await _read(_user_access_key(user_id))
    if authoritative:
        cached = deserialize(raw)
        if cached is not None:
            return cached

    if session is None:
        log.error("tenant_state.access_policy_unresolvable", user_id=str(user_id))
        return None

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


ORG_DIVISIONS_PREFIX = "pinacca:orgdivisions:"


def _org_divisions_key(org_id: uuid.UUID | str) -> str:
    return f"{ORG_DIVISIONS_PREFIX}{org_id}"


async def org_divisions(org_id: uuid.UUID, session: AsyncSession | None = None) -> frozenset[str]:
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
    try:
        client = await _redis()
        try:
            await client.set(_org_divisions_key(org_id), ",".join(sorted(divisions)))
        finally:
            await client.aclose()
    except Exception as exc:  # pragma: no cover - outage path
        log.warning("tenant_state.org_divisions_set_failed", org_id=str(org_id), error=str(exc))
    _cache.pop(_org_divisions_key(org_id), None)
