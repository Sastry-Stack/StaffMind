
from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.exceptions import DegradedMode
from src.core.logging import get_logger
from src.integrations.claim import ClaimClient
from src.models.opportunity import Opportunity
from src.models.sow_claim import SowReference
from src.services.base import ActorContext as Actor
from src.services.base import TenantScopedService

log = get_logger(__name__)


class SowAutoFetchService(TenantScopedService):

    def __init__(self, session: AsyncSession, actor: Actor) -> None:
        super().__init__(session, actor)
        self._claim = ClaimClient()

    async def fetch_and_attach(
        self,
        opportunity_id: uuid.UUID,
    ) -> SowReference | None:
        existing = (await self.session.execute(
            select(SowReference)
            .where(SowReference.opportunity_id == opportunity_id)
            .where(SowReference.org_id == self.actor.org_id)
        )).scalar_one_or_none()
        if existing and existing.signed_at is not None:
            return existing

        try:
            claim_sow = await self._claim.get_signed_sow_for_opportunity(opportunity_id)
        except DegradedMode as exc:
            log.warning(
                "sow_auto_fetch.degraded",
                opportunity_id=str(opportunity_id),
                error=str(exc.message),
            )
            return None
        except Exception as exc:
            log.error(
                "sow_auto_fetch.failed",
                opportunity_id=str(opportunity_id),
                error=str(exc),
            )
            return None

        if claim_sow is None:
            return None

        opp = (await self.session.execute(
            select(Opportunity)
            .where(Opportunity.id == opportunity_id)
            .where(Opportunity.org_id == self.actor.org_id)
        )).scalar_one_or_none()
        if opp is None:
            log.warning("sow_auto_fetch.opp_out_of_scope",
                        opportunity_id=str(opportunity_id))
            return None

        if existing is None:
            existing = SowReference(
                id=uuid.uuid4(),
                org_id=self.actor.org_id,
                opportunity_id=opportunity_id,
                claim_sow_id=claim_sow.get("sow_id"),
                docusign_envelope_id=claim_sow.get("docusign_envelope_id"),
                file_object_key=claim_sow.get("file_object_key"),
                signed_at=claim_sow.get("signed_at")
                          or datetime.now(UTC),
                total_amount=claim_sow.get("total_amount") or 0,
                currency=claim_sow.get("currency") or opp.tcv_currency,
                payment_terms={},
            )
            self.session.add(existing)
        else:
            existing.signed_at = claim_sow.get("signed_at") or datetime.now(UTC)
            existing.file_object_key = claim_sow.get("file_object_key") or existing.file_object_key
            existing.docusign_envelope_id = (
                claim_sow.get("docusign_envelope_id") or existing.docusign_envelope_id
            )

        await self.session.flush()
        log.info(
            "sow_auto_fetch.success",
            opportunity_id=str(opportunity_id),
            sow_id=claim_sow.get("sow_id"),
        )
        return existing
