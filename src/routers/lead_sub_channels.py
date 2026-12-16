"""Lead sub-channel routes — admin-managed second-level source catalog.

Companion to /lead-sources: that endpoint manages the top-level
SourceChannel display config (Inbound Marketing, Outbound Marketing, …);
this one manages the per-channel sub-channel catalog (LinkedIn, Google
Ads, Webinar, …). Both feed the Create-Lead form's two-level taxonomy
(FR-L-06).

Reads are open to any authenticated actor — the Create-Lead form needs
the catalog to populate the combobox suggestions. Writes are gated to
org_admin / super_admin (mirrors the lead_sources contract) and
audit-logged.

Spec: docs/lead-redesign.md §3 (config foundation), FR-L-06.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Query, status
from sqlalchemy import func, select

from src.core.deps import CurrentActor, DbSession
from src.core.exceptions import Conflict, NotFound, PermissionDenied
from src.models.audit_log import AuditLog
from src.models.lead import Lead
from src.models.lead_sub_channel import LeadSubChannel
from src.schemas.lead_sub_channel import (
    LeadSubChannelCreate,
    LeadSubChannelResponse,
    LeadSubChannelUpdate,
)

router = APIRouter(prefix="/api/v1/lead-sub-channels", tags=["lead-sub-channels"])

_WRITE_ROLES: frozenset[str] = frozenset({"org_admin", "super_admin"})


def _to_response(row: LeadSubChannel) -> LeadSubChannelResponse:
    return LeadSubChannelResponse(
        id=row.id,
        source_channel=row.source_channel,
        label=row.label,
        icon=row.icon,
        sort_order=row.sort_order,
        is_active=row.is_active,
    )


@router.get("", response_model=list[LeadSubChannelResponse])
async def list_lead_sub_channels(
    actor: CurrentActor,
    session: DbSession,
    source_channel: str | None = Query(
        default=None,
        description="If provided, returns only rows under this channel.",
    ),
) -> list[LeadSubChannelResponse]:
    """List sub-channels for the actor's org, ordered by source channel
    then sort_order then label. Optional `source_channel` query param
    narrows to a single channel (used by the Create-Lead form to populate
    the combobox once the user picks a top-level channel).

    Returns inactive rows too — the frontend filters them out of the
    combobox suggestions but keeps them in lookup for leads that already
    use the label.
    """
    stmt = (
        select(LeadSubChannel)
        .where(LeadSubChannel.org_id == actor.org_id)
        .order_by(
            LeadSubChannel.source_channel,
            LeadSubChannel.sort_order,
            LeadSubChannel.label,
        )
    )
    if source_channel:
        stmt = stmt.where(LeadSubChannel.source_channel == source_channel)
    rows = (await session.execute(stmt)).scalars().all()
    return [_to_response(r) for r in rows]


@router.post(
    "", response_model=LeadSubChannelResponse, status_code=status.HTTP_201_CREATED,
)
async def create_lead_sub_channel(
    actor: CurrentActor,
    session: DbSession,
    body: LeadSubChannelCreate,
) -> LeadSubChannelResponse:
    """Register a new sub-channel under a source channel.

    409 if a row with the same (source_channel, label) tuple already
    exists in this org. Audit-logged.
    """
    if actor.role not in _WRITE_ROLES:
        raise PermissionDenied(
            "Creating lead sub-channels requires org_admin or super_admin role.",
            details={"actor_role": actor.role, "required_any_of": sorted(_WRITE_ROLES)},
        )
    label = body.label.strip()
    existing = (
        await session.execute(
            select(LeadSubChannel)
            .where(LeadSubChannel.org_id == actor.org_id)
            .where(LeadSubChannel.source_channel == body.source_channel)
            .where(LeadSubChannel.label == label)
        )
    ).scalar_one_or_none()
    if existing is not None:
        raise Conflict(
            f"A sub-channel '{label}' already exists under '{body.source_channel}'.",
            details={"source_channel": body.source_channel, "label": label},
        )
    sort_order = body.sort_order
    if sort_order is None:
        # Append after current max within the same channel so the new row
        # lands at the bottom of that channel's section until reordered.
        max_sort = (
            await session.execute(
                select(func.coalesce(func.max(LeadSubChannel.sort_order), 0))
                .where(LeadSubChannel.org_id == actor.org_id)
                .where(LeadSubChannel.source_channel == body.source_channel)
            )
        ).scalar_one()
        sort_order = int(max_sort) + 1
    row = LeadSubChannel(
        org_id=actor.org_id,
        source_channel=body.source_channel,
        label=label,
        icon=body.icon,
        sort_order=sort_order,
        is_active=body.is_active,
    )
    session.add(row)
    await session.flush()
    session.add(
        AuditLog(
            org_id=actor.org_id,
            user_id=actor.user_id,
            action="lead_sub_channel.created",
            entity_type="lead_sub_channels",
            entity_id=row.id,
            context={
                "source_channel": row.source_channel,
                "label": row.label,
            },
        )
    )
    await session.flush()
    return _to_response(row)


@router.patch("/{row_id}", response_model=LeadSubChannelResponse)
async def update_lead_sub_channel(
    actor: CurrentActor,
    session: DbSession,
    row_id: uuid.UUID,
    body: LeadSubChannelUpdate,
) -> LeadSubChannelResponse:
    """Patch label / icon / sort_order / is_active.

    `source_channel` is immutable — a sub-channel can't be reparented to
    a different channel because that would change the semantics of every
    lead already tagged with it. Create a new row under the new channel
    and deactivate the old one if you need to migrate. Audit-logged.
    """
    if actor.role not in _WRITE_ROLES:
        raise PermissionDenied(
            "Editing lead sub-channels requires org_admin or super_admin role.",
            details={"actor_role": actor.role, "required_any_of": sorted(_WRITE_ROLES)},
        )
    row = (
        await session.execute(
            select(LeadSubChannel)
            .where(LeadSubChannel.org_id == actor.org_id)
            .where(LeadSubChannel.id == row_id)
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFound("Lead sub-channel not found.")

    prior = {
        "label": row.label,
        "icon": row.icon,
        "sort_order": row.sort_order,
        "is_active": row.is_active,
    }
    changed: dict[str, object] = {}

    if body.label is not None:
        new_label = body.label.strip()
        if new_label != row.label:
            # Renaming requires the new label to not collide with another
            # sub-channel under the same parent channel.
            collide = (
                await session.execute(
                    select(LeadSubChannel)
                    .where(LeadSubChannel.org_id == actor.org_id)
                    .where(LeadSubChannel.source_channel == row.source_channel)
                    .where(LeadSubChannel.label == new_label)
                    .where(LeadSubChannel.id != row.id)
                )
            ).scalar_one_or_none()
            if collide is not None:
                raise Conflict(
                    f"Another sub-channel '{new_label}' already exists under "
                    f"'{row.source_channel}'.",
                    details={
                        "source_channel": row.source_channel,
                        "label": new_label,
                    },
                )
            changed["label"] = new_label
            row.label = new_label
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
                action="lead_sub_channel.updated",
                entity_type="lead_sub_channels",
                entity_id=row.id,
                context={
                    "source_channel": row.source_channel,
                    "changed": changed,
                    "prior": {k: prior[k] for k in changed.keys()},
                },
            )
        )
        await session.flush()

    return _to_response(row)


@router.delete("/{row_id}", status_code=status.HTTP_204_NO_CONTENT, response_model=None)
async def delete_lead_sub_channel(
    actor: CurrentActor,
    session: DbSession,
    row_id: uuid.UUID,
) -> None:
    """Delete a sub-channel.

    409 if leads currently reference this label under the same parent
    channel — the admin can deactivate (is_active=false) instead to hide
    from the combobox without breaking referential reads. Audit-logged.
    """
    if actor.role not in _WRITE_ROLES:
        raise PermissionDenied(
            "Deleting lead sub-channels requires org_admin or super_admin role.",
            details={"actor_role": actor.role, "required_any_of": sorted(_WRITE_ROLES)},
        )
    row = (
        await session.execute(
            select(LeadSubChannel)
            .where(LeadSubChannel.org_id == actor.org_id)
            .where(LeadSubChannel.id == row_id)
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFound("Lead sub-channel not found.")

    # In-use check: how many leads under the same parent channel carry
    # this label as their source_sub_channel? Catalog deletion can't
    # silently break those rows' implicit reference.
    in_use = (
        await session.execute(
            select(func.count())
            .select_from(Lead)
            .where(Lead.org_id == actor.org_id)
            .where(Lead.source_channel == row.source_channel)
            .where(Lead.source_sub_channel == row.label)
        )
    ).scalar_one()
    if in_use:
        sample = (
            await session.execute(
                select(Lead.id, Lead.subject)
                .where(Lead.org_id == actor.org_id)
                .where(Lead.source_channel == row.source_channel)
                .where(Lead.source_sub_channel == row.label)
                .order_by(Lead.created_at.desc())
                .limit(10)
            )
        ).all()
        affected = [{"id": str(r[0]), "subject": r[1]} for r in sample]
        raise Conflict(
            f"Cannot delete sub-channel '{row.label}' under '{row.source_channel}' — "
            f"{in_use} lead{'' if in_use == 1 else 's'} still reference it. "
            "Reassign those leads first, or deactivate this row to hide it from new leads.",
            details={
                "source_channel": row.source_channel,
                "label": row.label,
                "leads_in_use": int(in_use),
                "affected_leads": affected,
            },
        )
    session.add(
        AuditLog(
            org_id=actor.org_id,
            user_id=actor.user_id,
            action="lead_sub_channel.deleted",
            entity_type="lead_sub_channels",
            entity_id=row.id,
            context={
                "source_channel": row.source_channel,
                "label": row.label,
            },
        )
    )
    await session.delete(row)
    await session.flush()
