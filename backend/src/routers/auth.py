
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
    email: EmailStr
    password: str | None = None


log = get_logger(__name__)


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


_SSO_UNAVAILABLE = (
    "Single sign-on is not available for that account. Please contact your "
    "administrator."
)

_MFA_REQUIRED_ROLES = frozenset({
    "org_admin", "super_admin", "sales_manager",
})


def _role_requires_mfa(role: str) -> bool:
    return role in _MFA_REQUIRED_ROLES


@router.post("/sso/start", response_model=SsoStartResponse)
async def sso_start(session: DbSession, body: SsoStartRequest) -> SsoStartResponse:
    settings = get_settings()
    state = new_state()
    nonce = new_state()

    org = await resolve_org_by_email_domain(session, body.email)
    if org is None:
        log.info("sso.start_refused", reason="unknown_domain")
        raise Unauthorized(_SSO_UNAVAILABLE)

    if settings.ENTRA_DEV_MOCK:
        await bind_sso_state(state, org_id=org.id, nonce=nonce)
        url = f"{settings.ENTRA_REDIRECT_URI}?code=DEV_MOCK&state={state}"
        return SsoStartResponse(authorize_url=url, state=state)

    try:
        cfg = await entra_config_for_org(session, org.id)
    except IntegrationNotConfigured:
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
    bound = await consume_sso_state(state)
    if bound is None:
        raise Unauthorized(
            "Your sign-in session has expired or is invalid. Please try signing in again."
        )

    org_id = uuid.UUID(bound["org_id"]) if bound.get("org_id") else None

    if settings.ENTRA_DEV_MOCK and code == "DEV_MOCK":
        claims = dev_mock_user_claims()
    else:
        if org_id is None:
            log.warning("sso.callback_refused", reason="unbound_state")
            raise Unauthorized(_SSO_UNAVAILABLE)
        try:
            cfg = await entra_config_for_org(session, org_id)
        except IntegrationNotConfigured:
            log.warning("sso.callback_refused", reason="not_configured",
                        org_id=str(org_id))
            raise Unauthorized(_SSO_UNAVAILABLE) from None

        claims = await exchange_code(code, cfg=cfg, nonce=bound.get("nonce", ""))

        if claims.directory_id and claims.directory_id != cfg.tenant_id:
            log.warning(
                "sso.directory_mismatch", org_id=str(org_id),
                expected=cfg.tenant_id, got=claims.directory_id,
            )
            raise Unauthorized(_SSO_UNAVAILABLE)

    if claims.user_type == "Guest":
        raise Unauthorized("Guest accounts cannot sign in to this application.")

    bound_org = (
        await session.get(Organization, org_id) if org_id is not None else None
    )
    user = await jit_provision_or_get(session, claims, org=bound_org)
    if user.is_locked:
        raise Unauthorized("Account is locked.")
    if not user.is_active:
        raise Unauthorized("Account is deactivated.")
    if user.approval_status == ApprovalStatus.REJECTED.value:
        log.info("auth.sso_refused", user_id=str(user.id), reason="approval_rejected")
        raise Unauthorized("Your account has been rejected. Contact an administrator.")

    access, refresh = await issue_tokens(user)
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
    settings = get_settings()
    email_norm = body.email.strip().lower()

    _login_org, existing = await resolve_user_for_local_login(session, email_norm)

    if existing is not None:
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

        if existing.password_hash:
            if not body.password or not verify_password(body.password, existing.password_hash):
                await _audit(session, action="auth.login.fail", user=existing,
                             success=False, request=request,
                             details={"reason": "bad_password"})
                await session.commit()
                raise Unauthorized("Invalid email or password.")
        else:
            if not (
                (settings.ENTRA_DEV_MOCK or settings.DEV_ALLOW_PASSWORDLESS_LOGIN)
                and not settings.is_production
            ):
                raise Unauthorized(
                    "This account has no local password. Sign in via SSO instead."
                )

        user = existing

    else:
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


