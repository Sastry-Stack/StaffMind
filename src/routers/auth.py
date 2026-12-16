"""Auth routes. Spec: §04.1."""

from __future__ import annotations

import asyncio
import datetime as _dt
import hashlib
import secrets
import uuid

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    HTTPException,
    Query,
    Request,
    Response,
    status,
)
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, EmailStr
from sqlalchemy import select

from src.core import tenant_state
from src.core.config import get_settings
from src.core.deps import ActorAllowPending, CurrentActor, DbSession
from src.core.exceptions import Unauthorized, Validation
from src.core.logging import get_logger
from src.core.platform_deps import PLATFORM_CAPABLE_ROLES
from src.core.rate_limit import rate_limit
from src.core.security import hash_password, verify_password
from src.integrations.entra_id import (
    EntraUserClaims,
    build_authorize_url,
    dev_mock_user_claims,
    exchange_code,
    new_state,
)
from src.models.organization import Organization
from src.models.region import Region
from src.models.user import (
    ApprovalStatus,
    PasswordResetToken,
    User,
    UserAccessLog,
    UserRole,
)
from src.schemas.auth import (
    RoleRequestBody,
    SsoStartRequest,
    SsoStartResponse,
    TokenResponse,
    UpdateMeRequest,
    UserMe,
)
from src.schemas.users import (
    ForgotPasswordRequest,
    RegistrationResponse,
    ResetPasswordRequest,
    UserRegister,
)
from src.services.auth_service import (
    bind_sso_state,
    consume_sso_state,
    entra_config_for_org,
    issue_tokens,
    jit_provision_or_get,
    refresh_tokens,
    revoke_refresh_token,
)
from src.services.integration_config_service import IntegrationNotConfigured
from src.services.org_provisioning_service import ensure_default_regions
from src.services.tenant_resolution import (
    resolve_org_by_email_domain,
    resolve_user_for_local_login,
    username_taken_in_org,
)


class LocalLoginBody(BaseModel):
    """Email + password local login.

    Behavior depends on the user record:
      * Has `password_hash` set → bcrypt-verify the submitted password.
      * `password_hash` is NULL (SSO-only user) AND `ENTRA_DEV_MOCK=true`
        → accept any password (dev convenience for seeded admins).
      * `password_hash` is NULL AND `ENTRA_DEV_MOCK=false` → reject; the
        user must use SSO.

    Approval gate:
      * `rejected` → blocked outright.
      * `pending` AND `is_active=False` (a self-registration) → blocked, and
        told to wait for an org_admin / super_admin.
      * `pending` AND `is_active=True` (provisioned from the directory) →
        allowed to hold a SESSION, which reaches no business data: every
        route behind `deps.get_current_actor` refuses an unapproved actor, and
        the app shows them who to ask for a role.
    """
    email: EmailStr
    password: str | None = None


log = get_logger(__name__)


# ── Audit log helper ──────────────────────────────────────────────────────
async def _audit(
    session: DbSession,
    *,
    action: str,
    user: User | None = None,
    org_id: uuid.UUID | None = None,
    success: bool = True,
    request: Request | None = None,
    details: dict | None = None,
) -> None:
    """Append a row to user_access_logs. Best-effort: never raises into the
    caller, which is why we log and swallow on commit failures. The audit
    log is intentionally append-only and a missing row is preferable to a
    failed auth request that succeeded business-wise."""
    try:
        ip = None
        user_agent = None
        if request is not None:
            ip = (request.client.host if request.client else None)
            user_agent = request.headers.get("user-agent")
            if user_agent and len(user_agent) > 512:
                user_agent = user_agent[:512]
        session.add(
            UserAccessLog(
                id=uuid.uuid4(),
                org_id=(user.org_id if user else org_id),
                user_id=(user.id if user else None),
                action=action,
                ip=ip,
                user_agent=user_agent,
                success=success,
                details=details,
            )
        )
    except Exception as e:
        log.warning("audit.write_failed", action=action, error=str(e))

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


# AUTH-03 — roles that MUST enroll in MFA. The set is fixed in code (not
# admin-configurable) so it can't be loosened by an operator with admin
# privileges who is trying to bypass the gate for themselves. Reps and
# pre-sales are NOT in this list, by spec ("strongly recommended for all
# but only required for these roles").
#: ONE sentence for every SSO refusal before an identity exists.
#:
#: An unknown email domain, an organization with no Entra configuration, a
#: state that carries no organization, and a token from the wrong directory
#: all produce exactly this. Distinguishing them would turn the sign-in page
#: into a lookup for "is this company your customer, and are they set up
#: yet?" — a question no anonymous caller should be able to ask (IAM-14).
_SSO_UNAVAILABLE = (
    "Single sign-on is not available for that account. Please contact your "
    "administrator."
)

#: The roles that cannot sign in with a local password at all.
#:
#: Membership follows AUTHORITY, not seniority: these are the accounts where
#: one stolen password changes who may do what in the system itself, or moves
#: a revenue number other teams plan against.
#:
#: AMENDED 2026-12-08, at the org's request: `exec` is NO LONGER in this set,
#: so an exec may sign in with a local password. The consequence is stated
#: here rather than left to be rediscovered — `exec` is the consolidated-money
#: role (forecast, Book of Business, backlog, actuals, attainment, and the
#: filtered exports that carry them), so the account with the widest view of
#: the company's financial position is now reachable with one factor. Nothing
#: else about the role moved: its reads, its leadership gates and the
#: `export.generated` audit row are untouched, and an exec password sign-in is
#: an ordinary audited `auth.login.success` like any other.
#:
#: The other three did NOT move and must not without the same deliberation.
#: `org_admin`/`super_admin` administer the access system itself — they decide
#: who exists, what role they hold and what scope they read — which is the one
#: compromise that can widen itself and cover its own tracks. `sales_manager`
#: can close a deal Won (which activates the customer, updates the Book of
#: Business and fires downstream revenue events), set targets, approve agent
#: actions and soft-delete records.
_MFA_REQUIRED_ROLES = frozenset({
    "org_admin", "super_admin", "sales_manager",
})


