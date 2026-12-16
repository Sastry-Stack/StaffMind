"""Auth service — JIT-provision Entra user, issue JWT, refresh, logout.

Spec: §05.01, §09.09. Refresh-token hash in Redis; reuse triggers revoke.
"""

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


REFRESH_KEY_PREFIX = "pinacca:refresh:"          # pinacca:refresh:{user_id}:{token_hash} → "1"
REFRESH_TOKEN_INDEX_PREFIX = "pinacca:rti:"       # pinacca:rti:{token_hash} → user_id (for cookie lookup)
SSO_STATE_KEY_PREFIX = "pinacca:sso_state:"       # pinacca:sso_state:{state} → "1", single-use
SSO_STATE_TTL_SECONDS = 300                      # 5 minutes — enough for an interactive Entra login
REFRESH_GRACE_PREFIX = "pinacca:rtg:"             # pinacca:rtg:{token_hash} → user_id, just-rotated marker
#: How long a just-rotated refresh hash is still accepted as a CONCURRENT
#: sibling rather than a replay. The race it exists for is milliseconds wide
#: (two tabs hitting the same 15-minute expiry); 15s is a wide margin for a
#: slow or cold-starting API and still far too short to be a useful window for
#: a stolen token. OAuth 2.0 Security BCP §4.13.2 — do not raise this to
#: minutes to paper over some other problem.
REFRESH_GRACE_TTL_SECONDS = 15


def membership_is_eligible(user: User | None) -> tuple[bool, str | None]:
    """May this principal hold a session? One predicate, used by every path.

    The four flags below ARE the membership record (TEN-03). There is no fifth
    flag to add (rule 12) — what was missing is that the three issuance paths
    each spelled the check differently, and `refresh_tokens` omitted
    `approval_status` entirely. The consequence: an administrator who rejected
    a pending self-registration did not stop that person's already-issued
    refresh chain, so the rejection was advisory for as long as they kept
    refreshing.

    Returns (eligible, reason). The reason is for the LOG, never for the
    caller — see IAM-14; distinguishing "disabled" from "not approved" in a
    response tells an attacker which accounts exist and in what state.
    """
    if user is None:
        return False, "no_such_user"
    if user.is_deleted:
        return False, "deleted"
    if not user.is_active:
        return False, "inactive"
    if user.is_locked:
        return False, "locked"
    # REJECTED still cannot hold a session. That is the fix this docstring
    # describes and it stays: an administrator's rejection must end the
    # refresh chain, not merely advise against it.
    #
    # PENDING, by contrast, now MAY hold one — and that is a deliberate
    # narrowing, not an oversight. A directory identity that has never been
    # approved needs somewhere to be told so; refusing the token leaves them
    # at a sign-in screen with an error and no next step. They get a session
    # that reaches NOTHING: `deps.get_current_actor` refuses every business
    # route for an unapproved actor, on every request.
    #
    # The refusal therefore MOVES from token-issue to per-request, which is
    # strictly more coverage than it had here — it is re-checked on every
    # call rather than once, so an approval takes effect without re-login and
    # a later rejection bites immediately instead of at expiry.
    #
    # Self-registered users are unaffected: `/auth/register` also sets
    # `is_active=False`, so they are still refused two checks above and still
    # meet the "awaiting administrator approval" message at sign-in.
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
    # Bounded via the shared factory (`core/redis_client`) — an unbounded
    # connect here is what turned the 2026-12-08 network blip into a 30-minute
    # outage. Every Redis caller in the process shares those timeouts.
    return async_redis()


