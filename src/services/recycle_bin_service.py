"""Recycle bin — the admin view of soft-deleted business records, and restore.

Rule 13 makes every business-record delete a RECOVERABLE soft-delete, and every
delete dialog in the product promises exactly that: "recoverable by an admin;
nothing is permanently erased". That promise was not true through the product —
`bulk_restore` existed on all four services, but nothing listed a deleted record,
so recovery meant someone calling the API by hand. This service closes that gap.

Two laws it holds:

* **It owns no delete/restore logic.** Listing delegates to each entity's own
  `list_deleted`, and restoring delegates to that entity's `bulk_restore` —
  which already role-gates, audits, and reaches soft-deleted rows. There is
  therefore exactly one implementation of "restore an account", and it stays in
  AccountService (CLAUDE.md rule 12).
* **Iron Rule 4 is inherited, not re-implemented.** Every read goes through the
  owning service, so org + region + restricted-partner scoping is whatever that
  service already enforces. A region-scoped manager sees only their own region's
  deleted records; a restricted partner sees only their allow-list.

Hard delete lives here and ONLY here (`purge`), under rule 13's one governed
exception: admin-only, only on a record already soft-deleted, and refused by the
database where it would orphan realized revenue.
"""

from __future__ import annotations

import uuid
from typing import Any, ClassVar

from src.core.exceptions import Conflict, NotFound, Validation
from src.services.base import DELETE_ROLES, PURGE_ROLES, TenantScopedService

#: The business records rule 13 governs, then documents. Ordered for a stable
#: UI. (Merged 2026-12-11: Staffing's `requirements` and the main StaffMind's
#: `documents` were added to this list on two branches; both belong here.)
#:
#: `requirements` is Staffing's, and is listed here for the same reason as the
#: other four: it carries `SoftDeleteMixin`, so something has to be able to
#: bring it back. It shipped deletable and unrecoverable — with its
#: CASCADE-owned position rows, the won/lost seats that are Staffing's whole
#: outcome ledger — which is strictly worse than having no delete at all.
#:
#: A Staffing actor sees only requirements (the division filter empties the
#: other four for them); a Services actor sees only the other four, for the
#: same reason. Nothing here needs a division branch.
#: Tombstone: `tests/test_recycle_bin_covers_every_soft_delete.py`.
ENTITIES: tuple[str, ...] = (
    "accounts",
    "contacts",
    "leads",
    "opportunities",
    "requirements",
    "documents",
)

#: Documents are the odd one out and are gated HARDER than the rest of the bin
#: (admins only, not manager+). A document carries no region and no allow-list
#: of its own — every other read inherits Iron Rule 4 from its parent record,
#: and a cross-parent list has no parent to inherit from. Rather than hand-roll
#: four services' scope rules into one query (rules 6 + 12) or page a list whose
#: `total` cannot be honest, this tab is restricted to the actor for whom
#: `org_id` provably IS the whole scope: an admin, who per CLAUDE.md can be
#: neither region-scoped nor data-scope-restricted.
#:
#: The honest cost, stated rather than hidden: a `sales_manager` may delete a
#: document but cannot browse the bin to undo it. An admin can.
ADMIN_ONLY_ENTITIES: frozenset[str] = frozenset({"documents"})


