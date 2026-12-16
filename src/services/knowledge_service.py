"""Knowledge Base service — tenant-scoped CRUD.

Reading is open to any org member. Authoring (create/update/delete) is
gated to leadership/ops/admin roles — the same set that curates other
shared org content.
"""

# SCOPE-EXEMPT (region layer only):
#   knowledge articles are org-readable by design (006 §9, v1 is org-readable- only).
# The ORG predicate is NOT exempt and is linted separately — see
# scripts/tenancy_allowlist.py for why the two axes are kept apart.

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import select

from src.core.exceptions import NotFound
from src.models.knowledge_article import KnowledgeArticle
from src.services.base import TenantScopedService

_AUTHOR_ROLES = ("sales_manager", "sales_ops", "marketing_lead", "exec", "org_admin", "super_admin")


class KnowledgeService(TenantScopedService):
    async def list(self, *, category: str | None = None, search: str | None = None) -> list[KnowledgeArticle]:
        stmt = (
            select(KnowledgeArticle)
            .where(KnowledgeArticle.org_id == self.org_id)
            .where(KnowledgeArticle.is_deleted.is_(False))
            .order_by(KnowledgeArticle.updated_at.desc())
        )
        if category:
            stmt = stmt.where(KnowledgeArticle.category == category)
        rows = list((await self.session.execute(stmt)).scalars().all())
        if search:
            q = search.lower()
            rows = [
                a for a in rows
                if q in a.title.lower() or q in (a.body or "").lower() or q in (a.tags or "").lower()
            ]
        return rows

    async def get(self, article_id: uuid.UUID) -> KnowledgeArticle:
        row = (
            await self.session.execute(
                select(KnowledgeArticle)
                .where(KnowledgeArticle.id == article_id)
                .where(KnowledgeArticle.org_id == self.org_id)
                .where(KnowledgeArticle.is_deleted.is_(False))
            )
        ).scalar_one_or_none()
        if row is None:
            raise NotFound("Knowledge article not found.")
        return row

    async def create(
        self, *, title: str, category: str, body: str, tags: str | None, is_published: bool
    ) -> KnowledgeArticle:
        self.require_role(*_AUTHOR_ROLES)
        art = KnowledgeArticle(
            org_id=self.org_id,
            title=title,
            category=category,
            body=body,
            tags=tags,
            is_published=is_published,
            author_user_id=self.actor.user_id,
        )
        self.session.add(art)
        await self.session.flush()
        await self.write_audit(
            action="knowledge.created",
            entity_type="knowledge_articles",
            entity_id=art.id,
            context={"title": title, "category": category},
        )
        return art

    async def update(self, article_id: uuid.UUID, **fields) -> KnowledgeArticle:
        self.require_role(*_AUTHOR_ROLES)
        art = await self.get(article_id)
        for k in ("title", "category", "body", "tags", "is_published"):
            if k in fields and fields[k] is not None:
                setattr(art, k, fields[k])
        await self.write_audit(
            action="knowledge.updated",
            entity_type="knowledge_articles",
            entity_id=art.id,
            context={"fields": [k for k in fields if fields[k] is not None]},
        )
        return art

    async def delete(self, article_id: uuid.UUID) -> None:
        self.require_role(*_AUTHOR_ROLES)
        art = await self.get(article_id)
        art.is_deleted = True
        art.deleted_at = datetime.now(UTC)
        art.deleted_by = self.actor.user_id
        await self.write_audit(
            action="knowledge.deleted",
            entity_type="knowledge_articles",
            entity_id=art.id,
            context={},
        )