_SELF_REGISTRATION_FORBIDDEN_ROLES = frozenset({
    "super_admin",
    "delivery_pmo_system",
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
    if not body.confirm_matches():
        raise HTTPException(status_code=400, detail="Passwords do not match.")

    email_norm = body.email.strip().lower()

    existing_email = (
        await session.execute(select(User).where(User.email == email_norm))
    ).scalar_one_or_none()
    if existing_email is not None:
        await _audit(session, action="auth.register",
                     success=False, request=request,
                     details={"reason": "email_exists", "email": email_norm})
        await session.commit()
        raise HTTPException(
            status_code=409,
            detail="An account with this email is already registered. "
                   "Try signing in, or use 'Forgot password' to reset.",
        )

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
    if body.username and await username_taken_in_org(
        session, org_id=org.id, username=body.username
    ):
        raise HTTPException(
            status_code=409, detail="That username is taken. Please choose another.",
        )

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

    parts = body.full_name.strip().split(maxsplit=1)
    first_name = parts[0]
    last_name = parts[1] if len(parts) > 1 else "—"

    requested = body.requested_role.strip().lower()
    if requested in _SELF_REGISTRATION_FORBIDDEN_ROLES or requested not in {r.value for r in UserRole}:
        role_assigned = UserRole.SALES_REP.value
    else:
        role_assigned = requested

    is_restricted = role_assigned == UserRole.RESTRICTED_PARTNER.value

    user = User(
        id=uuid.uuid4(),
        org_id=org.id,
        email=email_norm,
        entra_object_id=None,
        first_name=first_name,
        last_name=last_name,
        role=role_assigned,
        region_id=region.id,
        is_active=False,
        is_locked=False,
        is_restricted_partner=is_restricted,
        password_hash=hash_password(body.password),
        username=body.username,
        mobile_number=body.mobile_number,
        department=body.department,
        job_title=body.job_title,
        work_location=body.work_location,
        approval_status=ApprovalStatus.PENDING.value,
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


_RESET_EMAIL_TIMEOUT_S = 60.0


async def _deliver_reset_email(
    user_id: uuid.UUID, org_id: uuid.UUID, reset_url: str
) -> None:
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
            await session.commit()
        log.info("auth.password_reset.email_sent", user_id=str(user_id))
    except Exception as exc:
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
    settings = get_settings()
    email_norm = body.email.strip().lower()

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
        base_url = (
            settings.FRONTEND_BASE_URL
            or (settings.cors_origins_list[0] if settings.cors_origins_list else "")
        ).rstrip("/")
        reset_url = f"{base_url}/reset-password?token={raw_token}"
        background.add_task(_deliver_reset_email, user.id, user.org_id, reset_url)
        log.info("auth.password_reset.token_issued",
                 user_id=str(user.id),
                 dev_mock=settings.SMTP_DEV_MOCK)
    else:
        await _audit(session, action="auth.password_reset.request",
                     success=False, request=request,
                     details={"reason": "no_match", "email": email_norm})
        await session.commit()

    payload: dict = {
        "message": "If an account exists for that address, a reset link has been sent.",
    }
    if settings.SMTP_DEV_MOCK and not settings.is_production and raw_token is not None:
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

    refresh_raw = request.cookies.get("pinacca_refresh")
    if refresh_raw:
        await revoke_refresh_token(actor.user_id, refresh_raw)
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    response.delete_cookie("pinacca_refresh")
    log.info("auth.logout", user_id=str(actor.user_id))
    return response


async def _is_platform_admin(session, user) -> bool:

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
    from src.models.user import User

    user = await session.get(User, actor.user_id)
    if user is None or user.is_deleted:
        raise Unauthorized("User not found.")

    requested = (payload.requested_role or "").strip().lower()
    if requested:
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
    from src.models.user import User
    from src.services.timezone import normalize_timezone

    user = await session.get(User, actor.user_id)
    if user is None or user.is_deleted:
        raise Unauthorized("User not found.")

    tz = (payload.timezone or "").strip()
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
