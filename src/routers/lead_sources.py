"""Lead source routes — admin-managed source taxonomy.

Phase 1 slice 2 of the Leads redesign. Since migration 0020, source codes
are stored as varchar (not a locked Postgres enum), so admins can register
new codes via POST and disable / delete custom ones via DELETE. The eight
seeded system codes (is_system=true) remain undeletable to avoid orphaning
historical leads.

Reads are open to any authenticated actor (the Leads create modal needs the
labels). Writes are gated to org_admin / super_admin and audit-logged.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, status
from sqlalchemy import func, select

from src.core.deps import CurrentActor, DbSession
from src.core.exceptions import Conflict, NotFound, PermissionDenied
from src.models.audit_log import AuditLog
from src.models.lead import Lead
from src.models.lead_source import LeadSource
from src.schemas.lead_source import (
    LeadSourceCreate,
    LeadSourceResponse,
    LeadSourceUpdate,
)
from src.services.base import CATALOG_CREATE_ROLES, humanize_role
from src.services.lead_source_service import ensure_default_lead_sources

router = APIRouter(prefix="/api/v1/lead-sources", tags=["lead-sources"])

# EDITS — org_admin / super_admin only. Renaming or removing a source changes
# how every historical lead reports its origin, so it stays admin-only. Reads
# stay open to any authenticated actor because every Leads page render needs
# the display config.
_WRITE_ROLES: frozenset[str] = frozenset({"org_admin", "super_admin"})
# ADDING one is additive, and the people capturing leads need it mid-flow
# (2026-08-12). One home for the role set: src/services/base.py.
_CREATE_ROLES: frozenset[str] = frozenset(CATALOG_CREATE_ROLES)


def _to_response(row: LeadSource) -> LeadSourceResponse:
    return LeadSourceResponse(
        id=row.id,
        code=row.code,
        label=row.label,
        icon=row.icon,
        sort_order=row.sort_order,
        is_active=row.is_active,
        is_system=row.is_system,
    )


@router.get("", response_model=list[LeadSourceResponse])
async def list_lead_sources(
    actor: CurrentActor, session: DbSession
) -> list[LeadSourceResponse]:
    """Return every lead source row for the actor's org, ordered by
    sort_order then code. Includes inactive rows — the frontend filters
    them out of the create-modal dropdown but keeps them in the icon /
    label lookup so existing leads still render.

    Self-heals onboarding: an org with no lead sources yet gets the eight
    system defaults provisioned here so lead capture works out of the box
    (admins can then edit/toggle/add — manual control is preserved)."""
    await ensure_default_lead_sources(session, actor.org_id)
    rows = (
        await session.execute(
            select(LeadSource)
            .where(LeadSource.org_id == actor.org_id)
            .order_by(LeadSource.sort_order, LeadSource.code)
        )
    ).scalars().all()
    return [_to_response(r) for r in rows]


@router.post("", response_model=LeadSourceResponse, status_code=status.HTTP_201_CREATED)
async def create_lead_source(
    actor: CurrentActor,
    session: DbSession,
    body: LeadSourceCreate,
) -> LeadSourceResponse:
    """Register a new lead source for the actor's org.

    Marked is_system=false so admins can later delete it. Codes are unique
    per org — a 409 fires if the requested code already exists (including
    against seeded system codes like 'inbound_marketing'). Audit-logged.
    """
    if actor.role not in _CREATE_ROLES:
        raise PermissionDenied(
            f"The {humanize_role(actor.role)} role isn't permitted to add a "
            "lead source.",
            details={"actor_role": actor.role, "required_any_of": sorted(_CREATE_ROLES)},
        )
    existing = (
        await session.execute(
            select(LeadSource)
            .where(LeadSource.org_id == actor.org_id)
            .where(LeadSource.code == body.code)
        )
    ).scalar_one_or_none()
    if existing is not None:
        raise Conflict(
            f"A lead source with code '{body.code}' already exists in this org.",
            details={"code": body.code},
        )
    sort_order = body.sort_order
    if sort_order is None:
        # Append after current max so the new source lands at the bottom of
        # the picker until an admin reorders it.
        max_sort = (
            await session.execute(
                select(func.coalesce(func.max(LeadSource.sort_order), 0))
                .where(LeadSource.org_id == actor.org_id)
            )
        ).scalar_one()
        sort_order = int(max_sort) + 1
    row = LeadSource(
        org_id=actor.org_id,
        code=body.code,
        label=body.label,
        icon=body.icon,
        sort_order=sort_order,
        is_active=body.is_active,
        is_system=False,
    )
    session.add(row)
    await session.flush()
    session.add(
        AuditLog(
            org_id=actor.org_id,
            user_id=actor.user_id,
            action="lead_source.created",
            entity_type="lead_sources",
            entity_id=row.id,
            context={
                "code": row.code,
                "label": row.label,
                "is_system": False,
            },
        )
    )
    await session.flush()
    return _to_response(row)


@router.patch("/{row_id}", response_model=LeadSourceResponse)
async def update_lead_source(
    actor: CurrentActor,
    session: DbSession,
    row_id: uuid.UUID,
    body: LeadSourceUpdate,
) -> LeadSourceResponse:
    """Patch label / icon / sort_order / is_active.

    `code` is immutable on existing rows — to rename a source create a new
    row and reassign / disable the old one. Audit-logged so admin edits are
    traceable.
    """
    if actor.role not in _WRITE_ROLES:
        raise PermissionDenied(
            "Editing lead sources requires org_admin or super_admin role.",
            details={"actor_role": actor.role, "required_any_of": sorted(_WRITE_ROLES)},
        )
    row = (
        await session.execute(
            select(LeadSource)
            .where(LeadSource.org_id == actor.org_id)
            .where(LeadSource.id == row_id)
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFound("Lead source not found.")

    prior = {
        "label": row.label,
        "icon": row.icon,
        "sort_order": row.sort_order,
        "is_active": row.is_active,
    }
    changed: dict[str, object] = {}

    if body.label is not None and body.label != row.label:
        changed["label"] = body.label
        row.label = body.label
    if body.icon is not None and body.icon != row.icon:
        changed["icon"] = body.icon
        row.icon = body.icon
    if body.sort_order is not None and body.sort_order != row.sort_order:
        changed["sort_order"] = body.sort_order
        row.sort_order = body.sort_order
    if body.is_active is not None and body.is_active != row.is_active:
        changed["is_active"] = body.is_active
        row.is_active = body.is_active

    if changed:
        session.add(
            AuditLog(
                org_id=actor.org_id,
                user_id=actor.user_id,
                action="lead_source.updated",
                entity_type="lead_sources",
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
async def delete_lead_source(
    actor: CurrentActor,
    session: DbSession,
    row_id: uuid.UUID,
) -> None:
    """Delete a lead source.

    Any source — system-seeded or custom — can be deleted as long as no
    lead currently references it. The in-use check is the only real guard
    against orphaning data; an earlier slice also blocked is_system rows
    but that was extra friction without commensurate data-safety benefit.
    A 409 fires if leads still reference the code so the admin can decide
    whether to migrate / reassign before removing it.
    """
    if actor.role not in _WRITE_ROLES:
        raise PermissionDenied(
            "Deleting lead sources requires org_admin or super_admin role.",
            details={"actor_role": actor.role, "required_any_of": sorted(_WRITE_ROLES)},
        )
    row = (
        await session.execute(
            select(LeadSource)
            .where(LeadSource.org_id == actor.org_id)
            .where(LeadSource.id == row_id)
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFound("Lead source not found.")
    in_use = (
        await session.execute(
            select(func.count())
            .select_from(Lead)
            .where(Lead.org_id == actor.org_id)
            .where(Lead.source_channel == row.code)
        )
    ).scalar_one()
    if in_use:
        # Sample up to 10 affected leads so the UI can name what's blocking
        # the delete (not just a count). Admins can then triage / reassign /
        # close those leads before retrying.
        sample = (
            await session.execute(
                select(Lead.id, Lead.subject)
                .where(Lead.org_id == actor.org_id)
                .where(Lead.source_channel == row.code)
                .order_by(Lead.created_at.desc())
                .limit(10)
            )
        ).all()
        affected = [{"id": str(r[0]), "subject": r[1]} for r in sample]
        raise Conflict(
            f"Cannot delete '{row.code}' — {in_use} lead{'' if in_use == 1 else 's'} still reference it. "
            "Reassign those leads to another source first, or disable this one.",
            details={
                "code": row.code,
                "leads_in_use": int(in_use),
                "affected_leads": affected,
            },
        )
    session.add(
        AuditLog(
            org_id=actor.org_id,
            user_id=actor.user_id,
            action="lead_source.deleted",
            entity_type="lead_sources",
            entity_id=row.id,
            context={"code": row.code, "label": row.label},
        )
    )
    await session.delete(row)
    await session.flush()
