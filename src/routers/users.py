"""Users directory + management routes.

Two surfaces in one router:

1.  Directory listing (GET /, GET /{id}) -- V&R Closure #2 (FR-T-03 Must).
    Read-only listing used by the Sales Pairings dialog pickers and the
    Settings -> Users admin table. Role-gated to leadership / ops.

2.  Management (POST /, PATCH /{id}, DELETE /{id}) -- Settings -> Users
    admin surface. Role-gated to ``org_admin`` / ``super_admin`` only.
    Implementation lives in ``UserManagementService`` (see service
    docstring for role-grant policy and self-escalation guards).

Iron Rule 4: tenancy via actor.org_id throughout. No region scope on this
directory -- sales_manager+ may need to pair across regions (US sales rep
paired with IN pre-sales is a documented sister-co pattern, V&R 7.2).
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from typing import Annotated

from fastapi import APIRouter, Query, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core import tenant_state
from src.core.deps import CurrentActor, DbSession
from src.core.division import DIVISION_SWITCH_ROLES
from src.core.exceptions import PermissionDenied
from pydantic import BaseModel

from src.models.user import User, UserRegion, UserRole
from src.schemas.users import (
    UserApprovalDecision,
    UserCreate,
    UserDetail,
    UserDirectoryItem,
    UserUpdate,
)
from src.services.base import humanize_role
from src.services.user_management_service import UserManagementService

router = APIRouter(prefix="/api/v1/users", tags=["users"])


#: Roles allowed to read the user directory (admin Users tab + Pairings pickers).
#: Backend-canonical names only -- frontend ROLE_GATES match these.
_READ_ROLES = frozenset(
    {
        "sales_manager",
        "org_admin",
        "super_admin",
        "exec",
        "sales_ops",
        "marketing_lead",
        "delivery_pmo_user",
        # Staffing's manager reassigns leads and requirements, so needs the
        # owner picker. They see their OWN division's people only (below).
        "staffing_head",
    }
)


async def _region_grants(
    session: AsyncSession,
    org_id: uuid.UUID,
    user_ids: Sequence[uuid.UUID],
) -> dict[uuid.UUID, list[uuid.UUID]]:
    """Per-user region grants, in one query for however many users are asked
    about. A user with no grants is absent from the result, and absent means
    EVERY region (core/access_policy.py) — never none."""
    if not user_ids:
        return {}
    rows = await session.execute(
        select(UserRegion.user_id, UserRegion.region_id)
        .where(UserRegion.org_id == org_id)
        .where(UserRegion.user_id.in_(list(user_ids)))
    )
    out: dict[uuid.UUID, list[uuid.UUID]] = {}
    for user_id, region_id in rows.all():
        out.setdefault(user_id, []).append(region_id)
    return out


async def _detail(
    session: AsyncSession, org_id: uuid.UUID, user: User
) -> UserDetail:
    """`_to_detail` for one user, with their region grants loaded."""
    grants = await _region_grants(session, org_id, [user.id])
    return _to_detail(user, grants.get(user.id, []))


def _to_detail(u: User, access_region_ids: list[uuid.UUID] | None = None) -> UserDetail:
    return UserDetail(
        id=u.id,
        email=u.email,
        first_name=u.first_name,
        last_name=u.last_name,
        full_name=u.full_name,
        role=u.role.value if hasattr(u.role, "value") else str(u.role),
        region_id=u.region_id,
        is_active=u.is_active,
        is_locked=u.is_locked,
        is_restricted_partner=u.is_restricted_partner,
        username=u.username,
        mobile_number=u.mobile_number,
        department=u.department,
        job_title=u.job_title,
        work_location=u.work_location,
        approval_status=u.approval_status,
        approval_notes=u.approval_notes,
        requested_role=u.requested_role,
        requested_role_note=u.requested_role_note,
        data_scope=u.data_scope,
        access_region_ids=list(access_region_ids or []),
        division=u.division,
        hire_date=u.hire_date,
        reports_to_user_id=u.reports_to_user_id,
    )


# ---------------------------------------------------------------------- read


@router.get("", response_model=list[UserDirectoryItem])
async def list_users(
    actor: CurrentActor,
    session: DbSession,
    role: Annotated[str | None, Query(description="Filter to a single role value")] = None,
    include_inactive: Annotated[bool, Query(description="Include is_active=False users")] = False,
    include_restricted: Annotated[bool, Query(description="Include restricted_partner users")] = False,
) -> list[UserDirectoryItem]:
    """List users in this org.

    By default returns only active, non-restricted users (the original
    picker contract). Admins managing users via Settings -> Users can pass
    ``include_inactive=true`` and ``include_restricted=true`` to see the
    full roster.
    """
    if actor.role not in _READ_ROLES:
        raise PermissionDenied(
            f"The {humanize_role(actor.role)} role isn't permitted to read the user directory.",
            details={"required": sorted(_READ_ROLES)},
        )

    stmt = (
        select(User)
        .where(User.org_id == actor.org_id)
        .order_by(User.first_name, User.last_name)
    )
    if not include_inactive:
        stmt = stmt.where(User.is_active.is_(True))
    if not include_restricted:
        stmt = stmt.where(User.is_restricted_partner.is_(False))
    if role:
        stmt = stmt.where(User.role == role)
    # DIVISION. Administrators see the whole roster (Settings → Users manages
    # both divisions). Everybody else sees only the people of the division
    # they are working in — a Services manager's owner picker must not offer
    # a recruiter, who could never open the record they were handed.
    if actor.role not in DIVISION_SWITCH_ROLES:
        stmt = stmt.where(User.division == actor.access_policy.division)

    rows = (await session.execute(stmt)).scalars().all()

    # Region-grant counts for the whole page in ONE query rather than one per
    # row. A user with no grants is simply absent from this mapping, and absent
    # means EVERY region (core/access_policy.py) — which is why the default
    # below is 0, and why the roster must render 0 as "All regions" rather than
    # as a number.
    grant_counts: dict[uuid.UUID, int] = {}
    if rows:
        counts = await session.execute(
            select(UserRegion.user_id, func.count(UserRegion.id))
            .where(UserRegion.org_id == actor.org_id)
            .where(UserRegion.user_id.in_([u.id for u in rows]))
            .group_by(UserRegion.user_id)
        )
        grant_counts = {uid: n for uid, n in counts.all()}

    return [
        UserDirectoryItem(
            id=u.id,
            email=u.email,
            first_name=u.first_name,
            last_name=u.last_name,
            full_name=u.full_name,
            role=u.role.value if hasattr(u.role, "value") else str(u.role),
            region_id=u.region_id,
            is_active=u.is_active,
            # NEVER OMIT THIS. `UserDirectoryItem.approval_status` defaults to
            # "approved", so leaving it out does not produce an empty value —
            # it produces a CONFIDENT WRONG one. The Pending Approvals badge
            # counts rows where this is 'pending' and therefore read 0 while
            # the queue beneath it listed a real person waiting.
            #
            # It was invisible until directory-provisioned users started
            # arriving unapproved-but-active: before that, every pending user
            # was also `is_active=False` and the filter above hid them, so the
            # badge counted nothing because there was nothing in `rows` to
            # count.
            approval_status=u.approval_status,
            # Same trap as `approval_status` above, and the same instruction:
            # both default to the UNRESTRICTED answer, so omitting them here
            # would not blank the roster — it would report every narrowed user
            # as organisation-wide, confidently and wrongly.
            data_scope=u.data_scope,
            access_region_count=grant_counts.get(u.id, 0),
            division=u.division,
            hire_date=u.hire_date,
            reports_to_user_id=u.reports_to_user_id,
        )
        for u in rows
    ]


#: Roles allowed to approve / reject pending self-registered users. Tighter
#: than _READ_ROLES — this is a privilege-grant action.
_APPROVAL_ROLES = frozenset({"org_admin", "super_admin"})


# IMPORTANT: this literal path MUST be declared before `/{user_id}` below,
# or FastAPI's first-match routing parses "pending" as a uuid and 422s.
@router.get("/pending", response_model=list[UserDetail])
async def list_pending_users(
    actor: CurrentActor,
    session: DbSession,
) -> list[UserDetail]:
    """Return every user in approval_status='pending' for this org.

    Powers the Settings → Users → Pending Approvals sub-tab.
    """
    if actor.role not in _APPROVAL_ROLES:
        raise PermissionDenied(
            f"The {humanize_role(actor.role)} role isn't permitted to view the approval queue.",
            details={"required": sorted(_APPROVAL_ROLES)},
        )
    from src.models.user import ApprovalStatus as _AS
    stmt = (
        select(User)
        .where(User.org_id == actor.org_id)
        .where(User.approval_status == _AS.PENDING.value)
        .order_by(User.created_at.asc())
    )
    rows = (await session.execute(stmt)).scalars().all()
    grants = await _region_grants(session, actor.org_id, [u.id for u in rows])
    return [_to_detail(u, grants.get(u.id, [])) for u in rows]


class ShareTargetItem(BaseModel):
    """A person a view may be shared with. ID AND DISPLAY NAME, NOTHING ELSE.

    Deliberately not `UserDirectoryItem`: that carries email, role and active
    state and is gated to manager-class roles. Sharing a view needs none of
    those, and reusing the richer shape here would quietly hand every rep the
    roster the gate exists to protect.
    """

    id: uuid.UUID
    name: str


@router.get("/share-targets", response_model=list[ShareTargetItem])
async def list_share_targets(
    actor: CurrentActor,
    session: DbSession,
    q: Annotated[str, Query(min_length=2, max_length=80)],
    limit: Annotated[int, Query(ge=1, le=25)] = 15,
) -> list[ShareTargetItem]:
    """People this actor can share a saved view with.

    OPEN TO ALL ROLES, at the org's instruction (2026-11-18: "all roles should
    be able to share views to everyone"). The admin directory above stays
    exactly as gated as it was — this is the narrowest thing that makes
    sharing possible, and it is narrow on purpose:

      * SEARCH ONLY. `q` has a two-character minimum, so there is no
        browse-the-roster call. You can confirm a name you already know; you
        cannot enumerate the company.
      * ID AND NAME ONLY. No email, no role, no active flag. A share needs a
        recipient, not a profile.
      * Capped at 25.

    Stated plainly because it IS a change: before this, a sales_rep could not
    learn that a colleague exists from any endpoint. That follows from the
    decision to let every role share, and it is the price of it.

    Excluded: yourself (sharing with yourself is a no-op the UI should not
    offer), inactive users, and `restricted_partner` — an external,
    account-scoped actor is not a destination for the org's internal views,
    the same carve-out the importer makes.
    """
    term = f"%{q.strip().lower()}%"
    rows = (
        await session.execute(
            select(User)
            .where(User.org_id == actor.org_id)
            .where(User.is_deleted.is_(False))
            .where(User.is_active.is_(True))
            .where(User.id != actor.user_id)
            .where(User.role != UserRole.RESTRICTED_PARTNER)
            .where(
                func.lower(User.first_name).like(term)
                | func.lower(User.last_name).like(term)
                | func.lower(
                    func.concat(User.first_name, " ", User.last_name)
                ).like(term)
            )
            .order_by(User.first_name, User.last_name)
            .limit(limit)
        )
    ).scalars().all()

    return [
        ShareTargetItem(
            id=u.id,
            name=f"{u.first_name or ''} {u.last_name or ''}".strip() or "—",
        )
        for u in rows
    ]


class TeamMemberItem(BaseModel):
    """A colleague in the caller's own division — for owner pickers."""

    id: uuid.UUID
    name: str
    role: str


