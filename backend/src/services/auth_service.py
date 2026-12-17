
from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import timedelta

import redis.asyncio as redis_async
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.config import get_settings
from src.core.exceptions import DegradedMode, SageError, Unauthorized
from src.core.logging import get_logger
from src.core.redis_client import async_redis
from src.core.security import (
    encode_access_token,
    generate_refresh_token,
    hash_refresh_token,
)
from src.core.tenant_state import org_denied_reason
from src.integrations.entra_id import EntraUserClaims
from src.models.audit_log import AuditLog
from src.models.organization import Organization
from src.models.region import Region
from src.models.user import ApprovalStatus, User, UserRole
from src.services.org_provisioning_service import ensure_default_regions

log = get_logger(__name__)


REFRESH_KEY_PREFIX = "pinacca:refresh:"
REFRESH_TOKEN_INDEX_PREFIX = "pinacca:rti:"
SSO_STATE_KEY_PREFIX = "pinacca:sso_state:"
SSO_STATE_TTL_SECONDS = 300
REFRESH_GRACE_PREFIX = "pinacca:rtg:"
REFRESH_GRACE_TTL_SECONDS = 15


def membership_is_eligible(user: User | None) -> tuple[bool, str | None]:
    if user is None:
        return False, "no_such_user"
    if user.is_deleted:
        return False, "deleted"
    if not user.is_active:
        return False, "inactive"
    if user.is_locked:
        return False, "locked"
    if user.approval_status == ApprovalStatus.REJECTED.value:
        return False, f"approval_{user.approval_status}"
    return True, None


def _refresh_key(user_id: uuid.UUID, token_hash: str) -> str:
    return f"{REFRESH_KEY_PREFIX}{user_id}:{token_hash}"


def _refresh_index_key(token_hash: str) -> str:
    return f"{REFRESH_TOKEN_INDEX_PREFIX}{token_hash}"


def _refresh_grace_key(token_hash: str) -> str:
    return f"{REFRESH_GRACE_PREFIX}{token_hash}"


def _sso_state_key(state: str) -> str:
    return f"{SSO_STATE_KEY_PREFIX}{state}"


async def _redis() -> redis_async.Redis:
    return async_redis()


@asynccontextmanager
async def _redis_or_degraded(event: str) -> AsyncIterator[redis_async.Redis]:
    try:
        client = await _redis()
    except Exception as exc:
        log.error(event, error=str(exc), phase="connect")
        raise DegradedMode(
            "Sign-in is temporarily unavailable. Please try again shortly.",
            details={"integration": "redis"},
        ) from exc
    try:
        yield client
    except SageError:
        raise
    except Exception as exc:
        log.error(event, error=str(exc), phase="command")
        raise DegradedMode(
            "Sign-in is temporarily unavailable. Please try again shortly.",
            details={"integration": "redis"},
        ) from exc
    finally:
        await client.aclose()


async def bind_sso_state(
    state: str, *, org_id: uuid.UUID | None = None, nonce: str = ""
) -> None:
    payload = json.dumps({"org_id": str(org_id) if org_id else "", "nonce": nonce})
    async with _redis_or_degraded("sso.state_bind_failed") as redis_client:
        await redis_client.setex(_sso_state_key(state), SSO_STATE_TTL_SECONDS, payload)


async def entra_config_for_org(session, org_id: uuid.UUID):
    from src.integrations.entra_id import OrgEntraConfig
    from src.services.integration_config_service import resolve_for_org

    resolved = await resolve_for_org(session, org_id, "entra_sso")
    return OrgEntraConfig(
        tenant_id=str(resolved.config.get("tenant_id") or ""),
        client_id=str(resolved.config.get("client_id") or ""),
        client_secret=resolved.secret("client_secret"),
        redirect_uri=get_settings().ENTRA_REDIRECT_URI,
    )


async def consume_sso_state(state: str) -> dict | None:
    async with _redis_or_degraded("sso.state_consume_failed") as redis_client:
        async with redis_client.pipeline(transaction=True) as pipe:
            pipe.get(_sso_state_key(state))
            pipe.delete(_sso_state_key(state))
            raw, _deleted = await pipe.execute()

    if raw is None:
        return None
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return {"org_id": "", "nonce": ""}


def _mask(email: str | None) -> str:
    if not email or "@" not in email:
        return "<none>"
    local, _, domain = email.partition("@")
    return f"{local[:2]}***@{domain}"


async def _resolve_sso_org(session, claims) -> Organization | None:
    from src.services.tenant_resolution import resolve_org_by_email_domain

    return await resolve_org_by_email_domain(session, claims.email or "")


