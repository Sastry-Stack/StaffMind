
from __future__ import annotations

import uuid

from fastapi import APIRouter, status
from sqlalchemy import func, select

from src.core.deps import CurrentActor, DbSession
from src.core.exceptions import Conflict, NotFound, PermissionDenied
from src.models.account import Account
from src.models.audit_log import AuditLog
from src.models.lead import Lead
from src.models.opportunity import Opportunity
from src.models.region import Region
from src.models.user import User, UserRegion
from src.schemas.region import RegionCreate, RegionResponse, RegionUpdate
from src.services.base import REGION_CREATE_ROLES, TenantScopedService, humanize_role
from src.services.org_provisioning_service import ensure_default_regions

router = APIRouter(prefix="/api/v1/regions", tags=["regions"])

_WRITE_ROLES: frozenset[str] = frozenset({"org_admin", "super_admin"})
_CREATE_ROLES: frozenset[str] = frozenset(REGION_CREATE_ROLES)


def _to_response(r: Region) -> RegionResponse:
    return RegionResponse(
        id=r.id,
        code=r.code,
        name=r.name,
        default_currency=r.default_currency,
        is_active=r.is_active,
    )


@router.get("", response_model=list[RegionResponse])
async def list_regions(
    actor: CurrentActor, session: DbSession
) -> list[RegionResponse]:
    await ensure_default_regions(session, actor.org_id)
    stmt = (
        select(Region)
        .where(Region.org_id == actor.org_id)
        .order_by(Region.code)
    )
    scope = TenantScopedService(session, actor)
    if scope.is_region_scoped:
        stmt = stmt.where(scope.region_predicate(Region.id))
    rows = (await session.execute(stmt)).scalars().all()
    return [_to_response(r) for r in rows]


@router.post("", response_model=RegionResponse, status_code=status.HTTP_201_CREATED)
async def create_region(
    actor: CurrentActor,
    session: DbSession,
    body: RegionCreate,
) -> RegionResponse:
    if actor.role not in _CREATE_ROLES:
        raise PermissionDenied(
            f"The {humanize_role(actor.role)} role isn't permitted to add a "
            "region.",
            details={"actor_role": actor.role, "required_any_of": sorted(_CREATE_ROLES)},
        )
    if actor.access_policy.restricts_regions:
        raise PermissionDenied(
            "Your access is limited to specific regions, so a region you "
            "created would be one you could not file anything under. Ask an "
            "administrator to add it.",
            details={"actor_role": actor.role},
        )
    existing = (
        await session.execute(
            select(Region)
            .where(Region.org_id == actor.org_id)
            .where(Region.code == body.code)
        )
    ).scalar_one_or_none()
    if existing is not None:
        raise Conflict(
            f"A region with code '{body.code}' already exists.",
            details={"code": body.code},
        )
    row = Region(
        org_id=actor.org_id,
        code=body.code,
        name=body.name,
        default_currency=body.default_currency,
        is_active=body.is_active,
    )
    session.add(row)
    await session.flush()
    session.add(
        AuditLog(
            org_id=actor.org_id,
            user_id=actor.user_id,
            action="region.created",
            entity_type="regions",
            entity_id=row.id,
            context={
                "code": row.code,
                "name": row.name,
                "default_currency": row.default_currency,
            },
        )
    )
    await session.flush()
    return _to_response(row)


