
from __future__ import annotations

import uuid

from fastapi import APIRouter
from sqlalchemy import select

from src.core.deps import CurrentActor, DbSession
from src.core.exceptions import NotFound, PermissionDenied
from src.models.audit_log import AuditLog
from src.models.lead_status_display import LeadStatusDisplay
from src.schemas.lead_status_display import (
    LeadStatusDisplayResponse,
    LeadStatusDisplayUpdate,
)
from src.services.lead_status_display_service import ensure_default_lead_statuses

router = APIRouter(prefix="/api/v1/lead-statuses", tags=["lead-statuses"])

_WRITE_ROLES: frozenset[str] = frozenset({"org_admin", "super_admin"})


def _to_response(row: LeadStatusDisplay) -> LeadStatusDisplayResponse:
    return LeadStatusDisplayResponse(
        id=row.id,
        code=row.code,
        label=row.label,
        color=row.color,
        icon=row.icon,
        sort_order=row.sort_order,
        show_as_kpi_card=row.show_as_kpi_card,
        is_active=row.is_active,
    )


@router.get("", response_model=list[LeadStatusDisplayResponse])
async def list_lead_statuses(
    actor: CurrentActor, session: DbSession
) -> list[LeadStatusDisplayResponse]:
    await ensure_default_lead_statuses(session, actor.org_id)
    rows = (
        await session.execute(
            select(LeadStatusDisplay)
            .where(LeadStatusDisplay.org_id == actor.org_id)
            .order_by(LeadStatusDisplay.sort_order, LeadStatusDisplay.code)
        )
    ).scalars().all()
    return [_to_response(r) for r in rows]


@router.patch("/{row_id}", response_model=LeadStatusDisplayResponse)
async def update_lead_status(
    actor: CurrentActor,
    session: DbSession,
    row_id: uuid.UUID,
    body: LeadStatusDisplayUpdate,
) -> LeadStatusDisplayResponse:
    if actor.role not in _WRITE_ROLES:
        raise PermissionDenied(
            "Editing lead statuses requires org_admin or super_admin role.",
            details={"actor_role": actor.role, "required_any_of": sorted(_WRITE_ROLES)},
        )
    row = (
        await session.execute(
            select(LeadStatusDisplay)
            .where(LeadStatusDisplay.org_id == actor.org_id)
            .where(LeadStatusDisplay.id == row_id)
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFound("Lead status not found.")

    prior = {
        "label": row.label,
        "color": row.color,
        "icon": row.icon,
        "sort_order": row.sort_order,
        "show_as_kpi_card": row.show_as_kpi_card,
        "is_active": row.is_active,
    }
    changed: dict[str, object] = {}

    if body.label is not None and body.label != row.label:
        changed["label"] = body.label
        row.label = body.label
    if body.color is not None and body.color != row.color:
        changed["color"] = body.color
        row.color = body.color
    if body.icon is not None and body.icon != row.icon:
        changed["icon"] = body.icon
        row.icon = body.icon
    if body.sort_order is not None and body.sort_order != row.sort_order:
        changed["sort_order"] = body.sort_order
        row.sort_order = body.sort_order
    if body.show_as_kpi_card is not None and body.show_as_kpi_card != row.show_as_kpi_card:
        changed["show_as_kpi_card"] = body.show_as_kpi_card
        row.show_as_kpi_card = body.show_as_kpi_card
    if body.is_active is not None and body.is_active != row.is_active:
        changed["is_active"] = body.is_active
        row.is_active = body.is_active

    if changed:
        session.add(
            AuditLog(
                org_id=actor.org_id,
                user_id=actor.user_id,
                action="lead_status_display.updated",
                entity_type="lead_statuses_display",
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