@router.get("/staffing-team", response_model=list[TeamMemberItem])
async def list_staffing_team(
    actor: CurrentActor,
    session: DbSession,
) -> list[TeamMemberItem]:
    """Active people of the STAFFING division — who a Staffing lead or
    requirement may be assigned to.

    Open to every Staffing role, unlike the admin directory above: assigning
    work to a colleague is part of every Staffing role's day, and this returns
    nothing beyond a name and a role. Administrators are included because they
    may own either division's records.
    """
    from src.core.division import STAFFING, STAFFING_ROLES

    if actor.access_policy.division != STAFFING:
        raise PermissionDenied(
            "The team list is only available in Talent Solutions.",
        )
    rows = (
        await session.execute(
            select(User)
            .where(User.org_id == actor.org_id)
            .where(User.is_deleted.is_(False))
            .where(User.is_active.is_(True))
            .where(User.division == STAFFING)
            .where(User.role.in_([UserRole(r) for r in sorted(STAFFING_ROLES)]))
            .order_by(User.first_name, User.last_name)
        )
    ).scalars().all()
    return [
        TeamMemberItem(
            id=u.id,
            name=f"{u.first_name or ''} {u.last_name or ''}".strip() or u.email,
            role=u.role.value,
        )
        for u in rows
    ]