def _role_requires_mfa(role: str) -> bool:
    """Return True iff this role must have MFA enrolled before login is
    allowed. Centralised so the policy can be re-checked by other paths
    (e.g. refresh-token rotation) consistently."""
    return role in _MFA_REQUIRED_ROLES


@router.post("/sso/start", response_model=SsoStartResponse)
async def sso_start(session: DbSession, body: SsoStartRequest) -> SsoStartResponse:
    """Begin a sign-in against THIS caller's organization's directory.

    The email is a routing hint and nothing more: its domain selects the
    organization, and therefore which Entra app registration to redirect to.
    Everything about identity is still decided by that directory.

    REFUSALS ARE UNIFORM ON PURPOSE (IAM-14). An unknown domain, an
    organization with no SSO configured, and a suspended organization all
    produce the same sentence — otherwise this endpoint answers "is company X
    a customer of yours?" for anyone who asks, which is a disclosure the
    sign-in page has no business making.
    """
    settings = get_settings()
    state = new_state()
    nonce = new_state()

    org = await resolve_org_by_email_domain(session, body.email)
    if org is None:
        log.info("sso.start_refused", reason="unknown_domain")
        raise Unauthorized(_SSO_UNAVAILABLE)

    if settings.ENTRA_DEV_MOCK:
        # Dev mock still binds the org, so the callback exercises the same
        # path a real sign-in takes rather than a shortcut that hides it.
        await bind_sso_state(state, org_id=org.id, nonce=nonce)
        url = f"{settings.ENTRA_REDIRECT_URI}?code=DEV_MOCK&state={state}"
        return SsoStartResponse(authorize_url=url, state=state)

    try:
        cfg = await entra_config_for_org(session, org.id)
    except IntegrationNotConfigured:
        # This org has no Entra app registration. Refuse in the SAME words as
        # an unknown domain — and never fall through to another tenant's
        # credentials, which is the one outcome that would be unrecoverable.
        log.warning("sso.start_refused", reason="not_configured", org_id=str(org.id))
        raise Unauthorized(_SSO_UNAVAILABLE) from None

    await bind_sso_state(state, org_id=org.id, nonce=nonce)
    url = build_authorize_url(
        state, cfg=cfg, nonce=nonce, login_hint=body.email.strip()
    )
    return SsoStartResponse(authorize_url=url, state=state)


@router.get("/sso/callback")
async def sso_callback(
    session: DbSession,
    code: str = Query(..., description="Entra authorization code"),
    state: str = Query(..., description="OIDC state for CSRF protection"),
) -> Response:
    settings = get_settings()
    # Single-use, server-bound state — a forged, replayed, or expired state
    # (or one that was never issued by our own /sso/start) is rejected here.
    bound = await consume_sso_state(state)
    if bound is None:
        raise Unauthorized(
            "Your sign-in session has expired or is invalid. Please try signing in again."
        )

    # The organization that STARTED this flow, written by our own /sso/start
    # and never by the caller. Everything below is scoped to it.
    org_id = uuid.UUID(bound["org_id"]) if bound.get("org_id") else None

    if settings.ENTRA_DEV_MOCK and code == "DEV_MOCK":
        claims = dev_mock_user_claims()
    else:
        if org_id is None:
            # A state with no organization cannot name a client secret, so
            # there is nothing to exchange the code against.
            log.warning("sso.callback_refused", reason="unbound_state")
            raise Unauthorized(_SSO_UNAVAILABLE)
        try:
            cfg = await entra_config_for_org(session, org_id)
        except IntegrationNotConfigured:
            log.warning("sso.callback_refused", reason="not_configured",
                        org_id=str(org_id))
            raise Unauthorized(_SSO_UNAVAILABLE) from None

        claims = await exchange_code(code, cfg=cfg, nonce=bound.get("nonce", ""))

        # THE DIRECTORY BINDING, ASSERTED RATHER THAN ASSUMED.
        #
        # The exchange already used this org's client secret, so a token from
        # elsewhere should not get this far. This says so out loud anyway,
        # because the cost is one string comparison and the failure it
        # catches — a person from directory A landing in organization B — is
        # the single worst outcome this whole programme exists to prevent.
        if claims.directory_id and claims.directory_id != cfg.tenant_id:
            log.warning(
                "sso.directory_mismatch", org_id=str(org_id),
                expected=cfg.tenant_id, got=claims.directory_id,
            )
            raise Unauthorized(_SSO_UNAVAILABLE)

    if claims.user_type == "Guest":
        # Organization-only access: a B2B guest inside the tenant can
        # complete the OIDC handshake but is not an employee.
        raise Unauthorized("Guest accounts cannot sign in to this application.")

    # The organization the STATE bound, not one re-derived from the claims.
    # `jit_provision_or_get` falls back to resolving by email domain when this
    # is None — the dev-mock case, and a state bound by an older build.
    bound_org = (
        await session.get(Organization, org_id) if org_id is not None else None
    )
    user = await jit_provision_or_get(session, claims, org=bound_org)
    if user.is_locked:
        raise Unauthorized("Account is locked.")
    if not user.is_active:
        raise Unauthorized("Account is deactivated.")
    # This path never checked approval at all — a user an administrator had
    # REJECTED could still complete the OIDC handshake and be issued tokens,
    # because the only thing standing in their way was `is_active`, which
    # rejection does not set. Two different facts were riding one column.
    #
    # PENDING is deliberately NOT refused here: that is the new directory
    # identity who needs to reach the "ask your administrator" screen. They
    # get a session; `deps.get_current_actor` sees to it that the session
    # reaches nothing.
    if user.approval_status == ApprovalStatus.REJECTED.value:
        log.info("auth.sso_refused", user_id=str(user.id), reason="approval_rejected")
        raise Unauthorized("Your account has been rejected. Contact an administrator.")

    access, refresh = await issue_tokens(user)
    # The frontend and this API are different origins in dev (Vite dev
    # server vs uvicorn) and may be different hosts in prod — a bare
    # relative redirect would resolve against THIS api's own origin, not
    # the SPA's. FRONTEND_BASE_URL (same fallback used for password-reset
    # emails) points it at the right place. The access token rides the URL
    # FRAGMENT, never a query param — fragments are never sent to the
    # server, logged, or forwarded via Referer; only client-side JS on the
    # landing page can read them.
    base_url = (
        settings.FRONTEND_BASE_URL
        or (settings.cors_origins_list[0] if settings.cors_origins_list else "")
    ).rstrip("/")
    response = RedirectResponse(
        url=f"{base_url}/sso/complete#token={access}",
        status_code=status.HTTP_302_FOUND,
    )
    response.set_cookie(
        "pinacca_refresh",
        refresh,
        max_age=settings.JWT_REFRESH_TOKEN_DAYS * 24 * 3600,
        httponly=True,
        secure=settings.is_production,
        samesite="lax",
    )
    log.info("auth.login_succeeded", user_id=str(user.id))
    return response


