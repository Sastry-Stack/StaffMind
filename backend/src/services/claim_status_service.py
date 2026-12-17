# SCOPE-EXEMPT: claim_status_surface is a read-mostly mirror keyed on

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from src.core.exceptions import PermissionDenied
from src.core.logging import get_logger
from src.integrations import claim as claim_integ
from src.models.sow_claim import (
    ClaimArtefactStatus,
    ClaimRedlineState,
    ClaimStatusSurface,
)
from src.services.base import TenantScopedService

log = get_logger(__name__)

_WRITER_ROLES = frozenset({
    "delivery_pmo_system", "delivery_pmo_user",
    "exec", "org_admin", "super_admin",
})


_STATUS_MAP = {
    "draft":             ClaimArtefactStatus.IN_DRAFT,
    "in_review":         ClaimArtefactStatus.SENT_TO_CUSTOMER,
    "in_redline":        ClaimArtefactStatus.IN_REDLINE,
    "signed":            ClaimArtefactStatus.COUNTERSIGNED,
    "countersigned":     ClaimArtefactStatus.COUNTERSIGNED,
    "expired":           ClaimArtefactStatus.CANCELLED,
    "cancelled":         ClaimArtefactStatus.CANCELLED,
    "not_started":       ClaimArtefactStatus.NOT_STARTED,
}


def _map_status(wire: str) -> ClaimArtefactStatus | None:
    return _STATUS_MAP.get(wire.lower())


class ClaimStatusService(TenantScopedService):
    async def for_opportunity(self, opportunity_id: uuid.UUID) -> ClaimStatusSurface | None:
        from src.services.opportunity_service import OpportunityService
        opp = await OpportunityService(self.session, self.actor).get(opportunity_id)
        stmt = (
            select(ClaimStatusSurface)
            .where(ClaimStatusSurface.org_id == self.org_id)
            .where(ClaimStatusSurface.opportunity_id == opp.id)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def refresh_for_opportunity(
        self, opportunity_id: uuid.UUID,
    ) -> dict[str, Any]:
        if self.actor.role not in _WRITER_ROLES:
            raise PermissionDenied(
                "Claim refresh requires delivery_pmo_system or admin role.",
            )
        from src.services.opportunity_service import OpportunityService
        opp = await OpportunityService(self.session, self.actor).get(opportunity_id)
        artefacts = await claim_integ.fetch_status_for_opp(
            opportunity_short_id=opp.short_id,
        )
        nda = msa = sow = None
        redline = ClaimRedlineState.NONE
        outstanding = 0
        claim_object_ids: dict[str, Any] = {}
        for a in artefacts:
            mapped = _map_status(a.status)
            if a.artefact_type == "nda":
                nda = mapped
            elif a.artefact_type == "msa":
                msa = mapped
            elif a.artefact_type == "sow":
                sow = mapped
            claim_object_ids[a.artefact_type] = {
                "id": a.claim_artefact_id,
                "status": a.status,
                "signed_pdf_url": a.signed_pdf_url,
                "outstanding_redlines": a.outstanding_redlines,
                "signed_at": a.signed_at.isoformat() if a.signed_at else None,
                "expires_at": a.expires_at.isoformat() if a.expires_at else None,
            }
            outstanding += a.outstanding_redlines
        if outstanding > 0:
            redline = ClaimRedlineState.WITH_CUSTOMER

        now = datetime.now(UTC)
        stmt = (
            pg_insert(ClaimStatusSurface)
            .values(
                org_id=self.org_id,
                opportunity_id=opp.id,
                nda_status=nda, msa_status=msa, sow_status=sow,
                redline_state=redline,
                last_synced_at=now,
                claim_object_ids=claim_object_ids,
            )
            .on_conflict_do_update(
                index_elements=["org_id", "opportunity_id"],
                set_={
                    "nda_status": nda, "msa_status": msa, "sow_status": sow,
                    "redline_state": redline,
                    "last_synced_at": now,
                    "claim_object_ids": claim_object_ids,
                },
            )
        )
        await self.session.execute(stmt)
        await self.session.flush()
        await self.write_audit(
            action="claim.status_refreshed",
            entity_type="opportunities",
            entity_id=opp.id,
            context={
                "nda": nda.value if nda else None,
                "msa": msa.value if msa else None,
                "sow": sow.value if sow else None,
                "outstanding_redlines": outstanding,
            },
        )
        return {
            "artefacts": len(artefacts),
            "outstanding_redlines": outstanding,
            "nda_status": nda.value if nda else None,
            "msa_status": msa.value if msa else None,
            "sow_status": sow.value if sow else None,
        }

