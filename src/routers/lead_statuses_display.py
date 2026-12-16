"""Lead status display routes — admin-managed display config for the
backend LeadStatus enum.

Phase 1 thin-slice of the Leads redesign. Reads are open to any
authenticated actor (the frontend Leads page needs them on every load).
Writes are gated to org_admin / super_admin and audit-logged.

Spec: docs/lead-redesign.md §3 (config foundation).
"""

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

# Writes — org_admin / super_admin only. Reads stay open to any authenticated
# actor because every Leads page render needs the display config.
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
    """Return every lead status display row for the actor's org, ordered
    by sort_order then code. The frontend uses this to drive the Leads
    page stat cards, status pills, and dropdowns.

    Self-heals onboarding (mirrors lead sources): an org with no display
    rows yet — e.g. created after migration 0010 — gets the six standard
    statuses provisioned here so the Leads page + Settings tab work out of
    the box (admins can then relabel/recolor/reorder/toggle)."""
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
    """Patch label / color / icon / sort_order / show_as_kpi_card / is_active.

    `code` is locked to the LeadStatus enum and cannot be changed — there's
    no field for it on LeadStatusDisplayUpdate. Audit-logged so admin edits
    are traceable.
    """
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

    # Capture prior values for the audit trail.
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