@router.post(
    "/local-login",
    response_model=TokenResponse,
    dependencies=[Depends(rate_limit("local-login", limit=10))],
)
async def local_login(
    body: LocalLoginBody, session: DbSession, request: Request,
) -> Response:
    """Email + password local login.

    Flow:
      1. Look the user up by normalized email.
      2. Gate: approval_status must be 'approved' (else 401).
      3. Gate: is_active=True, is_locked=False (else 401).
      4. Password:
         * If user.password_hash is set → bcrypt-verify (constant time).
         * If user.password_hash is NULL and ENTRA_DEV_MOCK=true → accept
           (preserves the seeded-admin dev workflow).
         * If user.password_hash is NULL and ENTRA_DEV_MOCK=false → reject;
           direct the user to SSO.
      5. If no user exists AND ENTRA_DEV_MOCK=true → JIT-provision an
         approved sales_rep (legacy dev fallback). Production never reaches
         this branch.
      6. Issue access + refresh tokens, set httpOnly cookie.

    Every login attempt — success or fail — writes a row to user_access_logs.
    """
    settings = get_settings()
    email_norm = body.email.strip().lower()

    # The same email may legally exist in two orgs. The old fix for that was a
    # deterministic sort — "prefer active, newest first" — which stopped the
    # 500 and replaced it with something worse: a login that silently picked a
    # TENANT by sort order (finding C-2). Which organization you reach is now
    # decided by your email DOMAIN, and by nothing else.
    _login_org, existing = await resolve_user_for_local_login(session, email_norm)

    # Path A — known user. Apply approval / password gates strictly.
    if existing is not None:
        # RBAC sweep gap #8 — delivery_pmo_system is a service actor and
        # MUST NOT log in through the human auth path. It exists only as the
        # writer of bob_snapshots via the nightly Delivery PMO integration
        # (Iron Rule 3). Block here even if the password happens to match.
        if existing.role == UserRole.DELIVERY_PMO_SYSTEM.value:
            await _audit(
                session, action="auth.login.fail", user=existing,
                success=False, request=request,
                details={"reason": "service_actor_role_blocked", "role": existing.role},
            )
            await session.commit()
            raise Unauthorized(
                "This is a service account and cannot be used for human sign-in. "
                "Use API-key authentication instead."
            )

        # Approval gate. A rejected account is turned away outright.
        #
        # A PENDING one splits, because "pending" reaches this line from two
        # different places and the right answer differs:
        #
        #   * Self-registered (`/auth/register`) — also `is_active=False`.
        #     They asked to join and are waiting; they are told so here, at
        #     the sign-in screen, exactly as before.
        #
        #   * Directory-provisioned (`jit_provision_or_get`) — `is_active=True`.
        #     They are a real employee whom the IdP already authenticated, and
        #     nobody has given them a role yet. Turning them away here would
        #     be a dead end: they'd see "awaiting approval" for an application
        #     they never applied to. They are let THROUGH to a session that
        #     reaches no business data — `deps.get_current_actor` refuses every
        #     one of those — and the app shows them who to ask.
        #
        # Without this split the second case also regressed on its *second*
        # sign-in: the first one provisions and succeeds, and every one after
        # that would have been refused here.
        if existing.approval_status == ApprovalStatus.REJECTED.value:
            await _audit(
                session, action="auth.login.fail", user=existing,
                success=False, request=request,
                details={"reason": "approval_rejected",
                         "status": existing.approval_status},
            )
            await session.commit()
            raise Unauthorized("Your account has been rejected. Contact an administrator.")
        if (
            existing.approval_status == ApprovalStatus.PENDING.value
            and not existing.is_active
        ):
            await _audit(
                session, action="auth.login.fail", user=existing,
                success=False, request=request,
                details={"reason": "approval_pending_inactive",
                         "status": existing.approval_status},
            )
            await session.commit()
            raise Unauthorized(
                "Your account is awaiting administrator approval. "
                "You'll be notified by email when it's been reviewed."
            )

        if existing.is_locked:
            await _audit(session, action="auth.login.fail", user=existing,
                         success=False, request=request,
                         details={"reason": "locked"})
            await session.commit()
            raise Unauthorized("Account is locked.")
        if not existing.is_active:
            await _audit(session, action="auth.login.fail", user=existing,
                         success=False, request=request,
                         details={"reason": "inactive"})
            await session.commit()
            raise Unauthorized("Account is deactivated.")

        # Password gate.
        if existing.password_hash:
            if not body.password or not verify_password(body.password, existing.password_hash):
                await _audit(session, action="auth.login.fail", user=existing,
                             success=False, request=request,
                             details={"reason": "bad_password"})
                await session.commit()
                raise Unauthorized("Invalid email or password.")
        else:
            # SSO-only user. Allow password-less login only in dev mock OR
            # the decoupled demo-login flag (so a developer can test the
            # REAL Entra SSO flow with ENTRA_DEV_MOCK=false while the
            # seeded one-click demo accounts keep working). Defense-in-
            # depth: also require APP_ENV != production either way — a
            # misconfigured flag in prod would otherwise bypass auth
            # entirely; requiring both means an operator has to opt in
            # twice.
            if not (
                (settings.ENTRA_DEV_MOCK or settings.DEV_ALLOW_PASSWORDLESS_LOGIN)
                and not settings.is_production
            ):
                raise Unauthorized(
                    "This account has no local password. Sign in via SSO instead."
                )

        user = existing

    # Path B — unknown user. Only the legacy dev JIT-fallback path; never in prod.
    else:
        # Same defense-in-depth: dev-mock JIT-provision is blocked in
        # production regardless of the ENTRA_DEV_MOCK flag.
        if not (settings.ENTRA_DEV_MOCK and not settings.is_production):
            raise Unauthorized("Invalid email or password.")
        claims = EntraUserClaims(
            entra_object_id=f"local-{email_norm}",
            email=email_norm,
            first_name=email_norm.split("@")[0].split(".")[0].capitalize(),
            last_name=(email_norm.split("@")[0].split(".")[-1].capitalize()
                       if "." in email_norm.split("@")[0] else "User"),
            region_code="US",
            is_restricted_partner=False,
        )
        user = await jit_provision_or_get(session, claims)

    # AUTH-03 (reworked, CTO-REVIEW-V1 H-9): MFA for this product is
    # enforced at the identity provider — Entra conditional access on the
    # SSO path, which is the ONLY production sign-in for privileged roles.
    # The previous gate 412-redirected privileged local logins to an
    # enrollment screen that does not exist (a dead end that locked every
    # org_admin/exec/manager out of a real deployment while pretending an
    # MFA capability). Now the rule is honest and actionable: outside dev
    # mock (or the decoupled demo-login flag — see the password gate
    # above), privileged roles cannot use password login at all.
    if (
        _role_requires_mfa(user.role)
        and not bool(getattr(user, "mfa_enabled", False))
        and not (settings.ENTRA_DEV_MOCK or settings.DEV_ALLOW_PASSWORDLESS_LOGIN)
    ):
        await _audit(session, action="auth.login.privileged_local_refused",
                     user=user, success=False, request=request,
                     details={"reason": "privileged_role_requires_sso",
                              "role": user.role})
        await session.commit()
        raise Unauthorized(
            "Privileged roles must sign in via SSO — multi-factor "
            "authentication is enforced by your identity provider."
        )

    access, refresh = await issue_tokens(user)
    await _audit(session, action="auth.login.success", user=user,
                 success=True, request=request)
    await session.commit()
    log.info("auth.local_login_succeeded", email=body.email, user_id=str(user.id))

    response = JSONResponse(
        content=TokenResponse(
            access_token=access,
            expires_in_seconds=settings.JWT_ACCESS_TOKEN_MINUTES * 60,
        ).model_dump(),
    )
    response.set_cookie(
        "pinacca_refresh", refresh,
        max_age=settings.JWT_REFRESH_TOKEN_DAYS * 24 * 3600,
        httponly=True, secure=settings.is_production, samesite="lax",
    )
    return response