async def jit_provision_or_get(
    session: AsyncSession, claims: EntraUserClaims, *, org: Organization | None = None
) -> User:
    org = org or await _resolve_sso_org(session, claims)
    if org is None:
        log.info("auth.sso_org_unresolved", email=_mask(claims.email))
        raise Unauthorized("We couldn't sign you in. Contact your administrator.")

    if claims.entra_object_id:
        existing = (
            await session.execute(
                select(User)
                .where(User.org_id == org.id)
                .where(User.entra_object_id == claims.entra_object_id)
            )
        ).scalar_one_or_none()
        if existing is not None:
            return existing

    email_norm = (claims.email or "").strip().lower()
    if email_norm:
        email_stmt = select(User).where(
            User.org_id == org.id, func.lower(User.email) == email_norm
        )
        local_match = (await session.execute(email_stmt)).scalar_one_or_none()
        if local_match is not None:
            if local_match.entra_object_id is not None:
                raise Unauthorized(
                    "This email is already linked to a different sign-in "
                    "identity. Contact an administrator."
                )
            local_match.entra_object_id = claims.entra_object_id
            session.add(
                AuditLog(
                    org_id=org.id,
                    user_id=None,
                    action="auth.sso_identity_linked",
                    entity_type="users",
                    entity_id=local_match.id,
                    context={
                        "entra_object_id": claims.entra_object_id,
                        "email": local_match.email,
                    },
                )
            )
            await session.flush()
            return local_match

    await ensure_default_regions(session, org.id)

    region_code = claims.region_code or "US"
    region_stmt = (
        select(Region)
        .where(Region.org_id == org.id)
        .where(Region.code == region_code)
    )
    region = (await session.execute(region_stmt)).scalar_one_or_none()
    if region is None:
        region = (
            await session.execute(
                select(Region).where(Region.org_id == org.id).limit(1)
            )
        ).scalar_one_or_none()
    if region is None:
        raise Unauthorized("No regions seeded yet. Run `make seed-dev`.")

    role = (
        UserRole.RESTRICTED_PARTNER if claims.is_restricted_partner else UserRole.SALES_REP
    )
    user = User(
        org_id=org.id,
        email=email_norm or f"user+{claims.entra_object_id}@pinacca.com",
        entra_object_id=claims.entra_object_id,
        first_name=claims.first_name or "Dev",
        last_name=claims.last_name or "User",
        role=role,
        region_id=region.id,
        is_restricted_partner=claims.is_restricted_partner,
        approval_status=ApprovalStatus.PENDING.value,
    )
    session.add(user)
    session.add(
        AuditLog(
            org_id=org.id,
            user_id=None,
            action="auth.user_provisioned",
            entity_type="users",
            entity_id=user.id,
            context={
                "entra_object_id": claims.entra_object_id,
                "email": user.email,
                "approval_status": ApprovalStatus.PENDING.value,
            },
        )
    )
    await session.flush()
    await _notify_admins_of_pending_user(session, org.id, user)
    return user


async def _notify_admins_of_pending_user(
    session: AsyncSession, org_id: uuid.UUID, user: User
) -> None:
    from src.models.user import UserRole
    from src.services.base import ActorContext
    from src.services.notification_service import (
        NotificationChannel,
        NotificationService,
    )

    try:
        admins = (
            await session.execute(
                select(User)
                .where(User.org_id == org_id)
                .where(User.is_active.is_(True))
                .where(User.is_deleted.is_(False))
                .where(
                    User.role.in_(
                        [UserRole.ORG_ADMIN.value, UserRole.SUPER_ADMIN.value]
                    )
                )
            )
        ).scalars().all()
        if not admins:
            log.warning("auth.pending_user_no_admin_to_notify", org_id=str(org_id))
            return

        actor = ActorContext(
            org_id=org_id,
            user_id=admins[0].id,
            role=admins[0].role.value if hasattr(admins[0].role, "value") else str(admins[0].role),
            region_id=admins[0].region_id,
            is_restricted_partner=False,
        )
        svc = NotificationService(session, actor)
        for admin in admins:
            await svc.enqueue(
                recipient_user_id=admin.id,
                channel=NotificationChannel.IN_APP,
                title="A new user needs a role",
                body=(
                    f"{user.full_name} ({user.email}) signed in for the first "
                    "time and has no role yet, so they cannot see anything. "
                    "Approve them in Settings → Users → Pending Approvals and "
                    "assign the role they should have."
                ),
                linked_entity_type="users",
                linked_entity_id=user.id,
            )
        await session.flush()
    except Exception as exc:
        log.warning(
            "auth.pending_user_notify_failed",
            org_id=str(org_id),
            user_id=str(user.id),
            error=str(exc),
        )


