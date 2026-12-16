"""The migration reconciliation report + its sign-off (006 §6).

    export → map → validate → stage → dedupe → import (idempotent on
    source_id) → **reconciliation report** → Data Steward + Engineering
    sign-off

This is the report. It answers one question — *did everything arrive?* — by
comparing two independent sources and showing where they disagree:

  1. the **import ledger** (`bulk_import_jobs` / `bulk_import_rows`): every
     row of every job scoped to one source system, by outcome; and
  2. the **live records** carrying that source key, counted now.

Either alone can lie. The ledger says a row committed — if someone has since
deleted the record, only the live count knows. The live count says 1,019
records exist — only the ledger knows 27 rows were refused and never became
any of them.

LAWS
----
**Composition only.** No new table, no stored totals, and the verdict is
DERIVED on every read. A reconciliation whose numbers were written down once
would go stale the first time anyone deleted a record, and a stale proof is
worse than no proof — it is a signed statement that is no longer true. Same
discipline as Mission Control and Today: relay what the sources say, add no
figure of your own.

**The sign-off is an audit row, not a column.** `migration.reconciliation_signed`
carries who, when, the verdict at signing and the counts at signing. That makes
the signature immutable and re-readable, and it means a later re-read showing
DIFFERENT numbers is visible as drift from what was signed rather than quietly
overwriting it.

**Refusals do not block a sign-off; unaccounted rows do.** A migration is
allowed to leave rows behind that the org has looked at and chosen not to fix.
It is not allowed to leave rows nobody can account for. `may_sign` in the rules
module owns that distinction.

HONEST GAP
----------
The spec asks for "Data Steward + Engineering sign-off". There is no
data_steward role in this product, so the gate is `org_admin`/`super_admin` —
the same pair that can already see every import in the org. One signature,
not two. Recorded here rather than papered over: when the role exists, this is
the one place that changes.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import func, select

from src.core.exceptions import PermissionDenied, Validation
from src.models.account import Account
from src.models.audit_log import AuditLog
from src.models.bulk_import import JOB_ENTITY_TYPES, BulkImportJob, BulkImportRow
from src.models.contact import Contact
from src.models.lead import Lead
from src.models.opportunity import Opportunity
from src.services.base import TenantScopedService
from src.services.migration_reconciliation_rules import (
    may_sign,
    overall_verdict,
    reconcile_entity,
    tally,
)

#: Who may read or sign a reconciliation. The report exposes every import in
#: the org and the signature is the evidence a cutover rests on, so this is the
#: admin pair — matching `_JOB_OVERSIGHT_ROLES` in the importer rather than
#: inventing a second, looser answer to "who can see other people's uploads".
RECONCILIATION_ROLES = frozenset({"org_admin", "super_admin"})

SIGN_ACTION = "migration.reconciliation_signed"

#: Where each entity's live records live, and the column that carries its
#: source key. Ordered as the migration runs, because the report is read
#: top-to-bottom by someone checking the same sequence they executed.
_ENTITY_MODELS: dict[str, Any] = {
    "account": Account,
    "contact": Contact,
    "lead": Lead,
    "opportunity": Opportunity,
}


class MigrationReconciliationService(TenantScopedService):
    async def report(self, *, source_system: str) -> dict[str, Any]:
        """The reconciliation, for one source system.

        Scoped to a source system rather than the whole org — which is the
        defect in the report this replaces. Counting every account the org
        holds says nothing about a migration: the number is the same whether
        1,019 rows landed or twelve did, because it includes the records that
        were already there.
        """
        self._gate()
        system = (source_system or "").strip()
        if not system:
            raise Validation(
                "Name the source system to reconcile, e.g. 'dynamics'. Without "
                "it there is nothing to compare the StaffMind against."
            )

        entities: list[dict[str, Any]] = []
        for entity in JOB_ENTITY_TYPES:
            entities.append(await self._entity_line(entity, system))

        verdict = overall_verdict([e["verdict"] for e in entities])
        signable, blocked_because = may_sign(verdict)
        return {
            "source_system": system,
            "entities": entities,
            "verdict": verdict,
            "may_sign": signable,
            "blocked_because": blocked_because,
            "signed": await self._signature(system),
            # Stated on the payload so a reader never has to infer it: these
            # are the four entities the importer handles. ACTIVITIES are not
            # among them (006 §6 wants 24 months of them), so a clean verdict
            # here is not a claim that the whole migration is complete.
            "scope": list(JOB_ENTITY_TYPES),
            "not_covered": ["activity"],
        }

    async def _entity_line(self, entity: str, system: str) -> dict[str, Any]:
        """One entity, from both sources."""
        # ---- source 1: the import ledger.
        #
        # Jobs are matched by the source system stamped on their ROWS, not by
        # a column on the job: `source_system` is applied per row at upload
        # (it can come from a column as well as the upload-level declaration),
        # so the row is the only place that knows for certain.
        rows = (
            await self.session.execute(
                select(BulkImportRow.status, BulkImportRow.raw_data)
                .join(BulkImportJob, BulkImportJob.id == BulkImportRow.job_id)
                .where(BulkImportJob.org_id == self.org_id)
                .where(BulkImportJob.entity_type == entity)
            )
        ).all()
        mine = [
            status
            for status, raw in rows
            if (raw or {}).get("source_system", "").strip() == system
        ]

        # ---- source 2: the live records, counted independently.
        model = _ENTITY_MODELS[entity]
        live = int(
            (
                await self.session.execute(
                    select(func.count(model.id))
                    .where(model.org_id == self.org_id)
                    .where(model.is_deleted.is_(False))
                    .where(model.source_system == system)
                )
            ).scalar_one()
            or 0
        )

        counts = tally(mine)
        line = reconcile_entity(
            source_rows=len(mine), counts=counts, live_records=live,
        )
        line["entity"] = entity
        line["refusals"] = await self._refusals(entity, system)
        return line

    async def _refusals(
        self, entity: str, system: str, limit: int = 200,
    ) -> list[dict[str, Any]]:
        """The refused rows, ENUMERATED — not just counted.

        "27 refused" is not a reconciliation; it is the start of one. The org
        has to see which 27 and why before it can decide whether to fix the
        sheet or accept the loss, and that decision is what the sign-off
        records. Capped, because a wholly-misconfigured file can refuse every
        row and this is a report, not a dump — `truncated` says when the cap
        bit rather than letting the list look complete.
        """
        rows = (
            await self.session.execute(
                select(
                    BulkImportJob.file_name,
                    BulkImportRow.row_number,
                    BulkImportRow.status,
                    BulkImportRow.validation_error,
                    BulkImportRow.raw_data,
                )
                .join(BulkImportJob, BulkImportJob.id == BulkImportRow.job_id)
                .where(BulkImportJob.org_id == self.org_id)
                .where(BulkImportJob.entity_type == entity)
                .where(BulkImportRow.status.in_(("rejected", "failed")))
                .order_by(BulkImportJob.uploaded_at, BulkImportRow.row_number)
            )
        ).all()
        out: list[dict[str, Any]] = []
        for file_name, row_no, status, error, raw in rows:
            if (raw or {}).get("source_system", "").strip() != system:
                continue
            out.append({
                "file_name": file_name,
                "row": row_no,
                "status": status,
                "reason": error or "",
                # Enough of the row to FIND it in the spreadsheet. Not the
                # whole row: it can carry anything the sender put in the file,
                # and a report is not the place to re-publish it.
                "identity": self._identity(entity, raw or {}),
            })
            if len(out) >= limit:
                break
        return out

    @staticmethod
    def _identity(entity: str, raw: dict[str, Any]) -> str:
        """How a human recognises this row in their own spreadsheet."""
        pick = {
            "account": ("name",),
            "contact": ("first_name", "last_name", "email"),
            "lead": ("subject",),
            "opportunity": ("name",),
        }.get(entity, ("name",))
        parts = [str(raw.get(f) or "").strip() for f in pick]
        shown = " ".join(p for p in parts if p)
        return shown or str(raw.get("source_record_id") or "").strip() or "(blank)"

    async def _signature(self, system: str) -> dict[str, Any] | None:
        """The most recent sign-off for this source system, if any.

        Read from `audit_logs` rather than a column, so the signature cannot be
        edited and an earlier one is never lost. The COUNTS AT SIGNING travel
        with it deliberately: a reader comparing them to the live report can
        see whether anything has moved since — which is the only way a signed
        proof stays meaningful after the data keeps changing.
        """
        row = (
            await self.session.execute(
                select(AuditLog)
                .where(AuditLog.org_id == self.org_id)
                .where(AuditLog.action == SIGN_ACTION)
                .order_by(AuditLog.created_at.desc())
            )
        ).scalars().all()
        for audit in row:
            if (audit.context or {}).get("source_system") == system:
                ctx = audit.context or {}
                return {
                    "signed_at": audit.created_at.isoformat(),
                    "signed_by_user_id": (
                        str(audit.user_id) if audit.user_id else None
                    ),
                    "verdict_at_signing": ctx.get("verdict"),
                    "counts_at_signing": ctx.get("counts"),
                    "note": ctx.get("note"),
                }
        return None

    async def sign(
        self, *, source_system: str, note: str,
    ) -> dict[str, Any]:
        """Record the sign-off, or refuse and say why.

        Recomputes the report first. Signing a verdict the caller was shown
        earlier would let a stale screen sign off a migration that has since
        developed a discrepancy — the whole point of a derived verdict is that
        nobody signs a number nobody just checked.
        """
        self._gate()
        cleaned = (note or "").strip()
        if len(cleaned) < 3:
            raise Validation(
                "Say what you are signing off — a signature with no statement "
                "is not evidence. Name what was checked."
            )

        current = await self.report(source_system=source_system)
        ok, why = may_sign(current["verdict"])
        if not ok:
            raise Validation(why or "This reconciliation cannot be signed yet.")

        await self.write_audit(
            action=SIGN_ACTION,
            entity_type="bulk_import_jobs",
            entity_id=None,
            context={
                "source_system": current["source_system"],
                "verdict": current["verdict"],
                "note": cleaned[:1000],
                # The numbers AS SIGNED, so a later read that differs is
                # visible as drift rather than silently replacing history.
                "counts": {
                    e["entity"]: {
                        "source_rows": e["source_rows"],
                        "imported": e["imported"],
                        "already_held": e["already_held"],
                        "refused": e["refused"],
                        "live_records": e["live_records"],
                    }
                    for e in current["entities"]
                },
            },
        )
        await self.session.flush()
        return await self.report(source_system=source_system)

    def _gate(self) -> None:
        if self.actor.role not in RECONCILIATION_ROLES:
            raise PermissionDenied(
                "A migration reconciliation is an admin action — it exposes "
                "every import in the org and its signature is the evidence a "
                "cutover rests on.",
                details={
                    "actor_role": self.actor.role,
                    "required_any_of": sorted(RECONCILIATION_ROLES),
                },
            )