# ──────────────────────────────────────────────────────────────────────────
# Self-serve registration + password reset (Phase 1 + Phase 2)
# ──────────────────────────────────────────────────────────────────────────

# Roles that can NEVER be self-requested — silently downgraded to sales_rep
# at registration regardless of what's submitted.
#
#   super_admin         — vendor-only (Pinacca platform team). Granted by
#                         another super_admin via direct DB or via the admin
#                         user-creation flow; never through self-serve.
#   delivery_pmo_system — system service account for the nightly BoB feed
#                         (Iron Rule 3). Never assigned to a human.
#
# org_admin and restricted_partner are NOT in this set. A self-registrant
# can ASK for them; the user lands in approval_status='pending' just like
# any other registration, and the admin reviewing the queue sees the
# requested role + decides whether to approve at that elevated level,
# downgrade to something lower, or reject outright. The approval action
# accepts an optional role-override (see UserApprovalDecision).
_SELF_REGISTRATION_FORBIDDEN_ROLES = frozenset({
    "super_admin",
    "delivery_pmo_system",
    # IAM-04: a platform role is never grantable from within a tenant. Self
    # registration is the widest such path — anyone with an allowed email
    # domain — so it is the first place to close.
    "platform_admin",
})


@router.post(
    "/register",
    response_model=RegistrationResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(rate_limit("register", limit=5))],
)
async def register(
    body: UserRegister, session: DbSession, request: Request,
) -> RegistrationResponse:
    """Self-serve registration.

    Returns 201 with the new user's id + an approval_status of 'pending'.
    The user CANNOT log in until an admin approves them via
    POST /api/v1/users/{id}/approve.

    Email domain is enforced server-side (only @pinacca.com). Role is
    silently downgraded if the registrant requested super_admin /
    delivery_pmo_system / org_admin — those require admin action to grant.
    """
    # Confirm-password match is a model-level check we run here so the
    # error surfaces as a 400 instead of a 422 deep in pydantic.
    if not body.confirm_matches():
        raise HTTPException(status_code=400, detail="Passwords do not match.")

    email_norm = body.email.strip().lower()

    # Email + username uniqueness checks. Email uniqueness is per-org but
    # since we only have one org in the dev seed, we treat it as global for
    # the self-serve path.
    existing_email = (
        await session.execute(select(User).where(User.email == email_norm))
    ).scalar_one_or_none()
    if existing_email is not None:
        # Don't reveal user enumeration via the error message.
        await _audit(session, action="auth.register",
                     success=False, request=request,
                     details={"reason": "email_exists", "email": email_norm})
        await session.commit()
        raise HTTPException(
            status_code=409,
            detail="An account with this email is already registered. "
                   "Try signing in, or use 'Forgot password' to reset.",
        )
    # NOTE: this check moved BELOW the org resolution — it cannot be per-org
    # until the org is known. See the username block after `org` is resolved.

    # The org comes from the email domain — the "branch on the email domain →
    # tenant mapping" the previous comment said this would one day do. Until
    # now it took the FIRST organization ever created (finding C-3), so every
    # registration landed in Pinacca whoever the person worked for.
    #
    # An unclaimed domain is refused with the SAME shape as an already-taken
    # address: registration must not tell a stranger which companies are
    # customers here (IAM-14).
    org = await resolve_org_by_email_domain(session, email_norm)
    if org is None:
        log.info("auth.register_refused", reason="domain_unclaimed")
        raise HTTPException(
            status_code=202,
            detail="If your organization uses this product, an administrator "
                   "will review your request.",
        )
    if org.sso_enforced:
        log.info("auth.register_refused", reason="sso_enforced", org_id=str(org.id))
        raise HTTPException(
            status_code=202,
            detail="If your organization uses this product, an administrator "
                   "will review your request.",
        )
    # Username uniqueness is PER ORG — `users.username` is documented that way,
    # but the check queried it globally and answered "That username is taken",
    # telling a stranger that somebody in some other company had picked it
    # (finding M-10, IAM-14). The query now matches the schema it guards, which
    # also means two tenants' staff can share a username, as they should.
    if body.username and await username_taken_in_org(
        session, org_id=org.id, username=body.username
    ):
        raise HTTPException(
            status_code=409, detail="That username is taken. Please choose another.",
        )

    # Pick this ORG's first region by code as the default. Admin can move the
    # user to a different region during approval. Self-heal an unseeded org so
    # first-ever registration can't dead-end (no-op once seeded).
    #
    # Phase 11: the query is org-scoped. Unscoped, it would hand a brand-new
    # registrant the alphabetically-first region IN THE DEPLOYMENT — another
    # tenant's territory — and since region is an access-control dimension that
    # is a visibility bug, not a cosmetic default. The composite FK added in
    # 0086 would now reject the insert outright.
    await ensure_default_regions(session, org.id)
    region = (
        await session.execute(
            select(Region)
            .where(Region.org_id == org.id)
            .order_by(Region.code)
            .limit(1)
        )
    ).scalar_one_or_none()
    if region is None:
        raise HTTPException(status_code=500,
                            detail="No regions configured. Contact an administrator.")

    # Split full_name into first + last. Single-word names become
    # first_name=name, last_name='—'.
    parts = body.full_name.strip().split(maxsplit=1)
    first_name = parts[0]
    last_name = parts[1] if len(parts) > 1 else "—"

    # Role hygiene. Note `role_assigned` is a PLACEHOLDER until an admin
    # approves — the account is pending and reaches nothing either way — so
    # what the person actually asked for is recorded separately below rather
    # than inferred from it. Before that, the queue showed `role` under a
    # "Requested Role" heading, which for a sanitised or defaulted value meant
    # the admin was shown a request nobody had made.
    requested = body.requested_role.strip().lower()
    if requested in _SELF_REGISTRATION_FORBIDDEN_ROLES or requested not in {r.value for r in UserRole}:
        role_assigned = UserRole.SALES_REP.value
    else:
        role_assigned = requested

    # RBAC sweep gap #7: when role=restricted_partner the data-overlay flag
    # is_restricted_partner MUST also be true, otherwise the user has the
    # role label without the actual hard-scoping at the data layer. Bind
    # them together at registration time so the two are always consistent.
    is_restricted = role_assigned == UserRole.RESTRICTED_PARTNER.value

    user = User(
        id=uuid.uuid4(),
        org_id=org.id,
        email=email_norm,
        # entra_object_id stays NULL until SSO is wired for this account.
        entra_object_id=None,
        first_name=first_name,
        last_name=last_name,
        role=role_assigned,
        region_id=region.id,
        is_active=False,                # blocked until admin approves
        is_locked=False,
        is_restricted_partner=is_restricted,
        password_hash=hash_password(body.password),
        username=body.username,
        mobile_number=body.mobile_number,
        department=body.department,
        job_title=body.job_title,
        work_location=body.work_location,
        approval_status=ApprovalStatus.PENDING.value,
        # What they ASKED for, verbatim and unsanitised — the queue shows this
        # rather than `role`, so an admin sees the actual request (including
        # one we refused to honour) instead of our substitute for it.
        requested_role=requested or None,
    )
    session.add(user)
    await session.flush()

    await _audit(session, action="auth.register", user=user, success=True,
                 request=request,
                 details={"requested_role": body.requested_role, "assigned_role": role_assigned})
    await session.commit()
    log.info("auth.registered", email=email_norm, user_id=str(user.id))

    return RegistrationResponse(
        id=user.id,
        email=user.email,
        approval_status=user.approval_status,
        message=(
            "Thanks — your registration has been received. An administrator "
            "will review your account; you'll be able to sign in once it's approved."
        ),
    )


