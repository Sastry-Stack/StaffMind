"""Industry Type routes — global catalogue + admin CRUD (UAT fix 2026-08-25).

Used by the Account create/edit forms so users get a searchable dropdown
instead of a free-text box. Reads open to any authenticated actor (every
"pick an industry" picker needs the list). ADDING one is open to the same
roles who could previously type anything into the old free-text field
(CATALOG_CREATE_ROLES) — the whole point of this fix is that a missing
industry is never a dead end. Renaming/deactivating/removing one relabels
every account already filed under it, so those stay admin-only, mirroring
Region and Service Offering.

Deliberately a GLOBAL table (no org_id) — see src/models/industry_type.py
for why. The DELETE handler refuses to remove an industry type while any
account still references it.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, status
from sqlalchemy import func, select

from src.core.deps import CurrentActor, DbSession
from src.core.exceptions import Conflict, NotFound, PermissionDenied
from src.models.account import Account
from src.models.audit_log import AuditLog
from src.models.industry_type import IndustryType
from src.schemas.industry_type import (
    IndustryTypeCreate,
    IndustryTypeResponse,
    IndustryTypeUpdate,
)
from src.services.base import CATALOG_CREATE_ROLES, humanize_role
from src.services.org_provisioning_service import ensure_default_industry_types

router = APIRouter(prefix="/api/v1/industry-types", tags=["industry-types"])

#: Renaming or removing an industry type relabels every account already
#: filed under it, so those stay admin-only (mirrors Region/Service Offering).
_WRITE_ROLES: frozenset[str] = frozenset({"org_admin", "super_admin"})
#: ADDING one is open to whoever could previously type anything into the old
#: free-text field — the fix this router exists for is "no dead end".
_CREATE_ROLES: frozenset[str] = frozenset(CATALOG_CREATE_ROLES)


def _to_response(row: IndustryType) -> IndustryTypeResponse:
    return IndustryTypeResponse(id=row.id, name=row.name, is_active=row.is_active)


@router.get("", response_model=list[IndustryTypeResponse])
async def list_industry_types(
    actor: CurrentActor, session: DbSession
) -> list[IndustryTypeResponse]:
    """List every industry type. Ordered by name so the dropdown is stable.

    Self-heals onboarding: an empty (global) table gets the standard
    industry list provisioned here so the Account create form works out of
    the box (admins can then rename/add/toggle)."""
    _ = actor  # required for auth; reads are not org-scoped
    await ensure_default_industry_types(session)
    rows = (
        await session.execute(select(IndustryType).order_by(IndustryType.name))
    ).scalars().all()
    return [_to_response(r) for r in rows]


@router.post("", response_model=IndustryTypeResponse, status_code=status.HTTP_201_CREATED)
async def create_industry_type(
    actor: CurrentActor,
    session: DbSession,
    body: IndustryTypeCreate,
) -> IndustryTypeResponse:
    """Register a new industry type. Names are global and deduped
    case-insensitively so "Healthcare" and "healthcare" never coexist as two
    rows a user has to guess between."""
    if actor.role not in _CREATE_ROLES:
        raise PermissionDenied(
            f"The {humanize_role(actor.role)} role isn't permitted to add an "
            "industry type.",
            details={"actor_role": actor.role, "required_any_of": sorted(_CREATE_ROLES)},
        )
    name = body.name.strip()
    existing = (
        await session.execute(
            select(IndustryType).where(func.lower(IndustryType.name) == name.lower())
        )
    ).scalar_one_or_none()
    if existing is not None:
        raise Conflict(
            f"An industry type named '{existing.name}' already exists.",
            details={"name": existing.name, "id": str(existing.id)},
        )
    row = IndustryType(name=name, is_active=body.is_active)
    session.add(row)
    await session.flush()
    session.add(
        AuditLog(
            org_id=actor.org_id,
            user_id=actor.user_id,
            action="industry_type.created",
            entity_type="industry_types",
            entity_id=row.id,
            context={"name": row.name},
        )
    )
    await session.flush()
    return _to_response(row)


@router.patch("/{row_id}", response_model=IndustryTypeResponse)
async def update_industry_type(
    actor: CurrentActor,
    session: DbSession,
    row_id: uuid.UUID,
    body: IndustryTypeUpdate,
) -> IndustryTypeResponse:
    """Patch name / is_active. org_admin / super_admin only."""
    if actor.role not in _WRITE_ROLES:
        raise PermissionDenied(
            "Editing industry types requires org_admin or super_admin role.",
            details={"actor_role": actor.role, "required_any_of": sorted(_WRITE_ROLES)},
        )
    row = (
        await session.execute(select(IndustryType).where(IndustryType.id == row_id))
    ).scalar_one_or_none()
    if row is None:
        raise NotFound("Industry type not found.")

    prior = {"name": row.name, "is_active": row.is_active}
    changed: dict[str, object] = {}

    if body.name is not None and body.name.strip() != row.name:
        new_name = body.name.strip()
        dupe = (
            await session.execute(
                select(IndustryType)
                .where(func.lower(IndustryType.name) == new_name.lower())
                .where(IndustryType.id != row_id)
            )
        ).scalar_one_or_none()
        if dupe is not None:
            raise Conflict(f"An industry type named '{dupe.name}' already exists.")
        changed["name"] = new_name
        row.name = new_name
    if body.is_active is not None and body.is_active != row.is_active:
        changed["is_active"] = body.is_active
        row.is_active = body.is_active

    if changed:
        session.add(
            AuditLog(
                org_id=actor.org_id,
                user_id=actor.user_id,
                action="industry_type.updated",
                entity_type="industry_types",
                entity_id=row.id,
                context={"changed": changed, "prior": {k: prior[k] for k in changed}},
            )
        )
        await session.flush()

    return _to_response(row)


@router.delete("/{row_id}", status_code=status.HTTP_204_NO_CONTENT, response_model=None)
async def delete_industry_type(
    actor: CurrentActor,
    session: DbSession,
    row_id: uuid.UUID,
) -> None:
    """Delete an industry type.

    A 409 fires if any account still references it — the in-use guard is the
    only thing protecting referential integrity. Prefer disabling
    (is_active=false) to retire one without breaking accounts already on it.
    """
    if actor.role not in _WRITE_ROLES:
        raise PermissionDenied(
            "Deleting industry types requires org_admin or super_admin role.",
            details={"actor_role": actor.role, "required_any_of": sorted(_WRITE_ROLES)},
        )
    row = (
        await session.execute(select(IndustryType).where(IndustryType.id == row_id))
    ).scalar_one_or_none()
    if row is None:
        raise NotFound("Industry type not found.")

    cnt = (
        await session.execute(
            select(func.count()).select_from(Account).where(Account.industry_type_id == row.id)
        )
    ).scalar_one()
    if cnt:
        sample_rows = (
            await session.execute(
                select(Account.id, Account.name)
                .where(Account.industry_type_id == row.id)
                .limit(10)
            )
        ).all()
        raise Conflict(
            f"Cannot delete '{row.name}' — {cnt} account(s) still reference it. "
            "Reassign their industry first, or disable this industry type instead.",
            details={
                "name": row.name,
                "in_use_count": int(cnt),
                "affected_samples": [{"id": str(r[0]), "label": str(r[1])} for r in sample_rows],
            },
        )

    session.add(
        AuditLog(
            org_id=actor.org_id,
            user_id=actor.user_id,
            action="industry_type.deleted",
            entity_type="industry_types",
            entity_id=row.id,
            context={"name": row.name},
        )
    )
    await session.delete(row)
    await session.flush()
