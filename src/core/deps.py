"""FastAPI dependencies — current_user, require_role, scope filters.

Spec: §05.01, §08 personas-rbac-raci, §05.19 restricted-partner-isolation.
Iron Rule 4 enforcement at the route layer.
"""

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
    """Resolve the actor from the JWT. Sets request.state and context vars
    so logging + audit can attribute correctly.

    This is the IDENTITY half: who is calling, and is their tenant and
    principal still live. It deliberately does NOT answer "may they reach
    business data" — that is `get_current_actor` below, so that the two routes
    which must answer a signed-in-but-unapproved caller can ask for identity
    alone without also opening a hole for everything else.
    """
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

    # Live tenant + principal state (LIF-04, IAM-05, IAM-06).
    #
    # This is the ONLY place in the product where an actor is built from a
    # token, and 54 of 59 routers reach it, so one check here covers every
    # authenticated route. Before this, `org_id` came off the JWT and the
    # Organization row was never loaded — there was no point in the request
    # path where a suspended tenant could have been stopped.
    #
    # The refusal is deliberately identical for both cases and says nothing
    # about which one fired: "your tenant is suspended" and "your account was
    # disabled" are different facts, and telling an unauthenticated-ish caller
    # them apart is an enumeration oracle (IAM-14). The reason goes to the log.
    # The session is passed so a cache MISS can consult the database rather
    # than reading absence as permission. FastAPI resolves dependencies once
    # per request and 336 of 342 routes already depend on this session, so
    # this costs no additional connection — only a query, once per org per
    # cache TTL.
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

    # Per-user data access (the administrator's decision about THIS person).
    #
    # Resolved here rather than read off the token, and that is the whole point
    # of the feature. `region` IS a claim, which is why changing somebody's
    # region has never taken effect until their next sign-in — a setting that
    # has visibly been saved and is not in force. Narrowing a user's access is
    # a thing an administrator does *because something is wrong now*, so it has
    # to bite on the next request.
    #
    # The cost is one query per user per cache TTL, on the same session every
    # route already depends on — the same trade the approval gate below makes,
    # for the same reason.
    #
    # `None` means nobody could load the policy. There is no safe default to
    # substitute: assuming "unrestricted" would widen every narrowed user the
    # moment the lookup broke, which is precisely what an administrator used
    # this to prevent. So the session is refused, in the same words as every
    # other state refusal here (IAM-14 — the reason goes to the log).
    try:
        policy = await tenant_state.user_access_policy(actor.user_id, actor.org_id, session)
    except ValueError:
        # The stored division is not one this code knows (`normalize_division`).
        # Refused, never guessed: coercing it to Services used to be the
        # default, and since the Staffing roles joined the Services write sets
        # that would hand a corrupt row a full-route Services writer. Same
        # words as every other state refusal here — the reason goes to the log.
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

    # Business division (core/division.py) — the partition this request reads
    # and writes. The person's own division, unless they administer the whole
    # org and their client asked to look at the other one (the admin division
    # switcher). Pinned on the SESSION so `db/division_scope.py` filters every
    # ORM statement of this request, and stamps every row it creates, without
    # any service having to know divisions exist.
    #
    # Within the divisions the ORG has (migration 0112): the Platform Admin turns
    # Services and/or Talent Solutions on per org, and a division that is off
    # is refused here, for every route — so an org that bought one StaffMind cannot
    # reach the other, its administrators' switcher included.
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
            "StaffMind turned on. Ask your administrator to move you to the StaffMind your "
            "organisation uses.",
            details={"division": policy.division, "code": "division_disabled"},
        )
    if division != policy.division:
        policy = replace(policy, division=division)
    set_session_division(session, division)
    if not route_allowed(division, actor.role, request.url.path):
        # Deny by default: a Staffing actor reaches only the Staffing surface.
        raise PermissionDenied(
            "This area is part of the Services StaffMind and isn't available in "
            "Talent Solutions.",
            details={"division": division, "code": "division_route_refused"},
        )
    actor = replace(actor, access_policy=policy)

    # Wire context vars + request state (middleware reads request.state)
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
    """The actor, refused unless an administrator has granted them a role.

    THE APPROVAL GATE LIVES HERE, AND HERE IS WHY.

    A new identity from the directory arrives with no authority (see
    `auth_service.jit_provision_or_get`). It still gets a session, because the
    person needs to be told what to do about that — but a session must not be
    a key to the business data. This dependency is the one place that can say
    so once and have it hold everywhere: it is the ONLY place an actor is
    built from a token, and 54 of 59 routers reach it. The five that do not
    are `health`, `leads_inbound`, `platform_orgs` and `webhooks` — shared
    secret or separately gated, none of them serving a user session — and
    `tests/isolation/test_approval_gate.py` fails if that list ever grows.

    The refusal is deliberately deny-by-default: anything that is not
    `approved` is refused, so a status nobody has thought of yet (or a typo in
    a direct database write) refuses rather than admits.

    It is a 403 with a machine-readable code, NOT a 401: the token is valid
    and the client must not discard it or bounce to the sign-in screen. The
    person is signed in; they have no role yet.
    """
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
        # The reason goes to the log, not the caller (IAM-14). The client is
        # told only that no role has been assigned, which is the one thing the
        # person can actually act on.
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
    """Identity only — no approval gate. For the handful of routes that must
    answer a signed-in-but-unapproved caller.

    EXACTLY TWO ROUTES MAY USE THIS: `/auth/me`, so the app can learn that it
    should render the "ask your administrator" wall, and `/auth/logout`, so
    the person can leave. Both are pinned by
    `tests/isolation/test_approval_gate.py`; adding a third is a decision, not
    a convenience, and the test is there to make it one.

    Tenancy, suspension and revocation still apply — this relaxes the approval
    check alone.
    """
    return await _resolve_actor(request, session, authorization)


CurrentActor = Annotated[ActorContext, Depends(get_current_actor)]
#: Identity without the approval gate — see `get_actor_allow_pending`.
ActorAllowPending = Annotated[ActorContext, Depends(get_actor_allow_pending)]
DbSession = Annotated[AsyncSession, Depends(get_db_session)]


def require_role(*allowed: str):
    """Dependency factory — endpoint requires the caller to be in `allowed` roles."""

    async def _check(actor: CurrentActor) -> ActorContext:
        if actor.role not in allowed:
            raise PermissionDenied(
                f"The {humanize_role(actor.role)} role isn't permitted for this action.",
                details={"required": list(allowed)},
            )
        return actor

    return _check


def require_one_of_roles(*allowed: str):
    """Alias for clarity at call sites."""
    return require_role(*allowed)