class RecycleBinService(TenantScopedService):
    """Read + restore for soft-deleted business records."""

    def _gate(self, entity: str | None = None) -> None:
        # Whoever may delete may restore. Restoring is strictly less dangerous
        # than deleting, so a separate, narrower role would only strand records
        # nobody could bring back.
        if entity in ADMIN_ONLY_ENTITIES:
            self.require_role(*PURGE_ROLES)
            return
        self.require_role(*DELETE_ROLES)

    def _gate_purge(self) -> None:
        # Permanent deletion is the one thing nothing undoes, so it is admin-only
        # even though a sales_manager may soft-delete and browse the bin.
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
        """A human-recognisable name for the deleted row.

        Each entity names itself differently, and an admin scanning a recycle bin
        needs to recognise the record — an id is useless for deciding whether to
        restore it.
        """
        if entity == "documents":
            # Its filename. Two files can share one, which is why document rows
            # also carry their parent - see `_document_parents`.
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
        """user_id → display name for the people who deleted these rows.

        ONE query for the whole page, not one per row: a recycle bin is a list,
        and an N+1 here would be paid on every open. A raw uuid is useless to an
        admin deciding whether a deletion was expected — "who did this" is the
        first question, so the name is resolved rather than left to the client.
        """
        from sqlalchemy import select

        from src.models.user import User

        ids = {r.deleted_by for r in rows if r.deleted_by}
        if not ids:
            return {}
        # Scoped to this org: a deleted_by pointing anywhere else must not
        # resolve to a name from another tenant.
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
        """document_id → {"type", "name"} for the record each file hangs off.

        A filename is not an identifier. Two deals can each have a "SOW.pdf",
        and an admin deciding whether to restore or purge one needs to know
        WHICH record it belongs to — otherwise the only safe answer to every
        row is "leave it alone", which makes the tab useless.

        One query per parent type for the whole page (four at most), not one
        per row. Reads names directly rather than through each entity service
        because this tab is already admin-gated, so there is no scope decision
        left to inherit; a missing parent simply yields no name.
        """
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
                # The parent may itself be purged or unreadable. An empty name
                # is an honest absence the UI renders as a dash; it is never
                # filled in with the id dressed up as a label.
                "name": resolved.get(etype, {}).get(r.entity_id, ""),
            }
        return out

    async def list_deleted(
        self, *, entity: str, limit: int = 50, offset: int = 0
    ) -> dict[str, Any]:
        """Soft-deleted rows of ONE entity, newest deletion first."""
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
                    # None when the row predates deleted_by being recorded, or the
                    # user has since been removed — rendered as an honest dash
                    # rather than a fabricated name.
                    "deleted_by_name": names.get(r.deleted_by) if r.deleted_by else None,
                    # Documents only: which record this file hangs off.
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
        """How many deleted records each entity holds — for the UI's tab badges.

        Uses each entity's own scoped read, so a count never reveals the
        existence of records the actor could not open.
        """
        self._gate()
        out: dict[str, int] = {}
        for entity in ENTITIES:
            # A badge must not reveal a count for a tab this actor cannot open.
            # The documents tab is admin-only, so a manager gets no number for
            # it rather than a number they cannot act on.
            if entity in ADMIN_ONLY_ENTITIES and self.actor.role not in PURGE_ROLES:
                continue
            _, total = await self._service(entity).list_deleted(limit=1, offset=0)
            out[entity] = total
        return out

    #: Constraint name fragment → what the admin should be told. The DATABASE is
    #: the policy here: a purge that would orphan realized revenue or strand a
    #: child record cannot commit, and each refusal is turned into a sentence
    #: rather than surfacing a raw Postgres error.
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
        """PERMANENTLY delete a soft-deleted record. Irreversible.

        The one exception to rule 13's soft-delete-only, added deliberately so old
        data an org no longer wants to carry can actually leave the system. It is
        fenced accordingly:

        * ADMIN ONLY (PURGE_ROLES) — narrower than the soft-delete gate, because
          nothing undoes this.
        * Only from the recycle bin: the record must ALREADY be soft-deleted. You
          cannot purge live data in one step, so a purge is always a second,
          deliberate decision made about a record already out of use.
        * Iron Rule 4 is inherited — the row is located through the entity's own
          scoped read, so another region's record cannot be purged by id.
        * The DATABASE enforces what must not be orphaned. Children that belong to
          the record (quotes, activities, forecasts, assessments, handoffs, tags…)
          are ON DELETE CASCADE and go with it — that is what "completely deleted"
          means. `revenue_actuals` is RESTRICT, and accounts are RESTRICT-protected
          while they still hold contacts or opportunities, so those purges are
          refused rather than allowed to corrupt the book.
        * The AUDIT TRAIL SURVIVES. audit_logs carries no foreign key to these
          tables, so the record of what happened — including this purge, written
          BEFORE the delete — outlives the row. Data leaves; history does not.
        """
        self._gate_purge()
        svc = self._service(entity)
        # Scoped, and must already be soft-deleted: `list_deleted` is the bin's
        # own read, so anything not in the bin is not purgeable by definition.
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
        # Audit FIRST: if the delete then fails we have recorded an attempt, and if
        # it succeeds the trail describes a row that no longer exists — which is
        # exactly the point of an append-only log.
        await self.write_audit(
            action=f"{entity[:-1]}.purged",
            entity_type=entity,
            entity_id=record_id,
            context={"by_role": self.actor.role, "label": label, "permanent": True},
        )

        from sqlalchemy.exc import IntegrityError

        # SAVEPOINT: a refused purge must leave the audit row and the rest of the
        # request intact rather than poisoning the whole transaction.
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
            # The ONLY path in the product that removes a real document's
            # bytes. It runs after the row is gone and before the request
            # commits, which is a deliberate trade, not an oversight: the
            # alternative (deleting the blob after commit, from a background
            # task) loses the bytes' only remaining reference whenever that
            # task fails, so an org that asked for its data to be gone would
            # be left with an unreachable, unreclaimable copy. Failing this
            # way instead leaves a restorable row pointing at a missing file
            # — visible, and recorded below.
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
        """Bring one record back. Delegates to the entity's own bulk_restore,
        which role-gates and writes the audit row.

        A 404 (rather than a silent success) when nothing was restored: the id
        may not exist, may be outside this actor's scope, or may not be deleted
        at all — all three mean "there is nothing here for you to restore", and
        an admin should be told rather than left believing it worked.
        """
        self._gate(entity)
        svc = self._service(entity)
        restored = await svc.bulk_restore([record_id])
        if not restored:
            raise NotFound(
                "No deleted record to restore.",
                details={"entity": entity, "id": str(record_id)},
            )