@asynccontextmanager
async def _redis_or_degraded(event: str) -> AsyncIterator[redis_async.Redis]:
    """A bounded Redis client whose failure is STATED, not answered around.

    `bind_sso_state` and `consume_sso_state` already did this by hand, for a
    reason worth repeating: a session store that cannot be reached has not told
    us the user's token is bad. It has told us nothing. Reporting "nothing" as
    `Unauthorized` signs the user out over an infrastructure fault and blames
    them for it — which is exactly what happened on 2026-12-08, when a raw
    `TimeoutError` escaped `refresh_tokens` and reached the browser as a 500.

    A real refusal still travels unchanged: `SageError` passes straight through,
    so a genuinely invalid or expired token is still `Unauthorized`. Only a
    TRANSPORT failure becomes `DegradedMode` — a typed 503 the client already
    treats as session-preserving (`frontend/src/lib/api/client.ts`).
    """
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
    """Bind an OIDC `state` token to this backend for one sign-in attempt
    (CSRF protection, RFC 6749 §10.12). `sso_callback` must find and consume
    this key or the request is rejected. Best-effort: a Redis outage here
    just means the callback will also fail to find the key and reject on
    its own — the same fail-closed outcome as a real forged/expired state,
    so there is nothing extra to guard on the bind side.

    IT NOW CARRIES THE ORGANIZATION, AND THAT IS THE LOAD-BEARING PART.

    With per-org Entra app registrations the callback has to exchange the
    code against the SAME organization's client secret that started the
    flow — and the callback receives only `code` and `state` from Microsoft.
    So the org has to travel, and this is the only channel between the two
    halves that an attacker cannot write to: the value is set by our own
    `/sso/start` after resolving the email domain, lives in our Redis, and is
    single-use.

    The alternative — putting the org in the redirect URI or a cookie — would
    let the caller choose which tenant's credentials we use, which is the
    whole of finding C-1 moved into the auth flow.

    `nonce` is bound here and compared against the `nonce` claim of the ID
    token in the callback, which is what stops a token minted for a different
    sign-in attempt being replayed into this one.

    IT RAISES RATHER THAN SHRUGGING. This used to log a warning and return,
    so `/sso/start` handed back a Microsoft authorize URL even when nothing
    had been stored — the sign-in then failed at the callback, several steps
    and one identity provider later, saying the user's session had expired.
    It had not. Nothing had ever been written.

    A state that cannot be stored cannot be checked, and an authorize URL
    that cannot complete is worse than a refusal, because it spends the
    user's time before failing and then blames them for it.
    """
    payload = json.dumps({"org_id": str(org_id) if org_id else "", "nonce": nonce})
    async with _redis_or_degraded("sso.state_bind_failed") as redis_client:
        await redis_client.setex(_sso_state_key(state), SSO_STATE_TTL_SECONDS, payload)


async def entra_config_for_org(session, org_id: uuid.UUID):
    """This organization's Entra app registration, however it is supplied.

    One lookup for the whole SSO flow, so `/sso/start` and `/sso/callback`
    cannot drift onto different credentials — the callback MUST exchange the
    code against the same client secret that issued it, and a second,
    separately-written resolution is how that stops being true.

    The redirect URI is deliberately NOT one of the per-org fields. It is this
    deployment's own callback, identical for every tenant; letting a tenant
    supply it would put an open redirect in the middle of an auth flow.

    Raises `IntegrationNotConfigured` when this org has no usable credentials.
    Callers must translate that into the same refusal every other SSO failure
    produces — never into a fallback.
    """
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
    """Verify + invalidate a state token issued by `bind_sso_state`.

    Single-use — a state completes the callback exactly once. Returns the
    bound payload (`org_id`, `nonce`), or **None** when the key genuinely is
    not there (expired, already consumed, never issued). A Redis FAULT
    raises `DegradedMode` instead — see below.

    It returns a payload rather than a bool because the callback needs the
    organization that started the flow; see `bind_sso_state`. The read and
    the delete are atomic, so two callbacks racing the same state cannot both
    succeed.

    WHY NOT `GETDEL`, WHICH IS THE OBVIOUS COMMAND FOR THIS
    -------------------------------------------------------
    Because it needs **Redis 6.2**, and this application is deployed against
    a shared cache running **6.0.14**. `GETDEL` shipped in `6284dc7`, and on
    6.0 the server answers `unknown command 'GETDEL'` — which the old code
    caught and turned into `None`, i.e. "no such state". Every single sign-on
    attempt then failed telling the user their session had expired, while the
    state sat in Redis with its full five minutes left.

    It cost hours, because the symptom pointed at everything except the cause:
    scaling, probes, memory, ingress, the application's own code. The server
    version was never visible from any of it.

    `MULTI`/`EXEC` has been in Redis since 2.0. The pipeline below is atomic,
    so the single-use guarantee that made `GETDEL` attractive is preserved,
    and it cannot outrun the server it is talking to.

    **MINIMUM SUPPORTED REDIS IS 6.0.** Anything newer than that needs
    checking against the deployed cache, not against the version in
    `docker/redis/Dockerfile` — the application does not necessarily connect
    to the Redis this repository ships.

    A REDIS FAULT IS NOT A MISSING KEY. The two were the same `None` before,
    which is precisely how an infrastructure failure spent hours wearing the
    costume of an expired session. A fault now raises.
    """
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
        # A state bound by an older build stored the literal "1". Treat it as
        # valid-but-unbound rather than rejecting a sign-in that was
        # legitimately in flight across a deploy.
        return {"org_id": "", "nonce": ""}


