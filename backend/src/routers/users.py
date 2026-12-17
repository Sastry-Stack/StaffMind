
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


_READ_ROLES = frozenset(
    {
        "sales_manager",
        "org_admin",
        "super_admin",
        "exec",
        "sales_ops",
        "marketing_lead",
        "delivery_pmo_user",
        "staffing_head",
    }
)


async def _region_grants(
    session: AsyncSession,
    org_id: uuid.UUID,
    user_ids: Sequence[uuid.UUID],
) -> dict[uuid.UUID, list[uuid.UUID]]:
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


@router.get("", response_model=list[UserDirectoryItem])
async def list_users(
    actor: CurrentActor,
    session: DbSession,
    role: Annotated[str | None, Query(description="Filter to a single role value")] = None,
    include_inactive: Annotated[bool, Query(description="Include is_active=False users")] = False,
    include_restricted: Annotated[bool, Query(description="Include restricted_partner users")] = False,
) -> list[UserDirectoryItem]:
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
    if actor.role not in DIVISION_SWITCH_ROLES:
        stmt = stmt.where(User.division == actor.access_policy.division)

    rows = (await session.execute(stmt)).scalars().all()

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
            approval_status=u.approval_status,
            data_scope=u.data_scope,
            access_region_count=grant_counts.get(u.id, 0),
            division=u.division,
            hire_date=u.hire_date,
            reports_to_user_id=u.reports_to_user_id,
        )
        for u in rows
    ]


_APPROVAL_ROLES = frozenset({"org_admin", "super_admin"})


@router.get("/pending", response_model=list[UserDetail])
async def list_pending_users(
    actor: CurrentActor,
    session: DbSession,
) -> list[UserDetail]:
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

    id: uuid.UUID
    name: str


@router.get("/share-targets", response_model=list[ShareTargetItem])
async def list_share_targets(
    actor: CurrentActor,
    session: DbSession,
    q: Annotated[str, Query(min_length=2, max_length=80)],
    limit: Annotated[int, Query(ge=1, le=25)] = 15,
) -> list[ShareTargetItem]:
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

    id: uuid.UUID
    name: str
    role: str


@router.get("/staffing-team", response_model=list[TeamMemberItem])
async def list_staffing_team(
    actor: CurrentActor,
    session: DbSession,
) -> list[TeamMemberItem]:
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
    if actor.role not in _READ_ROLES:
        raise PermissionDenied(
            f"The {humanize_role(actor.role)} role isn't permitted to read the user directory.",
            details={"required": sorted(_READ_ROLES)},
        )
    svc = UserManagementService(session, actor)
    user = await svc.get(user_id)
    return await _detail(session, actor.org_id, user)


@router.post("", response_model=UserDetail, status_code=status.HTTP_201_CREATED)
async def create_user(
    actor: CurrentActor,
    session: DbSession,
    payload: UserCreate,
) -> UserDetail:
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
    await tenant_state.clear_user_access_policy(user.id)
    return await _detail(session, actor.org_id, user)


@router.delete("/{user_id}", response_model=UserDetail)
async def deactivate_user(
    actor: CurrentActor,
    session: DbSession,
    user_id: uuid.UUID,
) -> UserDetail:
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
        return await _detail(session, actor.org_id, user)

    if payload.role is not None or payload.region_id is not None:
        svc = UserManagementService(session, actor)
        await svc.update(
            user_id,
            role=payload.role,
            region_id=payload.region_id,
        )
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
        user_id=actor.user_id,
        action="admin.user.approve",
        success=True,
        details={"target_user_id": str(user.id), "notes": payload.notes},
    ))
    await session.commit()
    await tenant_state.set_user_approval_state(user.id, _AS.APPROVED.value)
    return await _detail(session, actor.org_id, user)


@router.post("/{user_id}/reject", response_model=UserDetail)
async def reject_user(
    actor: CurrentActor,
    session: DbSession,
    user_id: uuid.UUID,
    payload: UserApprovalDecision,
) -> UserDetail:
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
    await tenant_state.set_user_approval_state(user.id, _AS.REJECTED.value)
    return await _detail(session, actor.org_id, user)