@router.get("/{user_id}", response_model=UserDetail)
async def get_user(
    actor: CurrentActor,
    session: DbSession,
    user_id: uuid.UUID,
) -> UserDetail:
    """Read a single user (admin / leadership view)."""
    if actor.role not in _READ_ROLES:
        raise PermissionDenied(
            f"The {humanize_role(actor.role)} role isn't permitted to read the user directory.",
            details={"required": sorted(_READ_ROLES)},
        )
    svc = UserManagementService(session, actor)
    user = await svc.get(user_id)
    return await _detail(session, actor.org_id, user)


# ---------------------------------------------------------------------- write


@router.post("", response_model=UserDetail, status_code=status.HTTP_201_CREATED)
async def create_user(
    actor: CurrentActor,
    session: DbSession,
    payload: UserCreate,
) -> UserDetail:
    """Create a new user in this org. Role-gated to org_admin / super_admin.

    Role-grant policy:
      * Only super_admin may grant ``super_admin`` or ``delivery_pmo_system``.
      * All other roles may be granted by org_admin.
    """
    svc = UserManagementService(session, actor)
    user = await svc.create(
        email=payload.email,
        first_name=payload.first_name,
        last_name=payload.last_name,
        role=payload.role,
        region_id=payload.region_id,
        is_restricted_partner=payload.is_restricted_partner,
        username=payload.username,
        mobile_number=payload.mobile_number,
        department=payload.department,
        job_title=payload.job_title,
        work_location=payload.work_location,
        password=payload.password,
        data_scope=payload.data_scope,
        access_region_ids=payload.access_region_ids,
        division=payload.division,
    )
    if payload.hire_date is not None or payload.reports_to_user_id is not None:
        user = await svc.set_ramp_profile(
            user.id,
            hire_date=payload.hire_date,
            reports_to_user_id=payload.reports_to_user_id,
            fields={"hire_date", "reports_to_user_id"},
        )
    return await _detail(session, actor.org_id, user)