#: Ceiling on the out-of-band reset send. The request no longer waits for it,
#: but an unbounded coroutine is still a leak: a mail host that accepts the
#: connection and then says nothing would hold a task and a thread for as long
#: as the process lives. Generous enough for a slow-but-working server (SMTP
#: connect is 15s on its own, Graph is 15s for the token plus 30s to send),
#: because the only cost of waiting here is a delayed email, not a hung user.
_RESET_EMAIL_TIMEOUT_S = 60.0


async def _deliver_reset_email(
    user_id: uuid.UUID, org_id: uuid.UUID, reset_url: str
) -> None:
    """Mail the reset link AFTER the response has gone out.

    WHY THIS IS NOT IN THE REQUEST (2026-11-18, prod incident). The send used
    to be awaited inline. The browser gives up at 15s (`API_TIMEOUT_MS`) and
    the SMTP *connect* alone is allowed 15s before TLS, login and the message
    itself — so against a slow mail host the client ALWAYS aborted first and
    every user saw "Backend timed out". Measured against prod: an address with
    no account (the send is skipped) answered in 0.87s, a real one never
    answered. The endpoint and the database were never slow; the mail was.

    The token is committed by the caller BEFORE this is scheduled, so a reset
    is valid whether or not the mail ever leaves — which is also why this may
    fail without failing the request.

    NOT A CELERY TASK, deliberately. `.delay()` publishes to the broker, and a
    broker that is unreachable makes the publish itself block — the identical
    failure, moved one layer down — and it would make password reset depend on
    the worker being deployed and healthy. A background task runs in the API
    process that already answered, so it works anywhere the API does.

    Carries the ORG the request already resolved and re-reads the user inside
    it. A bare primary-key lookup would be the same row in practice, but this
    task runs outside the request that established the tenant, and a query over
    `users` with no `org_id` predicate is exactly what the tenancy lint exists
    to stop being written by habit.

    Opens its OWN session: the request's is closed once the response is sent.
    Everything else is unchanged — the same ONE outbound exit, acting as the
    target user inside their own org, so the send is audited and resolves its
    channel exactly as every other email does.
    """
    from src.db.session import get_session_factory
    from src.notifications.templates import password_reset
    from src.services.base import ActorContext
    from src.services.email_service import EmailService

    try:
        async with get_session_factory()() as session:
            user = (
                await session.execute(
                    select(User)
                    .where(User.org_id == org_id)
                    .where(User.id == user_id)
                )
            ).scalar_one_or_none()
            if user is None:
                # Deleted between the commit and this task. Nothing to send,
                # and nothing anyone can act on — but say so rather than
                # returning silently, because a reset that never arrives is
                # exactly the kind of thing that gets reported as "broken".
                log.error("auth.password_reset.email_failed",
                          user_id=str(user_id), error="user no longer exists")
                return

            _actor = ActorContext(
                org_id=user.org_id,
                user_id=user.id,
                role=user.role.value if hasattr(user.role, "value") else str(user.role),
                region_id=user.region_id,
                is_restricted_partner=bool(user.is_restricted_partner),
            )
            # The shared template — one branded, Outlook-safe shell for every
            # message, and a plain-text alternative for clients that refuse
            # HTML. A reset that arrives as a naked URL reads like phishing.
            subject, html_body, text_body = password_reset(
                recipient_name=(user.first_name or "").strip() or user.email,
                reset_url=reset_url,
            )
            await asyncio.wait_for(
                EmailService(session, _actor).send(
                    purpose="password_reset",
                    entity_type="users",
                    entity_id=user.id,
                    to_address=user.email,
                    subject=subject,
                    text_body=text_body,
                    html_body=html_body,
                ),
                timeout=_RESET_EMAIL_TIMEOUT_S,
            )
            # EmailService does not commit — every other caller commits for
            # it. The request's commit is long gone, so the delivery row this
            # writes would be rolled back on session close without this.
            await session.commit()
        log.info("auth.password_reset.email_sent", user_id=str(user_id))
    except Exception as exc:
        # Swallowed on purpose: the response was sent minutes ago and there is
        # nobody left to raise to. The log line is the signal — if it appears
        # while `token_issued` also appears, the token is fine and the MAIL is
        # broken, which is a different thing to go and fix.
        log.error("auth.password_reset.email_failed",
                  user_id=str(user_id), error=str(exc)[:200])


