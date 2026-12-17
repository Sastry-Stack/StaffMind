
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

RECONCILIATION_ROLES = frozenset({"org_admin", "super_admin"})

SIGN_ACTION = "migration.reconciliation_signed"

_ENTITY_MODELS: dict[str, Any] = {
    "account": Account,
    "contact": Contact,
    "lead": Lead,
    "opportunity": Opportunity,
}


class MigrationReconciliationService(TenantScopedService):
    async def report(self, *, source_system: str) -> dict[str, Any]:
        self._gate()
        system = (source_system or "").strip()
        if not system:
            raise Validation(
                "Name the source system to reconcile, e.g. 'dynamics'. Without "
                "it there is nothing to compare the CRM against."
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
            "scope": list(JOB_ENTITY_TYPES),
            "not_covered": ["activity"],
        }

    async def _entity_line(self, entity: str, system: str) -> dict[str, Any]:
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
                "identity": self._identity(entity, raw or {}),
            })
            if len(out) >= limit:
                break
        return out

    @staticmethod
    def _identity(entity: str, raw: dict[str, Any]) -> str:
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
