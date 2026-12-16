"""Email template service — tenant-scoped CRUD.

Reading open to any org member; authoring gated to leadership/ops/
marketing/admin. No SMTP/Graph dependency — templates are content the
UI renders into the user's mail client.
"""

# SCOPE-EXEMPT (region layer only):
#   email templates are an org-wide catalogue, like service offerings.
# The ORG predicate is NOT exempt and is linted separately — see
# scripts/tenancy_allowlist.py for why the two axes are kept apart.

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import select

from src.core.exceptions import NotFound
from src.models.email_template import EmailTemplate
from src.services.base import TenantScopedService

_AUTHOR_ROLES = ("sales_manager", "sales_ops", "marketing_lead", "exec", "org_admin", "super_admin")


class EmailTemplateService(TenantScopedService):
    async def list(self, *, category: str | None = None, search: str | None = None) -> list[EmailTemplate]:
        stmt = (
            select(EmailTemplate)
            .where(EmailTemplate.org_id == self.org_id)
            .where(EmailTemplate.is_deleted.is_(False))
            .order_by(EmailTemplate.updated_at.desc())
        )
        if category:
            stmt = stmt.where(EmailTemplate.category == category)
        rows = list((await self.session.execute(stmt)).scalars().all())
        if search:
            q = search.lower()
            rows = [
                t for t in rows
                if q in t.name.lower() or q in (t.subject or "").lower() or q in (t.body or "").lower()
            ]
        return rows

    async def get(self, template_id: uuid.UUID) -> EmailTemplate:
        row = (
            await self.session.execute(
                select(EmailTemplate)
                .where(EmailTemplate.id == template_id)
                .where(EmailTemplate.org_id == self.org_id)
                .where(EmailTemplate.is_deleted.is_(False))
            )
        ).scalar_one_or_none()
        if row is None:
            raise NotFound("Email template not found.")
        return row

    async def create(self, *, name: str, category: str, subject: str, body: str, is_shared: bool) -> EmailTemplate:
        self.require_role(*_AUTHOR_ROLES)
        tpl = EmailTemplate(
            org_id=self.org_id, name=name, category=category, subject=subject,
            body=body, is_shared=is_shared, author_user_id=self.actor.user_id,
        )
        self.session.add(tpl)
        await self.session.flush()
        await self.write_audit(
            action="email_template.created", entity_type="email_templates",
            entity_id=tpl.id, context={"name": name, "category": category},
        )
        return tpl

    async def update(self, template_id: uuid.UUID, **fields) -> EmailTemplate:
        self.require_role(*_AUTHOR_ROLES)
        tpl = await self.get(template_id)
        for k in ("name", "category", "subject", "body", "is_shared"):
            if k in fields and fields[k] is not None:
                setattr(tpl, k, fields[k])
        await self.write_audit(
            action="email_template.updated", entity_type="email_templates",
            entity_id=tpl.id, context={"fields": [k for k in fields if fields[k] is not None]},
        )
        return tpl

    async def delete(self, template_id: uuid.UUID) -> None:
        self.require_role(*_AUTHOR_ROLES)
        tpl = await self.get(template_id)
        tpl.is_deleted = True
        tpl.deleted_at = datetime.now(UTC)
        tpl.deleted_by = self.actor.user_id
        await self.write_audit(
            action="email_template.deleted", entity_type="email_templates",
            entity_id=tpl.id, context={},
        )