def _mask(email: str | None) -> str:
    """Enough of an address to correlate a log line, not enough to harvest."""
    if not email or "@" not in email:
        return "<none>"
    local, _, domain = email.partition("@")
    return f"{local[:2]}***@{domain}"


async def _resolve_sso_org(session, claims) -> Organization | None:
    """Which organization does this federated identity belong to?

    PHASE 6 (today): the verified email domain, via `org_email_domains`.

    PHASE 8 (landed): THE ORGANIZATION NO LONGER COMES FROM HERE ON THE SSO
    PATH. It is bound to the OIDC `state` by `/sso/start` — written by us,
    held in our Redis, single-use — and passed into `jit_provision_or_get`
    directly. The callback then asserts the validated `tid` matches that
    org's configured directory, so the binding is both authenticated and
    checked.

    That is stronger than resolving a domain here, for the reason this
    docstring already gave: a domain is an attribute a directory asserts
    about itself, can be an unverified vanity domain, and for a B2B guest is
    the mangled `user_contoso.com#EXT#@…` form.

    It is also stronger than looking the org up BY `tid`, which was the
    original Phase 8 sketch. Per-org credentials may be supplied through the
    environment (`ORGCFG__<SLUG>__ENTRA_SSO__*`) rather than a database row,
    so there is not always a row to query — and a resolver that works only
    when the credentials happen to live in the database is the kind that
    fails on the day someone moves them.

    This function therefore remains as the FALLBACK for the one caller that
    has no bound org: a dev-mock sign-in, or a state bound by an older build
    mid-deploy. It stays the single resolver (RES-07) rather than a fifth one.
    """
    from src.services.tenant_resolution import resolve_org_by_email_domain

    return await resolve_org_by_email_domain(session, claims.email or "")