@router.patch("/{user_id}", response_model=UserDetail)
async def update_user(
    actor: CurrentActor,
    session: DbSession,
    user_id: uuid.UUID,
    payload: UserUpdate,
) -> UserDetail:
    """Update a user. None-valued fields are left alone.

    Self-edit guards:
      * You cannot change your own role.
      * You cannot deactivate yourself.

    `email` IS editable here (2026-08-17). It is the sign-in address, so changing
    it changes how that person logs in — deliberately allowed, because without it
    an admin had no in-app way to fix a wrong address and the only recourse was a
    direct database UPDATE. The service refuses a duplicate within the org and
    audits the before/after.
    """
    svc = UserManagementService(session, actor)
    user = await svc.update(
        user_id,
        first_name=payload.first_name,
        last_name=payload.last_name,
        email=payload.email,
        role=payload.role,
        region_id=payload.region_id,
        is_active=payload.is_active,
        is_locked=payload.is_locked,
        is_restricted_partner=payload.is_restricted_partner,
        mobile_number=payload.mobile_number,
        department=payload.department,
        job_title=payload.job_title,
        work_location=payload.work_location,
        password=payload.password,
        data_scope=payload.data_scope,
        access_region_ids=payload.access_region_ids,
        division=payload.division,
    )
    ramp_fields = payload.model_fields_set & {"hire_date", "reports_to_user_id"}
    if ramp_fields:
        user = await svc.set_ramp_profile(
            user_id,
            hire_date=payload.hire_date,
            reports_to_user_id=payload.reports_to_user_id,
            fields=ramp_fields,
        )
    await session.commit()
    # Drop the cached policy so this user's NEXT request re-reads it, rather
    # than running on the old one for up to the cache TTL. Narrowing somebody's
    # access is usually done because something is wrong now; an hour of grace
    # would defeat the point.
    #
    # CLEARED, not published. Publishing would mean writing a value into the
    # cache, and a cache that can advertise a policy the database did not keep
    # is a cache that can grant access nobody approved. Clearing has no such
    # failure mode: the worst case is one extra query. Done after the commit
    # for the same reason the approval publish below is.
    await tenant_state.clear_user_access_policy(user.id)
    return await _detail(session, actor.org_id, user)


@router.delete("/{user_id}", response_model=UserDetail)
async def deactivate_user(
    actor: CurrentActor,
    session: DbSession,
    user_id: uuid.UUID,
) -> UserDetail:
    """Deactivate a user (soft -- sets is_active=False). Idempotent."""
    svc = UserManagementService(session, actor)
    user = await svc.deactivate(user_id)
    return await _detail(session, actor.org_id, user)


