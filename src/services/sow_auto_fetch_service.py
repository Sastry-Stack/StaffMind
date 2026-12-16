"""SOW auto-fetch from Claim on close-won.

V&R §8.8 / FR-OC-03 — when an opportunity is closed-won, the system fetches
the signed SOW PDF from Claim (the contract-lifecycle source of truth) and
attaches it to the opportunity for downstream Delivery PMO hand-off.

Iron Rules:
  IR-2 — Claim is SoT for contracts; StaffMind is read-mostly. This service
         READS from Claim (no writes back).
  IR-8 — degraded-mode default. If Claim is unreachable, we record the
         attempt and queue a retry via Celery beat — we do NOT block
         the close-won flow itself.
"""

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
    """FR-OC-03 — pull the signed SOW from Claim and attach to the
    won opportunity. Idempotent."""

    def __init__(self, session: AsyncSession, actor: Actor) -> None:
        super().__init__(session, actor)
        self._claim = ClaimClient()

    async def fetch_and_attach(
        self,
        opportunity_id: uuid.UUID,
    ) -> SowReference | None:
        """Pull the signed SOW for this won opportunity.

        Returns the SowReference row (existing or newly created) or None
        if Claim returned no SOW yet (e.g., contract still in redline).

        Degraded mode: on adapter exception, returns None and logs —
        the close-won flow itself does NOT fail.
        """
        # Idempotent: if we already have a SowReference with signed_at, done.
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
            # SOW not yet countersigned; will retry via Celery.
            return None

        # Verify the opportunity is in scope (IR-4).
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
                # payment_terms is deliberately NOT wired through from Claim:
                # it is CLM-owned legal/commercial content (StaffMind/CLM boundary,
                # CLAUDE.md) — StaffMind stores only contract sync fields (id,
                # amount, currency, dates, status), never payment terms.
                payment_terms={},
            )
            self.session.add(existing)
        else:
            # Refresh signed_at + object key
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