async def issue_tokens(user: User) -> tuple[str, str]:
    settings = get_settings()
    access, _exp = encode_access_token(
        user_id=user.id,
        org_id=user.org_id,
        role=user.role.value,
        region_id=user.region_id,
        is_restricted_partner=user.is_restricted_partner,
    )
    refresh_raw = generate_refresh_token()
    refresh_hash = hash_refresh_token(refresh_raw)
    ttl = timedelta(days=settings.JWT_REFRESH_TOKEN_DAYS)
    async with _redis_or_degraded("auth.issue_tokens_redis_unavailable") as redis_client:
        ttl_s = int(ttl.total_seconds())
        await redis_client.setex(
            _refresh_key(user.id, refresh_hash), ttl_s, "1",
        )
        await redis_client.setex(
            _refresh_index_key(refresh_hash), ttl_s, str(user.id),
        )
    return access, refresh_raw


async def refresh_tokens(
    session: AsyncSession, refresh_raw: str
) -> tuple[str, str, uuid.UUID]:
    refresh_hash = hash_refresh_token(refresh_raw)
    redis_client = await _redis()
    try:
        grace_key = _refresh_grace_key(refresh_hash)
        user_id_raw = await redis_client.get(_refresh_index_key(refresh_hash))
        if user_id_raw is None:
            grace_raw = await redis_client.get(grace_key)
            if grace_raw is None:
                log.warning("auth.refresh_token_unknown", hash_prefix=refresh_hash[:8])
                raise Unauthorized("Refresh token invalid or expired.")
            try:
                user_id = uuid.UUID(grace_raw)
            except ValueError as e:
                raise Unauthorized("Refresh token state corrupted.") from e
            log.info("auth.refresh_concurrent_grace", user_id=str(user_id))
        else:
            try:
                user_id = uuid.UUID(user_id_raw)
            except ValueError as e:
                raise Unauthorized("Refresh token state corrupted.") from e

            deleted = await redis_client.delete(
                _refresh_key(user_id, refresh_hash),
                _refresh_index_key(refresh_hash),
            )
            if deleted < 2:
                if await redis_client.get(grace_key) is not None:
                    log.info("auth.refresh_concurrent_grace", user_id=str(user_id))
                else:
                    log.warning("auth.refresh_token_reuse", user_id=str(user_id))
                    await _revoke_all_sessions(user_id)
                    raise Unauthorized(
                        "Refresh token invalid or reused; all sessions revoked."
                    )
            else:
                await redis_client.setex(
                    grace_key, REFRESH_GRACE_TTL_SECONDS, str(user_id)
                )
    except SageError:
        raise
    except Exception as exc:
        log.error("auth.refresh_redis_unavailable", error=str(exc))
        raise DegradedMode(
            "Sign-in is temporarily unavailable. Please try again shortly.",
            details={"integration": "redis"},
        ) from exc
    finally:
        await redis_client.aclose()

    user = await session.get(User, user_id)
    eligible, reason = membership_is_eligible(user)
    if not eligible:
        log.info("auth.refresh_refused", user_id=str(user_id), reason=reason)
        raise Unauthorized("User no longer eligible.")

    denied = await org_denied_reason(user.org_id, session)
    if denied is not None:
        log.info(
            "auth.refresh_refused",
            user_id=str(user_id),
            org_id=str(user.org_id),
            reason=f"org_{denied}",
        )
        raise Unauthorized("User no longer eligible.")

    access, refresh = await issue_tokens(user)
    return access, refresh, user.id


async def revoke_refresh_token(user_id: uuid.UUID, refresh_raw: str) -> None:
    refresh_hash = hash_refresh_token(refresh_raw)
    async with _redis_or_degraded("auth.revoke_redis_unavailable") as redis_client:
        await redis_client.delete(
            _refresh_key(user_id, refresh_hash),
            _refresh_index_key(refresh_hash),
        )


async def _revoke_all_sessions(user_id: uuid.UUID) -> None:
    async with _redis_or_degraded("auth.revoke_all_redis_unavailable") as redis_client:
        pattern = f"{REFRESH_KEY_PREFIX}{user_id}:*"
        async for key in redis_client.scan_iter(pattern):
            try:
                token_hash = key.split(":")[-1]
                await redis_client.delete(_refresh_index_key(token_hash))
            except Exception:
                pass
            await redis_client.delete(key)
