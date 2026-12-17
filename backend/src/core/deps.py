
from __future__ import annotations

import uuid
from dataclasses import replace
from typing import Annotated

from fastapi import Depends, Header, Request
from sqlalchemy.ext.asyncio import AsyncSession

from src.core import tenant_state
from src.core.division import DIVISION_HEADER, DIVISION_LABELS, resolve_division, route_allowed
from src.core.exceptions import AccountPendingApproval, PermissionDenied, Unauthorized
from src.db.division_scope import set_session_division
from src.core.logging import get_logger, org_id_var, user_id_var
from src.core.security import decode_access_token
from src.db.session import get_db_session
from src.services.base import ActorContext, humanize_role

log = get_logger(__name__)


async def _resolve_actor(
    request: Request,
    session: AsyncSession,
    authorization: str | None,
) -> ActorContext:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise Unauthorized("Missing bearer token.")
    token = authorization.split(" ", 1)[1].strip()
    claims = decode_access_token(token)
    try:
        actor = ActorContext(
            org_id=uuid.UUID(claims["org"]),
            user_id=uuid.UUID(claims["sub"]),
            role=str(claims["role"]),
            region_id=uuid.UUID(claims["region"]),
            is_restricted_partner=bool(claims.get("rp", False)),
        )
    except (KeyError, ValueError) as e:
        raise Unauthorized("Token claims invalid.") from e

    denied = await tenant_state.org_denied_reason(actor.org_id, session)
    if denied is None:
        denied = await tenant_state.user_revoked_reason(actor.user_id)
    if denied is not None:
        log.info(
            "auth.session_refused",
            org_id=str(actor.org_id),
            user_id=str(actor.user_id),
            reason=denied,
        )
        raise Unauthorized("Your session is no longer valid. Please sign in again.")

    try:
        policy = await tenant_state.user_access_policy(actor.user_id, actor.org_id, session)
    except ValueError:
        log.error(
            "auth.division_unreadable",
            org_id=str(actor.org_id),
            user_id=str(actor.user_id),
        )
        raise Unauthorized("We couldn't sign you in. Contact your administrator.") from None
    if policy is None:
        log.error(
            "auth.access_policy_unresolved",
            org_id=str(actor.org_id),
            user_id=str(actor.user_id),
        )
        raise Unauthorized("Your session is no longer valid. Please sign in again.")

    enabled = await tenant_state.org_divisions(actor.org_id, session)
    division = resolve_division(
        actor.role, policy.division, request.headers.get(DIVISION_HEADER), enabled
    )
    if division is None:
        log.info(
            "auth.division_disabled",
            org_id=str(actor.org_id),
            user_id=str(actor.user_id),
            home=policy.division,
            enabled=sorted(enabled),
        )
        raise PermissionDenied(
            f"Your organisation doesn't have the {DIVISION_LABELS.get(policy.division, policy.division)} "
            "division turned on. Ask your administrator to move you to the division your "
            "organisation uses.",
            details={"division": policy.division, "code": "division_disabled"},
        )
    if division != policy.division:
        policy = replace(policy, division=division)
    set_session_division(session, division)
    if not route_allowed(division, actor.role, request.url.path):
        raise PermissionDenied(
            "This area is part of the Services StaffMind and isn't available in "
            "Talent Solutions.",
            details={"division": division, "code": "division_route_refused"},
        )
    actor = replace(actor, access_policy=policy)

    request.state.org_id = actor.org_id
    request.state.user_id = actor.user_id
    org_id_var.set(str(actor.org_id))
    user_id_var.set(str(actor.user_id))
    return actor


async def get_current_actor(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    authorization: Annotated[str | None, Header()] = None,
) -> ActorContext:
    actor = await _resolve_actor(request, session, authorization)

    reason = await tenant_state.user_approval_reason(actor.user_id, actor.org_id, session)
    if reason is not None:
        log.info(
            "auth.unapproved_actor_refused",
            org_id=str(actor.org_id),
            user_id=str(actor.user_id),
            reason=reason,
            path=request.url.path,
        )
        raise AccountPendingApproval(
            "Your account doesn't have a role assigned yet. "
            "Please ask your administrator to assign one."
        )
    return actor


async def get_actor_allow_pending(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    authorization: Annotated[str | None, Header()] = None,
) -> ActorContext:
    return await _resolve_actor(request, session, authorization)


CurrentActor = Annotated[ActorContext, Depends(get_current_actor)]
ActorAllowPending = Annotated[ActorContext, Depends(get_actor_allow_pending)]
DbSession = Annotated[AsyncSession, Depends(get_db_session)]


def require_role(*allowed: str):

    async def _check(actor: CurrentActor) -> ActorContext:
        if actor.role not in allowed:
            raise PermissionDenied(
                f"The {humanize_role(actor.role)} role isn't permitted for this action.",
                details={"required": list(allowed)},
            )
        return actor

    return _check


def require_one_of_roles(*allowed: str):
    return require_role(*allowed)
