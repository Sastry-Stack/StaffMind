"""BookmarkService — a user's pinned records (self-scoped, tenant-scoped).

A bookmark is personal: a user only ever sees, adds, or removes their own.
No cross-user visibility, no role gate (your own shortcuts). Tenant scope via
org_id is still enforced. Add is idempotent (re-bookmarking refreshes the
label); remove is by (entity_type, entity_id) so the caller doesn't need the
bookmark id.
"""

from __future__ import annotations

import uuid

from sqlalchemy import delete, select

from src.core.exceptions import Validation
from src.models.bookmark import BOOKMARKABLE_TYPES, Bookmark
from src.services.base import TenantScopedService


class BookmarkService(TenantScopedService):
    async def list_mine(self) -> list[Bookmark]:
        rows = (
            await self.session.execute(
                select(Bookmark)
                .where(Bookmark.org_id == self.org_id)
                .where(Bookmark.user_id == self.actor.user_id)
                .order_by(Bookmark.created_at.desc())
            )
        ).scalars().all()
        return list(rows)

    async def add(self, *, entity_type: str, entity_id: uuid.UUID, label: str) -> Bookmark:
        et = (entity_type or "").strip().lower()
        if et not in BOOKMARKABLE_TYPES:
            raise Validation(
                f"Cannot bookmark {entity_type!r}.",
                details={"allowed": sorted(BOOKMARKABLE_TYPES)},
            )
        existing = (
            await self.session.execute(
                select(Bookmark)
                .where(Bookmark.org_id == self.org_id)
                .where(Bookmark.user_id == self.actor.user_id)
                .where(Bookmark.entity_type == et)
                .where(Bookmark.entity_id == entity_id)
            )
        ).scalar_one_or_none()
        if existing is not None:
            existing.label = label[:255]  # refresh the denormalized name
            await self.session.flush()
            return existing
        row = Bookmark(
            org_id=self.org_id,
            user_id=self.actor.user_id,
            entity_type=et,
            entity_id=entity_id,
            label=label[:255],
        )
        self.session.add(row)
        await self.session.flush()
        return row

    async def remove(self, *, entity_type: str, entity_id: uuid.UUID) -> int:
        """Delete by (type, id) — idempotent. Returns rows removed (0 or 1)."""
        result = await self.session.execute(
            delete(Bookmark)
            .where(Bookmark.org_id == self.org_id)
            .where(Bookmark.user_id == self.actor.user_id)
            .where(Bookmark.entity_type == (entity_type or "").strip().lower())
            .where(Bookmark.entity_id == entity_id)
        )
        return result.rowcount or 0