@router.post("/{user_id}/approve", response_model=UserDetail)
async def approve_user(
    actor: CurrentActor,
    session: DbSession,
    user_id: uuid.UUID,
    payload: UserApprovalDecision,
) -> UserDetail:
    """Approve a pending user.

    Side effects on the user row:
      - approval_status → 'approved'
      - is_active → True (the registration path leaves this False)
      - approval_decided_by → actor.user_id
      - approval_decided_at → now()
      - approval_notes → payload.notes (optional)
      - If payload.role is set, role is overridden (subject to grant rules
        inside UserManagementService.update).
      - If payload.region_id is set, region is overridden likewise.

    Audit row written to user_access_logs.
    """
    if actor.role not in _APPROVAL_ROLES:
        raise PermissionDenied(
            f"The {humanize_role(actor.role)} role isn't permitted to approve users.",
            details={"required": sorted(_APPROVAL_ROLES)},
        )

    import datetime as _dt

    from src.models.user import ApprovalStatus as _AS
    from src.models.user import UserAccessLog as _Log

    user = (
        await session.execute(select(User).where(User.id == user_id))
    ).scalar_one_or_none()
    if user is None or user.org_id != actor.org_id:
        raise PermissionDenied("User not found in this organization.")

    if user.approval_status == _AS.APPROVED.value:
        # Idempotent — return the existing row instead of erroring.
        return await _detail(session, actor.org_id, user)

    # Optional role / region override via the approval action.
    if payload.role is not None or payload.region_id is not None:
        svc = UserManagementService(session, actor)
        await svc.update(
            user_id,
            role=payload.role,
            region_id=payload.region_id,
        )
        # Reload after the update.
        user = (
            await session.execute(select(User).where(User.id == user_id))
        ).scalar_one()

    user.approval_status = _AS.APPROVED.value
    user.is_active = True
    user.approval_decided_by = actor.user_id
    user.approval_decided_at = _dt.datetime.now(_dt.UTC)
    user.approval_notes = payload.notes

    session.add(_Log(
        id=uuid.uuid4(),
        org_id=actor.org_id,
        user_id=actor.user_id,            # who DID the approve
        action="admin.user.approve",
        success=True,
        details={"target_user_id": str(user.id), "notes": payload.notes},
    ))
    await session.commit()
    # Publish the decision so every instance sees it NOW. Without this the
    # person keeps meeting the "ask your administrator" wall for up to the
    # state-cache TTL after being approved, which reads as the approval not
    # having worked. Done after commit, so the cache can never advertise an
    # approval the database did not keep.
    await tenant_state.set_user_approval_state(user.id, _AS.APPROVED.value)
    return await _detail(session, actor.org_id, user)


@router.post("/{user_id}/reject", response_model=UserDetail)
async def reject_user(
    actor: CurrentActor,
    session: DbSession,
    user_id: uuid.UUID,
    payload: UserApprovalDecision,
) -> UserDetail:
    """Reject a pending user.

    Side effects:
      - approval_status → 'rejected'
      - is_active → False
      - approval_decided_by → actor.user_id
      - approval_decided_at → now()
      - approval_notes → payload.notes (optional but recommended)

    The user row stays in the database so the email cannot be re-used to
    register again. Admin can later re-approve or hard-delete.
    """
    if actor.role not in _APPROVAL_ROLES:
        raise PermissionDenied(
            f"The {humanize_role(actor.role)} role isn't permitted to reject users.",
            details={"required": sorted(_APPROVAL_ROLES)},
        )

    import datetime as _dt

    from src.models.user import ApprovalStatus as _AS
    from src.models.user import UserAccessLog as _Log

    user = (
        await session.execute(select(User).where(User.id == user_id))
    ).scalar_one_or_none()
    if user is None or user.org_id != actor.org_id:
        raise PermissionDenied("User not found in this organization.")

    user.approval_status = _AS.REJECTED.value
    user.is_active = False
    user.approval_decided_by = actor.user_id
    user.approval_decided_at = _dt.datetime.now(_dt.UTC)
    user.approval_notes = payload.notes

    session.add(_Log(
        id=uuid.uuid4(),
        org_id=actor.org_id,
        user_id=actor.user_id,
        action="admin.user.reject",
        success=True,
        details={"target_user_id": str(user.id), "notes": payload.notes},
    ))
    await session.commit()
    # A rejection must bite immediately, not within the cache TTL.
    await tenant_state.set_user_approval_state(user.id, _AS.REJECTED.value)
    return await _detail(session, actor.org_id, user)