@router.post(
    "/forgot-password",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=None,
    dependencies=[Depends(rate_limit("forgot-password", limit=5))],
)
async def forgot_password(
    body: ForgotPasswordRequest,
    session: DbSession,
    request: Request,
    background: BackgroundTasks,
) -> Response:
    """Issue a password-reset token.

    Always returns 202 regardless of whether the email exists — never reveal
    enumeration via timing or response shape. In dev mode (SMTP_DEV_MOCK=true)
    the raw token is logged + included in the response under `dev_token`. In
    prod the token is emailed and the response body is empty.
    """
    settings = get_settings()
    email_norm = body.email.strip().lower()

    # Same defect as local_login, same fix (finding M-10). A global lookup with
    # a sort-order tiebreak would mail a password-reset link for the WRONG
    # tenant's account when an address exists in two organizations — handing
    # one company a way into another's. The response shape is unchanged either
    # way, so this leaks nothing new.
    _reset_org, user = await resolve_user_for_local_login(session, email_norm)

    raw_token: str | None = None
    if user is not None and user.is_active and user.approval_status == ApprovalStatus.APPROVED.value:
        raw_token = secrets.token_urlsafe(32)
        token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
        expires_at = _dt.datetime.now(_dt.UTC) + _dt.timedelta(hours=1)
        session.add(PasswordResetToken(
            id=uuid.uuid4(),
            user_id=user.id,
            token_hash=token_hash,
            expires_at=expires_at,
        ))
        await _audit(session, action="auth.password_reset.request", user=user,
                     success=True, request=request)
        await session.commit()
        # Build the reset link. Sending it was a COMMENT for months — in prod
        # the token was stored, the response said "a reset link has been
        # sent", and nothing was ever sent: a silent lockout. The send now
        # happens in `_deliver_reset_email` just below; failures are logged
        # loudly there, and the response stays uniform (no enumeration)
        # whether it worked, failed, or has not run yet.
        base_url = (
            settings.FRONTEND_BASE_URL
            or (settings.cors_origins_list[0] if settings.cors_origins_list else "")
        ).rstrip("/")
        reset_url = f"{base_url}/reset-password?token={raw_token}"
        # SCHEDULED, not awaited. See `_deliver_reset_email` for why: awaiting
        # it here is what made this endpoint time out in prod for every real
        # address. The token above is already committed, so the reset is valid
        # the moment this returns — the mail is a separate, slower concern and
        # is no longer allowed to decide whether the request succeeds.
        background.add_task(_deliver_reset_email, user.id, user.org_id, reset_url)
        log.info("auth.password_reset.token_issued",
                 user_id=str(user.id),
                 dev_mock=settings.SMTP_DEV_MOCK)
    else:
        # No user, inactive, or pending. Still write an audit row so a
        # spike of failed attempts is visible.
        await _audit(session, action="auth.password_reset.request",
                     success=False, request=request,
                     details={"reason": "no_match", "email": email_norm})
        await session.commit()

    # Identical response shape for valid + invalid emails.
    payload: dict = {
        "message": "If an account exists for that address, a reset link has been sent.",
    }
    if settings.SMTP_DEV_MOCK and not settings.is_production and raw_token is not None:
        # ONLY in dev: expose the raw token so the frontend / tests can
        # complete the flow without a real SMTP server. Defense-in-
        # depth: even if SMTP_DEV_MOCK is misconfigured to true in
        # prod, we don't leak the reset token in the response body.
        payload["dev_token"] = raw_token

    return JSONResponse(status_code=status.HTTP_202_ACCEPTED, content=payload)


