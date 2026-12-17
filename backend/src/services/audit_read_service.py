
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Select, or_, select

from src.core.exceptions import PermissionDenied
from src.models.audit_log import AuditLog
from src.services import audit_rules as rules
from src.services.base import TenantScopedService, humanize_role

GLOBAL_LOG_ROLES: frozenset[str] = frozenset({"org_admin", "super_admin"})

_MAX_LIMIT = 200


class AuditReadService(TenantScopedService):


    async def for_record(
        self,
        *,
        entity_type: str,
        entity_id: uuid.UUID,
        include_system: bool = False,
        limit: int = 25,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        if entity_type not in rules.AUDITABLE_RECORD_TYPES:
            from src.core.exceptions import Validation
            raise Validation(
                f"{entity_type!r} has no record history surface.",
                details={"allowed": list(rules.AUDITABLE_RECORD_TYPES)},
            )
        await self._authorize_record(entity_type, entity_id)

        child_ids = await self._child_ids(entity_type, entity_id)
        anchor = AuditLog.entity_id == entity_id
        if child_ids:
            anchor = or_(anchor, AuditLog.entity_id.in_(child_ids))

        stmt = select(AuditLog).where(AuditLog.org_id == self.org_id).where(anchor)
        stmt = self._exclude_security_rows(stmt)
        if not include_system:
            stmt = self._exclude_system_rows(stmt)

        return await self._page(stmt, limit=limit, offset=offset)


    async def global_log(
        self,
        *,
        entity_types: list[str] | None = None,
        actions: list[str] | None = None,
        user_ids: list[uuid.UUID] | None = None,
        entity_id: uuid.UUID | None = None,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
        include_system: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        if self.actor.role not in GLOBAL_LOG_ROLES:
            raise PermissionDenied(
                f"The {humanize_role(self.actor.role)} role isn't permitted to "
                "read the organisation-wide audit log.",
                details={"required_any_of": sorted(GLOBAL_LOG_ROLES)},
            )

        stmt = select(AuditLog).where(AuditLog.org_id == self.org_id)
        stmt = self._exclude_security_rows(stmt)
        if not include_system:
            stmt = self._exclude_system_rows(stmt)

        wanted = [e for e in (entity_types or rules.STAFFMIND_ENTITY_TYPES)
                  if e in rules.STAFFMIND_ENTITY_TYPES]
        if not wanted:
            return [], 0
        stmt = stmt.where(AuditLog.entity_type.in_(wanted))

        if actions:
            stmt = stmt.where(AuditLog.action.in_(actions))
        if user_ids:
            stmt = stmt.where(AuditLog.user_id.in_(user_ids))
        if entity_id is not None:
            stmt = stmt.where(AuditLog.entity_id == entity_id)
        if date_from is not None:
            stmt = stmt.where(AuditLog.created_at >= date_from)
        if date_to is not None:
            stmt = stmt.where(AuditLog.created_at <= date_to)

        return await self._page(stmt, limit=limit, offset=offset)

    async def action_facets(self) -> list[dict[str, Any]]:
        if self.actor.role not in GLOBAL_LOG_ROLES:
            raise PermissionDenied("Not permitted to read the audit log.")
        from sqlalchemy import func

        stmt = (
            select(AuditLog.action, func.count(AuditLog.id))
            .where(AuditLog.org_id == self.org_id)
            .where(AuditLog.entity_type.in_(rules.STAFFMIND_ENTITY_TYPES))
            .group_by(AuditLog.action)
            .order_by(func.count(AuditLog.id).desc())
        )
        rows = (await self.session.execute(stmt)).all()
        return [
            {
                "action": a,
                "label": rules.action_label(a),
                "category": rules.categorize(a),
                "count": int(n),
            }
            for a, n in rows
        ]


    async def _authorize_record(self, entity_type: str, entity_id: uuid.UUID) -> None:
        if entity_type == "accounts":
            from src.services.account_service import AccountService
            await AccountService(self.session, self.actor).get(entity_id)
        elif entity_type == "leads":
            from src.services.lead_service import LeadService
            await LeadService(self.session, self.actor).get(entity_id)
        elif entity_type == "opportunities":
            from src.services.opportunity_service import OpportunityService
            await OpportunityService(self.session, self.actor).get(entity_id)
        elif entity_type == "contacts":
            from src.services.contact_service import ContactService
            await ContactService(self.session, self.actor).get(entity_id)

    async def _child_ids(self, entity_type: str, entity_id: uuid.UUID) -> list[uuid.UUID]:
        ids: list[uuid.UUID] = []
        if entity_type == "opportunities":
            from src.models.approval_request import ApprovalRequest
            from src.models.quote import Quote

            ids += list((await self.session.execute(
                select(Quote.id)
                .where(Quote.org_id == self.org_id)
                .where(Quote.opportunity_id == entity_id)
            )).scalars().all())
            ids += list((await self.session.execute(
                select(ApprovalRequest.id)
                .where(ApprovalRequest.org_id == self.org_id)
                .where(ApprovalRequest.entity_type == "opportunities")
                .where(ApprovalRequest.entity_id == entity_id)
            )).scalars().all())
        elif entity_type == "accounts":
            from src.models.contact import Contact

            ids += list((await self.session.execute(
                select(Contact.id)
                .where(Contact.org_id == self.org_id)
                .where(Contact.account_id == entity_id)
            )).scalars().all())
        return ids

    def _exclude_system_rows(self, stmt: Select) -> Select:
        for prefix in rules._SYSTEM_PREFIXES:
            stmt = stmt.where(~AuditLog.action.startswith(prefix))
        if rules._SYSTEM_ACTIONS:
            stmt = stmt.where(AuditLog.action.notin_(list(rules._SYSTEM_ACTIONS)))
        return stmt

    def _exclude_security_rows(self, stmt: Select) -> Select:
        for prefix in ("auth.", "email."):
            stmt = stmt.where(~AuditLog.action.startswith(prefix))
        return stmt

    async def _page(
        self, stmt: Select, *, limit: int, offset: int
    ) -> tuple[list[dict[str, Any]], int]:
        from sqlalchemy import func

        total = int((await self.session.execute(
            select(func.count()).select_from(stmt.subquery())
        )).scalar() or 0)

        rows = list((await self.session.execute(
            stmt.order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
            .limit(max(1, min(limit, _MAX_LIMIT)))
            .offset(max(0, offset))
        )).scalars().all())

        return await self._render(rows), total

    async def _render(self, rows: list[AuditLog]) -> list[dict[str, Any]]:
        if not rows:
            return []

        normalized = [(r, rules.normalize(r.action, r.context)) for r in rows]

        wanted: dict[str, set[uuid.UUID]] = {}
        for _row, entry in normalized:
            for diff in entry.changes:
                if not diff.fk_kind:
                    continue
                for raw in (diff.previous, diff.current):
                    parsed = _as_uuid(raw)
                    if parsed is not None:
                        wanted.setdefault(diff.fk_kind, set()).add(parsed)
        actor_ids = {r.user_id for r, _ in normalized if r.user_id}
        if actor_ids:
            wanted.setdefault("user", set()).update(actor_ids)
        entity_ids_by_type: dict[str, set[uuid.UUID]] = {}
        for r, _ in normalized:
            if r.entity_id:
                entity_ids_by_type.setdefault(r.entity_type, set()).add(r.entity_id)

        names = await self._resolve_names(wanted)
        entity_names = await self._resolve_entity_labels(entity_ids_by_type)

        out: list[dict[str, Any]] = []
        for r, entry in normalized:
            out.append({
                "id": str(r.id),
                "ts": r.created_at.isoformat() if r.created_at else None,
                "actor_name": names.get(("user", r.user_id)) if r.user_id else None,
                "actor_user_id": str(r.user_id) if r.user_id else None,
                "action": r.action,
                "action_label": entry.action_label,
                "category": entry.category,
                "entity_type": r.entity_type,
                "entity_id": str(r.entity_id) if r.entity_id else None,
                "entity_label": entity_names.get((r.entity_type, r.entity_id))
                if r.entity_id else None,
                "changes": [
                    {
                        "field": d.field,
                        "field_label": d.label,
                        "previous": self._value(d, d.previous, names),
                        "current": self._value(d, d.current, names),
                        "previous_missing": d.previous_missing,
                    }
                    for d in entry.changes
                ],
                "detail": entry.detail or None,
            })
        return out

    @staticmethod
    def _value(diff: Any, raw: Any, names: dict[tuple[str, uuid.UUID], str]) -> str | None:
        if diff.fk_kind:
            parsed = _as_uuid(raw)
            if parsed is not None:
                return names.get((diff.fk_kind, parsed)) or "(deleted)"
            if raw in (None, ""):
                return None
        return rules.display_value(raw)

    async def _resolve_names(
        self, wanted: dict[str, set[uuid.UUID]]
    ) -> dict[tuple[str, uuid.UUID], str]:
        out: dict[tuple[str, uuid.UUID], str] = {}
        if not wanted:
            return out

        if ids := wanted.get("user"):
            from src.models.user import User
            for uid, first, last, email in (await self.session.execute(
                select(User.id, User.first_name, User.last_name, User.email)
                .where(User.org_id == self.org_id).where(User.id.in_(ids))
            )).all():
                out[("user", uid)] = f"{first or ''} {last or ''}".strip() or email

        if ids := wanted.get("account"):
            from src.models.account import Account
            for aid, name in (await self.session.execute(
                select(Account.id, Account.name)
                .where(Account.org_id == self.org_id).where(Account.id.in_(ids))
            )).all():
                out[("account", aid)] = name

        if ids := wanted.get("contact"):
            from src.models.contact import Contact
            for cid, first, last in (await self.session.execute(
                select(Contact.id, Contact.first_name, Contact.last_name)
                .where(Contact.org_id == self.org_id).where(Contact.id.in_(ids))
            )).all():
                out[("contact", cid)] = f"{first or ''} {last or ''}".strip() or "Contact"

        if ids := wanted.get("region"):
            from src.models.region import Region
            for rid, name in (await self.session.execute(
                select(Region.id, Region.name)
                .where(Region.org_id == self.org_id)
                .where(Region.id.in_(ids))
            )).all():
                out[("region", rid)] = name

        if ids := wanted.get("service_offering"):
            from src.models.service_offering import ServiceOffering
            for sid, name in (await self.session.execute(
                select(ServiceOffering.id, ServiceOffering.name)
                .where(ServiceOffering.org_id == self.org_id)
                .where(ServiceOffering.id.in_(ids))
            )).all():
                out[("service_offering", sid)] = name

        if ids := wanted.get("industry_type"):
            from src.models.industry_type import IndustryType
            for iid, name in (await self.session.execute(
                select(IndustryType.id, IndustryType.name).where(IndustryType.id.in_(ids))
            )).all():
                out[("industry_type", iid)] = name

        return out

    async def _resolve_entity_labels(
        self, by_type: dict[str, set[uuid.UUID]]
    ) -> dict[tuple[str, uuid.UUID | None], str]:
        out: dict[tuple[str, uuid.UUID | None], str] = {}
        for entity_type, ids in by_type.items():
            if not ids:
                continue
            if entity_type == "accounts":
                from src.models.account import Account
                model, label = Account, Account.name
            elif entity_type == "leads":
                from src.models.lead import Lead
                model, label = Lead, Lead.subject
            elif entity_type == "opportunities":
                from src.models.opportunity import Opportunity
                model, label = Opportunity, Opportunity.name
            elif entity_type == "contacts":
                from src.models.contact import Contact
                for cid, first, last in (await self.session.execute(
                    select(Contact.id, Contact.first_name, Contact.last_name)
                    .where(Contact.org_id == self.org_id).where(Contact.id.in_(ids))
                )).all():
                    out[("contacts", cid)] = f"{first or ''} {last or ''}".strip() or "Contact"
                continue
            elif entity_type == "quotes":
                from src.models.quote import Quote
                for qid, version in (await self.session.execute(
                    select(Quote.id, Quote.version)
                    .where(Quote.org_id == self.org_id).where(Quote.id.in_(ids))
                )).all():
                    out[("quotes", qid)] = f"Proposal v{version}"
                continue
            else:
                continue
            for rid, name in (await self.session.execute(
                select(model.id, label)
                .where(model.org_id == self.org_id).where(model.id.in_(ids))
            )).all():
                out[(entity_type, rid)] = name
        return out


def _as_uuid(value: Any) -> uuid.UUID | None:
    if isinstance(value, uuid.UUID):
        return value
    if isinstance(value, str):
        try:
            return uuid.UUID(value)
        except (ValueError, AttributeError):
            return None
    return None
