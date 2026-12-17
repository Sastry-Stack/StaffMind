
from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import func, select

from src.core.division import STAFFING, STAFFING_MANAGER_ROLES
from src.core.exceptions import PermissionDenied
from src.models.requirement import Requirement
from src.services.base import TenantScopedService


class RequirementService(TenantScopedService):


    def _assert_staffing(self) -> None:
        if self.division != STAFFING:
            raise PermissionDenied(
                "This is part of Talent Solutions. Switch to that division to use it.",
                details={"division": self.division, "code": "division_refused"},
            )

    def _scope(self, stmt, *, deleted: bool):
        stmt = stmt.where(Requirement.org_id == self.org_id).where(
            Requirement.is_deleted.is_(deleted)
        )
        stmt = self.apply_region_scope(stmt, Requirement.region_id)
        stmt = self.apply_ownership_scope(stmt, Requirement.owner_user_id)
        return stmt


    async def soft_delete(self, req_id: uuid.UUID) -> None:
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
            raise NotFound("Opportunity not found.")
        return row
