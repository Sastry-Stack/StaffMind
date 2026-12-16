"""Region routes — reference catalogue + admin CRUD.

Spec: §03.1 regions. Used by Lead create / Opportunity create / convert-lead
forms on the frontend so users can pick a region from a dropdown instead of
pasting a UUID by hand.

Reads are open to any authenticated actor (every "pick a region" picker
needs the list). Writes are gated to org_admin / super_admin and are
audit-logged. The DELETE handler refuses to remove a region while any
account / lead / opportunity / user still references it — the in-use guard
is the only thing protecting referential integrity, and it returns the
first ten affected record subjects so the admin can triage.

Regions are currently a global table (no org_id). In a multi-tenant
deployment that would warrant tightening writes to super_admin; for the
single-org install the org_admin role suffices.
"""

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

# EDIT / REMOVE stay admin-only: regions are a GLOBAL table and renaming or
# deactivating one re-labels every account, lead and deal already filed under it.
_WRITE_ROLES: frozenset[str] = frozenset({"org_admin", "super_admin"})
# ADD is open to the roles that can actually USE a new region (2026-08-12).
# Region-locked roles are excluded by Iron Rule 4, not by trust — see
# REGION_CREATE_ROLES in src/services/base.py.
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
    """List THIS ORG's regions. Ordered by code so the dropdown is stable.

    Self-heals onboarding: an org with no regions gets the default operating
    set provisioned here so record creation + login work out of the box
    (admins can then rename/add/toggle).

    Phase 11: this read is org-scoped. It used to return every region in the
    deployment — the line below read `_ = actor  # reads are not org-scoped`
    — which, once a second tenant existed, meant every picker in the product
    offered another customer's territory list."""
    await ensure_default_regions(session, actor.org_id)
    stmt = (
        select(Region)
        .where(Region.org_id == actor.org_id)
        .order_by(Region.code)
    )
    # A region-scoped actor is offered only the regions they may actually use.
    #
    # This list feeds every region control in the product: the create forms'
    # pickers and the grid filter facets. Returning regions this person cannot
    # file into makes the create form a trap — the dropdown accepts it and the
    # save is then refused — and makes the grid filter offer choices that can
    # only ever return nothing.
    #
    # It narrows for the per-user grants added here AND for the roles that were
    # already region-scoped. For `pre_sales` that is a small behaviour change:
    # the picker already hid other regions client-side (`loadRegionsFor`), but
    # the grid facets did not, so they could filter by a region whose rows the
    # server would never return.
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
    """Register a new region for this org. Codes are unique WITHIN an org."""
    if actor.role not in _CREATE_ROLES:
        raise PermissionDenied(
            f"The {humanize_role(actor.role)} role isn't permitted to add a "
            "region.",
            details={"actor_role": actor.role, "required_any_of": sorted(_CREATE_ROLES)},
        )
    # The same reasoning `REGION_CREATE_ROLES` already encodes, applied to the
    # per-user layer: `REGION_CREATE_ROLES` is `CATALOG_CREATE_ROLES` minus
    # `REGION_SCOPED_ROLES` precisely because somebody who can only file inside
    # their own regions would be creating one they could never use. A user an
    # administrator narrowed is in exactly that position, whatever their role,
    # so the subtraction has to follow them rather than stopping at the role.
    if actor.access_policy.restricts_regions:
        raise PermissionDenied(
            "Your access is limited to specific regions, so a region you "
            "created would be one you could not file anything under. Ask an "
            "administrator to add it.",
            details={"actor_role": actor.role},
        )
    # Per-org uniqueness, matching uq_regions_org_code. An unscoped check here
    # would 409 this tenant because a DIFFERENT one already uses "US".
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
    """Patch name / default_currency / is_active. Code is immutable — create
    a new region if you need a different code."""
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
        # 404, not 403: a region belonging to another tenant must be
        # indistinguishable from one that does not exist (finding C-9).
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
    """Delete a region.

    A 409 fires if any account / lead / opportunity / user still references
    it — the in-use guard is the only thing protecting referential integrity.
    The 409 details carry up to 10 affected record names per entity type so
    the admin can decide whether to reassign / close before retrying.
    """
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
        # 404, not 403: a region belonging to another tenant must be
        # indistinguishable from one that does not exist (finding C-9).
        raise NotFound("Region not found.")

    # Tally + sample affected records per entity. Sampling per-entity keeps
    # the response payload bounded; the full count comes via separate scalars.
    #
    # Phase 11: both queries are org-scoped. The sample payload returns account
    # NAMES, lead SUBJECTS, opportunity NAMES and user EMAILS — so an unscoped
    # count did not merely miscount, it disclosed another tenant's records in a
    # 409 body to anyone who tried to delete a region. The composite FK makes a
    # foreign reference impossible going forward, but the predicate stays
    # explicit: a guard that is only correct because of an invariant elsewhere
    # is one refactor away from leaking again.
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

    # Per-user region GRANTS (`user_regions`) count as in-use too, and they are
    # the entry here with teeth. The four above would fail at the database
    # anyway — those columns are ON DELETE RESTRICT, so the worst case without
    # this guard is an ugly 500 instead of a clean 409.
    #
    # A grant is different in kind: dropping one does not orphan a record, it
    # WIDENS somebody. A user narrowed to exactly this region falls back to "no
    # grants", which `core/access_policy.py` defines as *every* region — so an
    # administrator tidying the catalogue would have handed that person
    # organisation-wide pipeline without asking for it and without being told.
    # The reference is RESTRICT for that reason, and this names the people
    # affected so the refusal is actionable rather than cryptic.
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
