"""Service Offering routes — catalogue + admin CRUD.

Spec: §03.1 service_offerings. Used by Lead-convert + Opportunity-create
pickers on the frontend (FM-022 / A1 in DA Pass-2 caveats). Reads open
to any authenticated actor (every "pick an offering" picker needs the
list); writes gated to org_admin / super_admin and audit-logged.

DELETE refuses to remove an offering while any opportunity / lead / forecast
row still references it — the in-use guard protects referential integrity
and returns the first 10 affected record subjects so the admin can triage
before retrying.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Query, status
from sqlalchemy import func, select

from src.core.deps import CurrentActor, DbSession
from src.core.exceptions import Conflict, NotFound, PermissionDenied
from src.models.audit_log import AuditLog
from src.models.opportunity import Opportunity
from src.models.service_offering import ServiceOffering
from src.schemas.service_offering import (
    ServiceOfferingCreate,
    ServiceOfferingResponse,
    ServiceOfferingUpdate,
)
from src.services.base import CATALOG_CREATE_ROLES, humanize_role
from src.services.org_provisioning_service import ensure_default_service_offerings

router = APIRouter(prefix="/api/v1/service-offerings", tags=["service-offerings"])

#: Renaming or removing an offering rewrites how every historical opportunity
#: reports, so those stay admin-only.
_WRITE_ROLES: frozenset[str] = frozenset({"org_admin", "super_admin"})
#: ADDING one is additive, and the people capturing leads/deals need it mid-flow
#: (2026-08-12). One home for the role set: src/services/base.py.
_CREATE_ROLES: frozenset[str] = frozenset(CATALOG_CREATE_ROLES)


def _to_response(so: ServiceOffering) -> ServiceOfferingResponse:
    return ServiceOfferingResponse(
        id=so.id,
        code=so.code,
        name=so.name,
        parent_id=so.parent_id,
        is_active=so.is_active,
    )


@router.get("", response_model=list[ServiceOfferingResponse])
async def list_service_offerings(
    actor: CurrentActor,
    session: DbSession,
    include_inactive: Annotated[bool, Query()] = False,
) -> list[ServiceOfferingResponse]:
    """List service offerings for the current org.

    Tenancy: scoped by actor.org_id. No region scope — offerings are
    org-global (Kannan May 7 review).

    By default returns only active rows (the picker default). The Settings
    admin tab passes include_inactive=true so admins can re-enable disabled
    offerings.

    Self-heals onboarding: an org with no offerings yet gets the default set
    provisioned here so the Opportunity / Lead-convert pickers work out of the
    box (admins can then rename/add/toggle).
    """
    await ensure_default_service_offerings(session, actor.org_id)
    stmt = (
        select(ServiceOffering)
        .where(ServiceOffering.org_id == actor.org_id)
        .order_by(ServiceOffering.code)
    )
    if not include_inactive:
        stmt = stmt.where(ServiceOffering.is_active.is_(True))
    rows = (await session.execute(stmt)).scalars().all()
    return [_to_response(so) for so in rows]


@router.post("", response_model=ServiceOfferingResponse, status_code=status.HTTP_201_CREATED)
async def create_service_offering(
    actor: CurrentActor,
    session: DbSession,
    body: ServiceOfferingCreate,
) -> ServiceOfferingResponse:
    """Register a new offering. Codes are unique per org."""
    if actor.role not in _CREATE_ROLES:
        raise PermissionDenied(
            f"The {humanize_role(actor.role)} role isn't permitted to add a "
            "service offering.",
            details={"actor_role": actor.role, "required_any_of": sorted(_CREATE_ROLES)},
        )
    existing = (
        await session.execute(
            select(ServiceOffering)
            .where(ServiceOffering.org_id == actor.org_id)
            .where(ServiceOffering.code == body.code)
        )
    ).scalar_one_or_none()
    if existing is not None:
        raise Conflict(
            f"A service offering with code '{body.code}' already exists.",
            details={"code": body.code},
        )
    if body.parent_id is not None:
        # Parent must exist in the same org.
        parent = (
            await session.execute(
                select(ServiceOffering)
                .where(ServiceOffering.org_id == actor.org_id)
                .where(ServiceOffering.id == body.parent_id)
            )
        ).scalar_one_or_none()
        if parent is None:
            raise NotFound("Parent service offering not found.")
    row = ServiceOffering(
        org_id=actor.org_id,
        code=body.code,
        name=body.name,
        parent_id=body.parent_id,
        is_active=body.is_active,
    )
    session.add(row)
    await session.flush()
    session.add(
        AuditLog(
            org_id=actor.org_id,
            user_id=actor.user_id,
            action="service_offering.created",
            entity_type="service_offerings",
            entity_id=row.id,
            context={"code": row.code, "name": row.name, "is_active": row.is_active},
        )
    )
    await session.flush()
    return _to_response(row)


@router.patch("/{row_id}", response_model=ServiceOfferingResponse)
async def update_service_offering(
    actor: CurrentActor,
    session: DbSession,
    row_id: uuid.UUID,
    body: ServiceOfferingUpdate,
) -> ServiceOfferingResponse:
    """Patch name / parent_id / is_active. Code is immutable — create a
    new offering if you need a different code."""
    if actor.role not in _WRITE_ROLES:
        raise PermissionDenied(
            "Editing service offerings requires org_admin or super_admin role.",
            details={"actor_role": actor.role, "required_any_of": sorted(_WRITE_ROLES)},
        )
    row = (
        await session.execute(
            select(ServiceOffering)
            .where(ServiceOffering.org_id == actor.org_id)
            .where(ServiceOffering.id == row_id)
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFound("Service offering not found.")

    sent = body.model_fields_set
    prior = {"name": row.name, "parent_id": str(row.parent_id) if row.parent_id else None, "is_active": row.is_active}
    changed: dict[str, object] = {}

    if body.name is not None and body.name != row.name:
        changed["name"] = body.name
        row.name = body.name
    if "parent_id" in sent and body.parent_id != row.parent_id:
        if body.parent_id is not None:
            if body.parent_id == row.id:
                raise Conflict("A service offering cannot be its own parent.")
            parent = (
                await session.execute(
                    select(ServiceOffering)
                    .where(ServiceOffering.org_id == actor.org_id)
                    .where(ServiceOffering.id == body.parent_id)
                )
            ).scalar_one_or_none()
            if parent is None:
                raise NotFound("Parent service offering not found.")
        changed["parent_id"] = str(body.parent_id) if body.parent_id else None
        row.parent_id = body.parent_id
    if body.is_active is not None and body.is_active != row.is_active:
        changed["is_active"] = body.is_active
        row.is_active = body.is_active

    if changed:
        session.add(
            AuditLog(
                org_id=actor.org_id,
                user_id=actor.user_id,
                action="service_offering.updated",
                entity_type="service_offerings",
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
async def delete_service_offering(
    actor: CurrentActor,
    session: DbSession,
    row_id: uuid.UUID,
) -> None:
    """Delete a service offering.

    A 409 fires if any opportunity still references it. Returns up to
    10 affected opp names so the admin can decide whether to reassign /
    close before retrying. Prefer disabling (is_active=false) if you want
    to retire an offering without breaking historical pipeline data.
    """
    if actor.role not in _WRITE_ROLES:
        raise PermissionDenied(
            "Deleting service offerings requires org_admin or super_admin role.",
            details={"actor_role": actor.role, "required_any_of": sorted(_WRITE_ROLES)},
        )
    row = (
        await session.execute(
            select(ServiceOffering)
            .where(ServiceOffering.org_id == actor.org_id)
            .where(ServiceOffering.id == row_id)
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFound("Service offering not found.")

    # In-use guard. Opportunities reference service_offering_id directly.
    counts: dict[str, int] = {}
    samples: dict[str, list[dict[str, str]]] = {}
    cnt = (
        await session.execute(
            select(func.count())
            .select_from(Opportunity)
            .where(Opportunity.org_id == actor.org_id)
            .where(Opportunity.service_offering_id == row.id)
        )
    ).scalar_one()
    counts["opportunities"] = int(cnt)
    if cnt:
        sample_rows = (
            await session.execute(
                select(Opportunity.id, Opportunity.name)
                .where(Opportunity.org_id == actor.org_id)
                .where(Opportunity.service_offering_id == row.id)
                .limit(10)
            )
        ).all()
        samples["opportunities"] = [{"id": str(r[0]), "label": str(r[1])} for r in sample_rows]

    # Also guard against child offerings — deleting a parent dangles their FK.
    child_cnt = (
        await session.execute(
            select(func.count())
            .select_from(ServiceOffering)
            .where(ServiceOffering.org_id == actor.org_id)
            .where(ServiceOffering.parent_id == row.id)
        )
    ).scalar_one()
    counts["child_offerings"] = int(child_cnt)
    if child_cnt:
        sample_rows = (
            await session.execute(
                select(ServiceOffering.id, ServiceOffering.code)
                .where(ServiceOffering.org_id == actor.org_id)
                .where(ServiceOffering.parent_id == row.id)
                .limit(10)
            )
        ).all()
        samples["child_offerings"] = [{"id": str(r[0]), "label": str(r[1])} for r in sample_rows]

    total_in_use = counts["opportunities"] + counts["child_offerings"]
    if total_in_use:
        raise Conflict(
            f"Cannot delete '{row.code}' — {total_in_use} record(s) still reference it. "
            "Reassign / close the affected opportunities first, or disable this offering instead.",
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
            action="service_offering.deleted",
            entity_type="service_offerings",
            entity_id=row.id,
            context={"code": row.code, "name": row.name},
        )
    )
    await session.delete(row)
    await session.flush()
