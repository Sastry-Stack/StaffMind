
from __future__ import annotations

import uuid
from typing import Any, ClassVar

from src.core.exceptions import Conflict, NotFound, Validation
from src.services.base import DELETE_ROLES, PURGE_ROLES, TenantScopedService

ENTITIES: tuple[str, ...] = (
    "accounts",
    "contacts",
    "leads",
    "opportunities",
    "requirements",
    "documents",
)

ADMIN_ONLY_ENTITIES: frozenset[str] = frozenset({"documents"})


class RecycleBinService(TenantScopedService):

    def _gate(self, entity: str | None = None) -> None:
        if entity in ADMIN_ONLY_ENTITIES:
            self.require_role(*PURGE_ROLES)
            return
        self.require_role(*DELETE_ROLES)

    def _gate_purge(self) -> None:
        self.require_role(*PURGE_ROLES)

    def _service(self, entity: str) -> Any:
        if entity not in ENTITIES:
            raise Validation(
                f"Unknown entity {entity!r}.",
                details={"allowed": list(ENTITIES)},
            )
        if entity == "accounts":
            from src.services.account_service import AccountService

            return AccountService(self.session, self.actor)
        if entity == "contacts":
            from src.services.contact_service import ContactService

            return ContactService(self.session, self.actor)
        if entity == "leads":
            from src.services.lead_service import LeadService

            return LeadService(self.session, self.actor)
        if entity == "requirements":
            from src.services.requirement_service import RequirementService

            return RequirementService(self.session, self.actor)
        if entity == "documents":
            from src.services.document_service import DocumentService

            return DocumentService(self.session, self.actor)
        from src.services.opportunity_service import OpportunityService

        return OpportunityService(self.session, self.actor)

    @staticmethod
    def _label(entity: str, row: Any) -> str:
        if entity == "documents":
            return getattr(row, "display_name", None) or "(unnamed document)"
        if entity == "contacts":
            parts = [getattr(row, "first_name", None), getattr(row, "last_name", None)]
            name = " ".join(p for p in parts if p).strip()
            return name or getattr(row, "email", None) or "(unnamed contact)"
        for attr in ("name", "subject", "title"):
            val = getattr(row, attr, None)
            if val:
                return str(val)
        return f"(unnamed {entity[:-1]})"

    async def _actor_names(self, rows: list[Any]) -> dict[uuid.UUID, str]:
        from sqlalchemy import select

        from src.models.user import User

        ids = {r.deleted_by for r in rows if r.deleted_by}
        if not ids:
            return {}
        res = await self.session.execute(
            select(User.id, User.first_name, User.last_name, User.email)
            .where(User.org_id == self.org_id)
            .where(User.id.in_(ids))
        )
        out: dict[uuid.UUID, str] = {}
        for uid, first, last, email in res.all():
            name = " ".join(p for p in (first, last) if p).strip()
            out[uid] = name or email or str(uid)
        return out

    async def _document_parents(self, rows: list[Any]) -> dict[uuid.UUID, dict[str, str]]:
        from sqlalchemy import select

        from src.models.account import Account
        from src.models.contact import Contact
        from src.models.lead import Lead
        from src.models.opportunity import Opportunity

        by_type: dict[str, set] = {}
        for r in rows:
            by_type.setdefault(r.entity_type.value, set()).add(r.entity_id)

        resolved: dict[str, dict] = {}
        models = {
            "account": (Account, (Account.name,)),
            "opportunity": (Opportunity, (Opportunity.name,)),
            "lead": (Lead, (Lead.subject,)),
            "contact": (Contact, (Contact.first_name, Contact.last_name)),
        }
        for etype, ids in by_type.items():
            spec = models.get(etype)
            if not spec or not ids:
                continue
            model, cols = spec
            res = (
                await self.session.execute(
                    select(model.id, *cols)
                    .where(model.org_id == self.org_id)
                    .where(model.id.in_(ids))
                )
            ).all()
            resolved[etype] = {
                row[0]: " ".join(str(p) for p in row[1:] if p).strip()
                for row in res
            }

        out: dict[uuid.UUID, dict[str, str]] = {}
        for r in rows:
            etype = r.entity_type.value
            out[r.id] = {
                "type": etype,
                "name": resolved.get(etype, {}).get(r.entity_id, ""),
            }
        return out

    async def list_deleted(
        self, *, entity: str, limit: int = 50, offset: int = 0
    ) -> dict[str, Any]:
        self._gate(entity)
        svc = self._service(entity)
        rows, total = await svc.list_deleted(limit=limit, offset=offset)
        names = await self._actor_names(rows)
        parents = (
            await self._document_parents(rows) if entity == "documents" else {}
        )
        return {
            "entity": entity,
            "total": total,
            "items": [
                {
                    "id": str(r.id),
                    "entity": entity,
                    "label": self._label(entity, r),
                    "deleted_at": r.deleted_at.isoformat() if r.deleted_at else None,
                    "deleted_by": str(r.deleted_by) if r.deleted_by else None,
                    "deleted_by_name": names.get(r.deleted_by) if r.deleted_by else None,
                    **(
                        {
                            "parent_entity_type": parents[r.id]["type"],
                            "parent_label": parents[r.id]["name"] or None,
                        }
                        if r.id in parents else {}
                    ),
                }
                for r in rows
            ],
        }

    async def counts(self) -> dict[str, int]:
        self._gate()
        out: dict[str, int] = {}
        for entity in ENTITIES:
            if entity in ADMIN_ONLY_ENTITIES and self.actor.role not in PURGE_ROLES:
                continue
            _, total = await self._service(entity).list_deleted(limit=1, offset=0)
            out[entity] = total
        return out

    _BLOCKERS: ClassVar[tuple[tuple[str, str], ...]] = (
        (
            "revenue_actuals",
            "Realized revenue (actuals) is recorded against this record. Purging it "
            "would leave the revenue ledger pointing at nothing. Resolve the actuals "
            "with a signed correction first.",
        ),
        (
            "contacts",
            "Contacts still belong to this account. Delete or move them first.",
        ),
        (
            "opportunities",
            "Opportunities still reference this record. Delete those first — "
            "permanently, if they should go too.",
        ),
        (
            "requirements",
            "Staffing requirements still reference this record. Delete those "
            "first — permanently, if they should go too.",
        ),
    )

    async def purge(self, *, entity: str, record_id: uuid.UUID) -> dict[str, Any]:
        self._gate_purge()
        svc = self._service(entity)
        page = await svc.list_deleted(limit=500, offset=0)
        rows = page[0] if isinstance(page, tuple) else page
        target = next((r for r in rows if r.id == record_id), None)
        if target is None:
            raise NotFound(
                "No deleted record to purge. Only a record already in the recycle "
                "bin can be permanently deleted.",
                details={"entity": entity, "id": str(record_id)},
            )

        label = self._label(entity, target)
        await self.write_audit(
            action=f"{entity[:-1]}.purged",
            entity_type=entity,
            entity_id=record_id,
            context={"by_role": self.actor.role, "label": label, "permanent": True},
        )

        from sqlalchemy.exc import IntegrityError

        try:
            async with self.session.begin_nested():
                await self.session.delete(target)
                await self.session.flush()
        except IntegrityError as exc:
            detail = str(getattr(exc, "orig", exc))
            for fragment, message in self._BLOCKERS:
                if fragment in detail:
                    raise Conflict(message, details={"entity": entity}) from exc
            raise Conflict(
                "This record is still referenced by other data, so it cannot be "
                "permanently deleted yet.",
                details={"entity": entity},
            ) from exc

        if entity == "documents":
            if not await svc.delete_blob(target):
                await self.write_audit(
                    action="document.blob_orphaned",
                    entity_type="documents",
                    entity_id=record_id,
                    context={
                        "label": label,
                        "container": target.storage_container,
                        "reason": "purge removed the row; the stored object did not go",
                    },
                )

        return {"entity": entity, "id": str(record_id), "label": label,
                "permanent": True}

    async def restore(self, *, entity: str, record_id: uuid.UUID) -> None:
        self._gate(entity)
        svc = self._service(entity)
        restored = await svc.bulk_restore([record_id])
        if not restored:
            raise NotFound(
                "No deleted record to restore.",
                details={"entity": entity, "id": str(record_id)},
            )
