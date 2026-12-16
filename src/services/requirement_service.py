"""Requirements: the soft-delete lifecycle, and the way back from it.

WHY THIS IS A SEPARATE MODULE
-----------------------------
`Requirement` is a business record, so rule 13 applies to it exactly as it does
to accounts, contacts, leads and opportunities: Create · Read · Update ·
Deactivate ⇄ Reactivate · soft-Delete, fully recoverable, purge only from the
recycle bin.

The delete half shipped and the recovery half did not. `RecycleBinService`
dispatches on an entity name to a service with `list_deleted` and
`bulk_restore`; `StaffingService` has neither, and could not simply be given
them, because it already answers for leads — a bare `list_deleted` on a class
that handles two entity kinds names neither.

So requirements get their own service, matching the one-service-per-entity
shape the other four already have. This is also the first slice of the seam
that `staffing_service.py` (near 3,000 lines) needs anyway: the write path for
one entity, split off where the split was forced.

WHAT IS *NOT* HERE
------------------
`StaffingService` keeps requirement creation, positions, stages, money and the
read models. Moving those is a larger refactor with its own risk, and doing it
under a bug fix would hide the fix. `delete_requirement` now delegates here, so
there is exactly one implementation of the delete, not two.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import func, select

from src.core.division import STAFFING, STAFFING_MANAGER_ROLES
from src.core.exceptions import PermissionDenied
from src.models.requirement import Requirement
from src.services.base import TenantScopedService


class RequirementService(TenantScopedService):
    """Soft-delete, restore and the recycle-bin read for requirements."""

    # ---------------------------------------------------------------- guards

    def _assert_staffing(self) -> None:
        # Identical to StaffingService's. An administrator viewing the Staffing
        # division passes, which is what lets the recycle bin work for the one
        # role that can purge.
        if self.division != STAFFING:
            raise PermissionDenied(
                "This is part of Talent Solutions. Switch to that division to use it.",
                details={"division": self.division, "code": "division_refused"},
            )

    def _scope(self, stmt, *, deleted: bool):
        """Iron Rule 4, exactly as the live list applies it.

        The division layer is not spelled out here: `db/division_scope.py`
        filters every ORM select on the request session. Org, region and
        ownership are, because those are the layers the shared helpers own.
        """
        stmt = stmt.where(Requirement.org_id == self.org_id).where(
            Requirement.is_deleted.is_(deleted)
        )
        stmt = self.apply_region_scope(stmt, Requirement.region_id)
        stmt = self.apply_ownership_scope(stmt, Requirement.owner_user_id)
        return stmt

    # ----------------------------------------------------------- the lifecycle

    async def soft_delete(self, req_id: uuid.UUID) -> None:
        """Remove a requirement from every list, recoverably.

        Manager+ (`STAFFING_MANAGER_ROLES`), mirroring `DELETE_ROLES` on the
        Services side: a recruiter works requirements, they do not retire them.
        """
        self._assert_staffing()
        self.require_role(*sorted(STAFFING_MANAGER_ROLES))
        req = await self._get(req_id, deleted=False)
        req.is_deleted = True
        req.deleted_at = datetime.now(UTC)
        req.deleted_by = self.actor.user_id
        await self.session.flush()
        await self.write_audit(
            action="staffing.requirement_deleted",
            entity_type="requirements",
            entity_id=req.id,
            context={"by_role": self.actor.role},
        )

    async def list_deleted(
        self, *, limit: int = 50, offset: int = 0
    ) -> tuple[list[Requirement], int]:
        """Soft-deleted requirements this actor may see — the recycle-bin read.

        Its own query rather than a flag on the live list, so a deleted row can
        never surface in a normal listing by accident. Role gating belongs to
        the caller (`RecycleBinService`), as it does for the other four.
        """
        # `org_id` is repeated at every statement site even though `_scope`
        # applies it, because `scripts/audit_tenancy.py` reads statements
        # statically and cannot follow a helper. The same redundancy is in
        # `AccountService.list_deleted` and `StaffingService._get_req`, for the
        # same reason: a tenancy predicate a linter cannot see is one nobody
        # can prove.
        items = self._scope(
            select(Requirement).where(Requirement.org_id == self.org_id), deleted=True
        )
        total_stmt = self._scope(
            select(func.count(Requirement.id)).where(Requirement.org_id == self.org_id),
            deleted=True,
        )
        total = int((await self.session.execute(total_stmt)).scalar() or 0)
        items = items.order_by(Requirement.deleted_at.desc()).limit(limit).offset(offset)
        rows = list((await self.session.execute(items)).scalars().all())
        return rows, total

    async def bulk_restore(self, ids: list[uuid.UUID]) -> int:
        """Undo a soft-delete. Manager+, scoped, audited.

        Positions come back with the requirement: they are CASCADE-owned rows
        that were never separately flagged, so restoring the parent restores
        the won and lost seats intact — which is the whole reason this had to
        exist before anyone pressed Delete in anger.
        """
        self._assert_staffing()
        self.require_role(*sorted(STAFFING_MANAGER_ROLES))
        if not ids:
            return 0
        await self.assert_all_in_org(Requirement, ids, label="requirements")
        stmt = self._scope(
            select(Requirement)
            .where(Requirement.org_id == self.org_id)
            .where(Requirement.id.in_(ids)),
            deleted=True,
        )
        n = 0
        for req in (await self.session.execute(stmt)).scalars().all():
            req.is_deleted = False
            req.deleted_at = None
            req.deleted_by = None
            n += 1
            await self.write_audit(
                action="staffing.requirement_restored",
                entity_type="requirements",
                entity_id=req.id,
                context={"by_role": self.actor.role, "bulk": True},
            )
        await self.session.flush()
        return n

    # ---------------------------------------------------------------- helpers

    async def _get(self, req_id: uuid.UUID, *, deleted: bool) -> Requirement:
        from src.core.exceptions import NotFound

        stmt = self._scope(
            select(Requirement)
            .where(Requirement.org_id == self.org_id)
            .where(Requirement.id == req_id),
            deleted=deleted,
        )
        row = (await self.session.execute(stmt)).scalars().first()
        if row is None:
            # Same 404 whether it is missing, in another org, in another
            # region or not deleted — never a different answer that would
            # confirm a record exists somewhere out of scope.
            raise NotFound("Opportunity not found.")
        return row