async def jit_provision_or_get(
    session: AsyncSession, claims: EntraUserClaims, *, org: Organization | None = None
) -> User:
    """Map Entra claims onto a `users` row. JIT on first login.

    `org` is the organization bound to this sign-in by `/sso/start` and
    already checked against the ID token's `tid`. Pass it whenever it exists:
    it is an authenticated fact, whereas anything derived from the claims is
    an assertion made by the directory about itself. `_resolve_sso_org` is
    the fallback for the callers that have no bound org (dev mock, or a state
    bound by an older build mid-deploy).
    """
    # ORG FIRST, THEN IDENTITY. The order is the fix (finding C-7).
    #
    # This used to look the identity up GLOBALLY — `where(entra_object_id == …)`
    # with no org predicate — and return the row directly, BEFORE any
    # organization was resolved. Every other hard stop in this programme fails
    # closed; that one failed OPEN. A person who exists in two directories (a
    # consultant who is also a B2B guest in a customer's tenant — ordinary, not
    # exotic) was handed the OTHER tenant's user row and issued a token for the
    # wrong organization. Because it short-circuited first, no tenant check
    # after it could have caught the mistake.
    #
    # Resolving the org first means the identity lookup is scoped, and the
    # database now enforces it too: UNIQUE (org_id, entra_object_id).
    org = org or await _resolve_sso_org(session, claims)
    if org is None:
        # Deliberately the same refusal whoever you are and whatever went
        # wrong — unknown directory, unclaimed domain, suspended tenant
        # (IAM-14). The reason is in the log.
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

    # A local account (self-registered or admin-created) may already exist for
    # this email with no Entra identity linked yet. Link it instead of
    # inserting a second row — the (org_id, email) unique constraint would
    # otherwise turn a first SSO login into a 500. Whatever role/approval
    # state the local account already has is left untouched (e.g. a still-
    # pending self-registration stays blocked by the is_active check below);
    # SSO only adds the identity link, it never grants access on its own.
    email_norm = (claims.email or "").strip().lower()
    if email_norm:
        # Case-INSENSITIVE, and on both sides. Entra returns whatever casing
        # the directory holds; `/register` and `/local-login` both store and
        # compare lower-cased. Matching raw-against-raw here meant a
        # pre-created account never linked when the casing differed, and SSO
        # inserted a second `sales_rep` row instead — the person's real role
        # and approval state left behind on an orphaned account. `func.lower`
        # on the column (not just the claim) so rows already stored with mixed
        # case link too.
        email_stmt = select(User).where(
            User.org_id == org.id, func.lower(User.email) == email_norm
        )
        local_match = (await session.execute(email_stmt)).scalar_one_or_none()
        if local_match is not None:
            if local_match.entra_object_id is not None:
                # Already linked to a different Entra identity (the earlier
                # entra_object_id lookup already ruled out a match on THIS
                # one) — refuse rather than silently reassigning it.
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

    # Self-heal THIS ORG's regions so an unprovisioned tenant can't dead-end
    # the first login ("No regions seeded yet"). No-op once seeded.
    await ensure_default_regions(session, org.id)

    # Phase 11 (finding C-10): the region code arrives in an IdP claim, and
    # resolving it without an org predicate was a cross-tenant FK write — the
    # new user would be placed in whichever tenant happened to own that code,
    # which decides what they can see for the life of the account. Both the
    # claim lookup and the fallback are scoped to the org we just resolved.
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

    # A NEW DIRECTORY IDENTITY ARRIVES WITH NO AUTHORITY.
    #
    # This used to leave `approval_status` on its server_default ('approved'),
    # so anybody the identity provider would authenticate became a live
    # `sales_rep` on their first sign-in. Since the amendment of 2026-08-12
    # `sales_rep` is no longer region-scoped (`services/base.py:82`), so that
    # meant the whole organization's accounts, pipeline, forecast, attainment
    # and exports — granted silently, to anyone in the directory, with no
    # administrator in the loop.
    #
    # Entra tells us WHO somebody is. It does not tell us what they may see in
    # here. An administrator decides that, through the approval queue that
    # already exists (`GET /users/pending`) and already assigns a role as part
    # of approving.
    #
    # `is_active` stays True ON PURPOSE. This account is not disabled; it is
    # unapproved, and those are different facts that the two columns now carry
    # one each. Staying active is what lets the person hold a session and meet
    # a screen that tells them to ask their administrator, instead of a login
    # error they can do nothing with. The refusal that matters is applied on
    # every request by `deps.get_current_actor`, not once at the door.
    #
    # The role below is a PLACEHOLDER with no authority until approval — the
    # administrator sets the real one when they approve. It is left as
    # `sales_rep` so that an approval which doesn't name a role lands exactly
    # where it used to; it is the approval gate, not this value, that holds
    # the line.
    role = (
        UserRole.RESTRICTED_PARTNER if claims.is_restricted_partner else UserRole.SALES_REP
    )
    user = User(
        org_id=org.id,
        # Normalised on the way in, so the next sign-in matches whatever
        # casing the directory reports that day.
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
            user_id=None,  # actor is the system here
            action="auth.user_provisioned",
            entity_type="users",
            entity_id=user.id,
            context={
                "entra_object_id": claims.entra_object_id,
                "email": user.email,
                # Recorded so the queue a person is waiting in is visible in
                # the audit trail, not just in the users table.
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
    """Tell this org's administrators that somebody is waiting for a role.

    WITHOUT THIS THE QUEUE IS A PLACE NOBODY LOOKS.

    A person signs in, meets a screen telling them to ask an administrator,
    and then has to find one and explain. Meanwhile the only record of it is a
    tab in Settings that an admin has no reason to open. The approval queue
    was built for self-registration, where the person KNOWS they applied and
    will chase it; a directory sign-in has no such moment.

    Deliberately best-effort: a notification that cannot be written must never
    stop somebody signing in. The person is already provisioned and already
    refused by the approval gate — the worst case here is a slower approval,
    not a security one, and trading a failed sign-in for it would be the wrong
    way round. The failure is logged, and the queue still holds the truth.
    """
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

        # Acts AS the first admin rather than as the new user: the new user has
        # no authority, and `TenantScopedService` refuses construction without
        # a real principal. The audit row the service writes therefore names an
        # administrator, which is also who the notification is about.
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
                # Names the person and says exactly what to do. An admin
                # reading this on a phone should not have to go hunting for
                # which account it means.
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
    except Exception as exc:  # never block a sign-in
        log.warning(
            "auth.pending_user_notify_failed",
            org_id=str(org_id),
            user_id=str(user.id),
            error=str(exc),
        )


async def issue_tokens(user: User) -> tuple[str, str]:
    """Issue access + refresh; persist refresh hash in Redis with TTL."""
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
        # Pair: hash → user_id, so cookie-only refresh can look up the user.
        await redis_client.setex(
            _refresh_index_key(refresh_hash), ttl_s, str(user.id),
        )
    return access, refresh_raw


async def refresh_tokens(
    session: AsyncSession, refresh_raw: str
) -> tuple[str, str, uuid.UUID]:
    """Validate refresh token; rotate; detect reuse. Returns (access, refresh, user_id).

    Caller passes the raw refresh token only (from cookie). We look up the
    user_id via the hash-index and check both keys atomically.
    """
    refresh_hash = hash_refresh_token(refresh_raw)
    redis_client = await _redis()
    try:
        grace_key = _refresh_grace_key(refresh_hash)
        user_id_raw = await redis_client.get(_refresh_index_key(refresh_hash))
        if user_id_raw is None:
            # The index is gone. That is either a token we rotated moments ago
            # for a CONCURRENT sibling request (two tabs hit the same 15-minute
            # expiry — routine), or a token that genuinely expired / never
            # existed. The grace marker is what tells those apart.
            grace_raw = await redis_client.get(grace_key)
            if grace_raw is None:
                log.warning("auth.refresh_token_unknown", hash_prefix=refresh_hash[:8])
                raise Unauthorized("Refresh token invalid or expired.")
            try:
                user_id = uuid.UUID(grace_raw)
            except ValueError as e:
                raise Unauthorized("Refresh token state corrupted.") from e
            # A sibling won the race. Give this one its own pair rather than
            # logging the user out of the tab that merely arrived second.
            log.info("auth.refresh_concurrent_grace", user_id=str(user_id))
        else:
            try:
                user_id = uuid.UUID(user_id_raw)
            except ValueError as e:
                raise Unauthorized("Refresh token state corrupted.") from e

            # Delete BOTH keys atomically.
            deleted = await redis_client.delete(
                _refresh_key(user_id, refresh_hash),
                _refresh_index_key(refresh_hash),
            )
            if deleted < 2:
                # Index resolved but a key was already consumed between our GET
                # and our DELETE — which is exactly the concurrent-sibling race,
                # and only very rarely anything else. Check the marker before
                # reaching for the biggest hammer in the system.
                if await redis_client.get(grace_key) is not None:
                    log.info("auth.refresh_concurrent_grace", user_id=str(user_id))
                else:
                    log.warning("auth.refresh_token_reuse", user_id=str(user_id))
                    await _revoke_all_sessions(user_id)
                    raise Unauthorized(
                        "Refresh token invalid or reused; all sessions revoked."
                    )
            else:
                # Rotation succeeded: remember this hash briefly so a sibling
                # still in flight is recognised instead of being logged out.
                await redis_client.setex(
                    grace_key, REFRESH_GRACE_TTL_SECONDS, str(user_id)
                )
    except SageError:
        # A real verdict about the token — invalid, expired, reused. It travels
        # unchanged; the point of the clause below is only to stop a TRANSPORT
        # failure from being dressed up as one of these.
        raise
    except Exception as exc:
        # This is the 2026-12-08 path. A `TimeoutError` from an unreachable
        # Redis escaped here as a raw 500, and a session store that could not be
        # READ was reported as a session that had ENDED. The user is signed out
        # over somebody else's network fault. Say what is actually true instead.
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

    # The tenant, not just the principal (LIF-04). Refresh is the one path that
    # must refuse IMMEDIATELY rather than within the 10-second state bound:
    # it is where a session renews itself, so letting a suspended tenant
    # refresh would hand them another 15 minutes on every rotation, forever.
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
            # Extract hash from key suffix → delete index entry too
            try:
                token_hash = key.split(":")[-1]
                await redis_client.delete(_refresh_index_key(token_hash))
            except Exception:
                pass
            await redis_client.delete(key)