@router.patch("/{row_id}", response_model=RegionResponse)
async def update_region(
    actor: CurrentActor,
    session: DbSession,
    row_id: uuid.UUID,
    body: RegionUpdate,
) -> RegionResponse:
    if actor.role not in _WRITE_ROLES:
        raise PermissionDenied(
            "Editing regions requires org_admin or super_admin role.",
            details={"actor_role": actor.role, "required_any_of": sorted(_WRITE_ROLES)},
        )
    row = (
        await session.execute(
            select(Region)
            .where(Region.org_id == actor.org_id)
            .where(Region.id == row_id)
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFound("Region not found.")

    prior = {
        "name": row.name,
        "default_currency": row.default_currency,
        "is_active": row.is_active,
    }
    changed: dict[str, object] = {}

    if body.name is not None and body.name != row.name:
        changed["name"] = body.name
        row.name = body.name
    if body.default_currency is not None and body.default_currency != row.default_currency:
        changed["default_currency"] = body.default_currency
        row.default_currency = body.default_currency
    if body.is_active is not None and body.is_active != row.is_active:
        changed["is_active"] = body.is_active
        row.is_active = body.is_active

    if changed:
        session.add(
            AuditLog(
                org_id=actor.org_id,
                user_id=actor.user_id,
                action="region.updated",
                entity_type="regions",
                entity_id=row.id,
                context={
                    "code": row.code,
                    "changed": changed,
                    "prior": {k: prior[k] for k in changed.keys()},
                },
            )
        )
        await session.flush()

    return _to_response(row)


@router.delete("/{row_id}", status_code=status.HTTP_204_NO_CONTENT, response_model=None)
async def delete_region(
    actor: CurrentActor,
    session: DbSession,
    row_id: uuid.UUID,
) -> None:
    if actor.role not in _WRITE_ROLES:
        raise PermissionDenied(
            "Deleting regions requires org_admin or super_admin role.",
            details={"actor_role": actor.role, "required_any_of": sorted(_WRITE_ROLES)},
        )
    row = (
        await session.execute(
            select(Region)
            .where(Region.org_id == actor.org_id)
            .where(Region.id == row_id)
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFound("Region not found.")

    counts: dict[str, int] = {}
    samples: dict[str, list[dict[str, str]]] = {}
    for entity_name, model, label_attr in (
        ("accounts", Account, "name"),
        ("leads", Lead, "subject"),
        ("opportunities", Opportunity, "name"),
        ("users", User, "email"),
    ):
        cnt = (
            await session.execute(
                select(func.count()).select_from(model)
                .where(model.org_id == actor.org_id)
                .where(model.region_id == row.id)
            )
        ).scalar_one()
        counts[entity_name] = int(cnt)
        if cnt:
            label_col = getattr(model, label_attr)
            rows = (
                await session.execute(
                    select(model.id, label_col)
                    .where(model.org_id == actor.org_id)
                    .where(model.region_id == row.id)
                    .limit(10)
                )
            ).all()
            samples[entity_name] = [{"id": str(r[0]), "label": str(r[1])} for r in rows]

    grant_rows = (
        await session.execute(
            select(User.id, User.email)
            .join(UserRegion, UserRegion.user_id == User.id)
            .where(UserRegion.org_id == actor.org_id)
            .where(UserRegion.region_id == row.id)
            .limit(10)
        )
    ).all()
    grant_count = (
        await session.execute(
            select(func.count())
            .select_from(UserRegion)
            .where(UserRegion.org_id == actor.org_id)
            .where(UserRegion.region_id == row.id)
        )
    ).scalar_one()
    counts["user_region_access"] = int(grant_count)
    if grant_rows:
        samples["user_region_access"] = [
            {"id": str(r[0]), "label": str(r[1])} for r in grant_rows
        ]

    total_in_use = sum(counts.values())
    if total_in_use:
        raise Conflict(
            f"Cannot delete '{row.code}' — {total_in_use} record(s) still reference it. "
            "Reassign or close the affected records first, or disable this region instead.",
            details={
                "code": row.code,
                "in_use_counts": counts,
                "affected_samples": samples,
                "total_in_use": int(total_in_use),
            },
        )

    session.add(
        AuditLog(
            org_id=actor.org_id,
            user_id=actor.user_id,
            action="region.deleted",
            entity_type="regions",
            entity_id=row.id,
            context={"code": row.code, "name": row.name},
        )
    )
    await session.delete(row)
    await session.flush()