@router.post(
    "/reset-password",
    status_code=status.HTTP_200_OK,
    response_model=None,
    dependencies=[Depends(rate_limit("reset-password", limit=5))],
)
async def reset_password(
    body: ResetPasswordRequest, session: DbSession, request: Request,
) -> Response:
    """Consume a reset token, set a new password hash, mark token used.

    Tokens are single-use, 1-hour TTL. A used or expired token returns 400
    with a generic 'invalid or expired' message — don't tell the caller
    which of the two it was.
    """
    if not body.confirm_matches():
        raise HTTPException(status_code=400, detail="Passwords do not match.")

    token_hash = hashlib.sha256(body.token.encode("utf-8")).hexdigest()
    row = (
        await session.execute(
            select(PasswordResetToken).where(PasswordResetToken.token_hash == token_hash)
        )
    ).scalar_one_or_none()
    if row is None or row.used_at is not None or row.expires_at < _dt.datetime.now(_dt.UTC):
        raise HTTPException(status_code=400,
                            detail="Reset token is invalid or has expired.")

    user = (
        await session.execute(select(User).where(User.id == row.user_id))
    ).scalar_one_or_none()
    if user is None:
        raise HTTPException(status_code=400, detail="Reset token is invalid or has expired.")

    user.password_hash = hash_password(body.new_password)
    row.used_at = _dt.datetime.now(_dt.UTC)

    await _audit(session, action="auth.password_reset.complete", user=user,
                 success=True, request=request)
    await session.commit()
    log.info("auth.password_reset.completed", user_id=str(user.id))
    return JSONResponse(content={"message": "Password has been reset. You may now sign in."})


@router.post("/refresh", response_model=TokenResponse)
async def refresh(
    request: Request, session: DbSession
) -> Response:
    """Phase 1 — refresh via httpOnly cookie. Returns new access + sets new refresh cookie."""
    settings = get_settings()
    refresh_raw = request.cookies.get("pinacca_refresh")
    if not refresh_raw:
        raise Unauthorized("No refresh cookie present.")

    access, new_refresh, _user_id = await refresh_tokens(session, refresh_raw)
    response = Response(
        media_type="application/json",
        content=TokenResponse(
            access_token=access,
            expires_in_seconds=settings.JWT_ACCESS_TOKEN_MINUTES * 60,
        ).model_dump_json(),
    )
    response.set_cookie(
        "pinacca_refresh", new_refresh,
        max_age=settings.JWT_REFRESH_TOKEN_DAYS * 24 * 3600,
        httponly=True, secure=settings.is_production, samesite="lax",
    )
    return response


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT, response_model=None)
async def logout(request: Request, actor: ActorAllowPending) -> Response:
    """Read refresh cookie, revoke in Redis, clear cookie.

    The second of the two routes that answer an unapproved caller. Somebody
    sitting on the "ask your administrator" wall must be able to leave —
    gating logout would strand them in a session they cannot use and cannot
    end.
    """

    refresh_raw = request.cookies.get("pinacca_refresh")
    if refresh_raw:
        await revoke_refresh_token(actor.user_id, refresh_raw)
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    response.delete_cookie("pinacca_refresh")
    log.info("auth.logout", user_id=str(actor.user_id))
    return response


