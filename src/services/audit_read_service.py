"""Audit history — the read side. READ-ONLY: no method here writes anything.

`audit_logs` has been written to since 0001 and read by nothing. This service is
the reader, and it has three jobs the raw table cannot do on its own:

  1. NORMALIZE. `context` grew five incompatible shapes. `audit_rules.normalize`
     collapses them; this service just calls it. No shape logic lives here.

  2. RESOLVE. Foreign keys are stored as bare UUIDs — a real row reads
     {"prior": "ec3b631d-…", "new": "aa5461e2-…"}. Rendering that is useless, so
     ids are resolved to names in ONE batched pass (the `_resolve_activity_names`
     idiom in routers/activities.py). An id that no longer resolves becomes
     "(deleted)" rather than an error: `audit_logs` holds no FK to the business
     tables, so history deliberately OUTLIVES the record (see
     tests/integration/test_recycle_bin_live.py::test_the_audit_trail_survives_the_purge).

  3. SCOPE. Two different rules, deliberately:
       * `for_record` gates by DELEGATION — it calls the entity's own service
         `get()`, which already enforces Iron Rule 4 (org + region +
         restricted-partner) and 404s an out-of-scope id. Re-implementing that
         check here would be a second copy of the security boundary.
       * `global_log` is admin-only and org-filtered, and additionally drops
         `auth.*` / `email.*` rows: those carry email addresses and identity
         provider ids, and are a SECURITY log with a different audience.

WHY `include_system` DEFAULTS TO FALSE. `claim.status_refreshed` alone is 119 of
176 opportunity rows in dev — CLM sync polling, attributed to a real user, so it
cannot be filtered by "no actor". Shown by default it would bury the handful of
edits a person actually came to see.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Select, or_, select

from src.core.exceptions import PermissionDenied
from src.models.audit_log import AuditLog
from src.services import audit_rules as rules
from src.services.base import TenantScopedService, humanize_role

#: Who may read the ORG-WIDE log. Deliberately the narrow admin pair, matching
#: every other Settings admin surface (`/settings/users`, `/settings/regions`,
#: the recycle bin). A record's OWN history is not gated here at all — it rides
#: the entity's own visibility, so whoever can open the record can see what
#: happened to it.
GLOBAL_LOG_ROLES: frozenset[str] = frozenset({"org_admin", "super_admin"})

#: Hard ceiling per page. Mirrors `agent_decision_service.history_for_entity`'s
#: clamp idiom — a silly `limit` is bounded, never an error.
_MAX_LIMIT = 200


class AuditReadService(TenantScopedService):
    """Read-only reader over `audit_logs`. Never writes."""

    # ---------------------------------------------------------------- record

    async def for_record(
        self,
        *,
        entity_type: str,
        entity_id: uuid.UUID,
        include_system: bool = False,
        limit: int = 25,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        """One record's history, newest first, with direct-child events rolled up.

        Visibility is INHERITED, not re-checked: `_authorize_record` resolves the
        record through its own service, which 404s anything outside the actor's
        org / region / partner scope. That is the same delegation
        `OpportunityWorkspaceService` uses to authorize its own audit read.

        Roll-up is DIRECT CHILDREN ONLY — a deal shows its proposals and
        approvals, an account shows its contacts. Never grandchildren: an
        account pulling in every contact's every deal's every quote would drown
        the thing the reader opened.
        """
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

    # ---------------------------------------------------------------- global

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
        """The org-wide log. Admin-only.

        Note this is NOT region-scoped, on purpose: an org admin auditing their
        own tenant is the one actor for whom a partial view would be misleading.
        It IS org-scoped — tenancy is never optional.
        """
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

        # Default to the StaffMind entity types rather than everything, so the page
        # opens on the records a StaffMind user recognises.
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
        """The distinct actions present, with counts — so the global page's
        filter offers only what actually exists rather than 200 dead options."""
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

    # ------------------------------------------------------------- internals

    async def _authorize_record(self, entity_type: str, entity_id: uuid.UUID) -> None:
        """Resolve the record through ITS OWN service so Iron Rule 4 is
        inherited. A cross-org / cross-region / non-permitted id raises the
        service's own 404 before a single audit row is read."""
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
        """Direct children whose own audit rows belong on this record's history.

        Deliberately narrow. Activities are excluded: they already have their own
        first-class timeline on every one of these pages, and duplicating them
        into the change history would make the two views compete.
        """
        ids: list[uuid.UUID] = []
        if entity_type == "opportunities":
            from src.models.approval_request import ApprovalRequest
            from src.models.quote import Quote

            ids += list((await self.session.execute(
                select(Quote.id)
                .where(Quote.org_id == self.org_id)
                .where(Quote.opportunity_id == entity_id)
            )).scalars().all())
            # ApprovalRequest links generically via (entity_type, entity_id).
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
        """auth.* / email.* never appear in a StaffMind audit surface."""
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

        # `created_at` defaults to now(), which in Postgres is TRANSACTION start
        # time — rows written in one transaction share a timestamp exactly and
        # would otherwise come back in arbitrary physical order, so the list
        # would reshuffle between reads. The id tie-break makes it stable.
        rows = list((await self.session.execute(
            stmt.order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
            .limit(max(1, min(limit, _MAX_LIMIT)))
            .offset(max(0, offset))
        )).scalars().all())

        return await self._render(rows), total

    async def _render(self, rows: list[AuditLog]) -> list[dict[str, Any]]:
        """Normalize + resolve, in one batched pass over the whole page."""
        if not rows:
            return []

        normalized = [(r, rules.normalize(r.action, r.context)) for r in rows]

        # Collect every id needing a name, by kind, across the page.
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
        """A resolved name for a foreign key, else a humanized scalar.

        An unresolvable id renders "(deleted)" — audit history outlives the row
        it describes, so this is the NORMAL case for a purged record, not a bug.
        """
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
        """One query per KIND, never per row (the `_resolve_activity_names`
        idiom). Org-filtered: a name from another tenant must never leak into a
        label, even though the id came from our own audit row."""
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
        """Names for the RECORDS the rows are about — needed by the global log,
        where a row's own record is the primary column."""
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
    """A context value that IS a uuid, else None. Values arrive from JSONB as
    strings, so this is a parse, not a cast."""
    if isinstance(value, uuid.UUID):
        return value
    if isinstance(value, str):
        try:
            return uuid.UUID(value)
        except (ValueError, AttributeError):
            return None
    return None