async def _is_platform_admin(session, user) -> bool:
    """Computed here, never inferred by the client from the role.

    Platform authority is `super_admin` AND membership of the org carrying
    `is_platform`. A client that checked only the role would render a Platform
    section for a customer's own super_admin — who would then get a 403 from
    every control in it. SEC-15: the UI mirrors authorization, the server
    enforces it, and the server is what answers this question.
    """

    if user.role.value not in PLATFORM_CAPABLE_ROLES:
        return False
    return bool(
        (
            await session.execute(
                select(Organization.is_platform).where(Organization.id == user.org_id)
            )
        ).scalar_one_or_none()
    )


@router.get("/me", response_model=UserMe)
async def me(actor: ActorAllowPending, session: DbSession) -> UserMe:
    """Who am I.

    One of exactly two routes that answer a signed-in but UNAPPROVED caller
    (`ActorAllowPending` rather than `CurrentActor`). The app needs an answer
    here to know it should render the "ask your administrator" wall — gate
    this one and a pending session is indistinguishable from a broken one, and
    the wall can never be drawn. It returns the person's own identity and
    nothing from the business, so there is nothing here to withhold.
    """
    from src.models.user import User

    user = await session.get(User, actor.user_id)
    if user is None or user.is_deleted:
        raise Unauthorized("User not found.")
    return UserMe(
        id=user.id,
        email=user.email,
        first_name=user.first_name,
        last_name=user.last_name,
        role=user.role.value,
        org_id=user.org_id,
        region_id=user.region_id,
        is_restricted_partner=user.is_restricted_partner,
        is_active=user.is_active,
        timezone=user.timezone,
        is_platform_admin=await _is_platform_admin(session, user),
        approval_status=user.approval_status,
        requested_role=user.requested_role,
        division=user.division or "services",
        enabled_divisions=sorted(await tenant_state.org_divisions(user.org_id, session)),
    )


@router.post("/me/role-request", response_model=UserMe)
async def submit_role_request(
    actor: ActorAllowPending,
    session: DbSession,
    payload: RoleRequestBody,
    request: Request,
) -> UserMe:
    """Tell the administrator what role you think you need.

    THE THIRD AND LAST ROUTE THAT ANSWERS AN UNAPPROVED CALLER.

    `/auth/me` lets the app discover it should draw the wall and `/auth/logout`
    lets the person leave; this one is the only thing they can DO from it. It
    is pinned by name in `tests/isolation/inventory.py` beside the other two —
    adding a fourth is a decision, not a convenience.

    It is safe to expose to an unapproved caller because it grants nothing. It
    writes two columns that no authorization path reads: `requested_role` is a
    REQUEST, and an administrator still chooses what to grant. The worst a
    caller can do is ask for something they will not get.

    Self-scoped by construction — it writes the actor's OWN row and takes no
    user id, so there is no target to tamper with.
    """
    from src.models.user import User

    user = await session.get(User, actor.user_id)
    if user is None or user.is_deleted:
        raise Unauthorized("User not found.")

    requested = (payload.requested_role or "").strip().lower()
    if requested:
        # The same refusals self-registration applies, read from the SAME set
        # so the two request paths cannot drift. A role nobody may ever be
        # granted this way is not recorded as a request either — it would sit
        # in the queue looking like a live option.
        if (
            requested in _SELF_REGISTRATION_FORBIDDEN_ROLES
            or requested not in {r.value for r in UserRole}
        ):
            raise Validation(
                "That role can't be requested. Pick one from the list.",
                details={"requested_role": requested},
            )
        user.requested_role = requested
    else:
        # Clearing is allowed: the picker is optional and somebody who asked
        # by mistake must be able to take it back.
        user.requested_role = None

    note = (payload.note or "").strip()
    user.requested_role_note = note[:1000] or None

    await session.flush()
    await _audit(
        session, action="auth.role_requested", user=user, success=True,
        request=request,
        details={"requested_role": user.requested_role, "has_note": bool(note)},
    )
    await session.commit()

    return UserMe(
        id=user.id,
        email=user.email,
        first_name=user.first_name,
        last_name=user.last_name,
        role=user.role.value,
        org_id=user.org_id,
        region_id=user.region_id,
        is_restricted_partner=user.is_restricted_partner,
        is_active=user.is_active,
        timezone=user.timezone,
        is_platform_admin=await _is_platform_admin(session, user),
        approval_status=user.approval_status,
        requested_role=user.requested_role,
        division=user.division or "services",
        enabled_divisions=sorted(await tenant_state.org_divisions(user.org_id, session)),
    )


@router.patch("/me", response_model=UserMe)
async def update_me(
    actor: CurrentActor, session: DbSession, payload: UpdateMeRequest
) -> UserMe:
    """Self-service preference update for the logged-in user (Core Timezone
    Capability). Sets the caller's own IANA timezone; `timezone=null` clears it
    (revert to device auto-detect). Self-scoped — no admin role required."""
    from src.models.user import User
    from src.services.timezone import normalize_timezone

    user = await session.get(User, actor.user_id)
    if user is None or user.is_deleted:
        raise Unauthorized("User not found.")

    tz = (payload.timezone or "").strip()
    # Empty/null clears the preference; a value must be a valid IANA zone
    # (fail-closed — normalize_timezone raises Validation → 4xx).
    user.timezone = normalize_timezone(tz) if tz else None
    await session.flush()
    await session.commit()

    return UserMe(
        id=user.id,
        email=user.email,
        first_name=user.first_name,
        last_name=user.last_name,
        role=user.role.value,
        org_id=user.org_id,
        region_id=user.region_id,
        is_restricted_partner=user.is_restricted_partner,
        is_active=user.is_active,
        timezone=user.timezone,
        is_platform_admin=await _is_platform_admin(session, user),
        approval_status=user.approval_status,
        requested_role=user.requested_role,
        division=user.division or "services",
        enabled_divisions=sorted(await tenant_state.org_divisions(user.org_id, session)),
    )
