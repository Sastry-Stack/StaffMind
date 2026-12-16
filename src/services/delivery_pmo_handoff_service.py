"""Delivery PMO hand-off bundle on close-won.

V&R §8.8 / FR-OC-08 — when an opportunity closes-won, push a structured
hand-off package to the Delivery PMO MIS so they can pick up engagement
setup without manual data entry.

Iron Rules:
  IR-3 — Delivery PMO is the source of truth for billed revenue / BoB;
         StaffMind writes hand-off, Delivery PMO confirms. We never overwrite
         their data.
  IR-8 — degraded-mode: if Delivery PMO is unreachable, queue the
         hand-off for retry; don't fail the close-won flow.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.exceptions import DegradedMode, NotFound, PermissionDenied
from src.core.logging import get_logger
from src.integrations.delivery_pmo import DeliveryPmoClient
from src.models.account import Account
from src.models.opportunity import CloseOutcome, Opportunity
from src.models.sow_claim import SowReference
from src.services.base import ActorContext as Actor
from src.services.base import TenantScopedService
from src.services.industry_type_resolver import industry_name

log = get_logger(__name__)


class DeliveryPmoHandoffService(TenantScopedService):
    """FR-OC-08 — structured hand-off bundle to Delivery PMO."""

    def __init__(self, session: AsyncSession, actor: Actor) -> None:
        super().__init__(session, actor)
        self._pmo = DeliveryPmoClient()

    async def build_handoff_bundle(
        self,
        opportunity_id: uuid.UUID,
    ) -> dict:
        """Build the JSON bundle but don't push yet.

        Returns the bundle for review (HITL gate) or queueing.
        """
        opp = (await self.session.execute(
            select(Opportunity)
            .where(Opportunity.id == opportunity_id)
            .where(Opportunity.org_id == self.actor.org_id)
        )).scalar_one_or_none()
        if opp is None:
            raise NotFound(f"Opportunity {opportunity_id} not found in scope.")

        if opp.close_outcome not in (
            CloseOutcome.WON.value,
            CloseOutcome.WON_PROVISIONAL.value,
        ):
            raise PermissionError(
                f"Opportunity {opp.short_id} is not closed-won. "
                "Hand-off only valid post-close."
            )

        # Load the account (for legal name + region).
        acct = (await self.session.execute(
            select(Account).where(Account.id == opp.account_id)
        )).scalar_one()

        # Load the SOW reference (might be None if SOW auto-fetch still pending).
        sow = (await self.session.execute(
            select(SowReference)
            .where(SowReference.opportunity_id == opp.id)
            .where(SowReference.org_id == self.actor.org_id)
        )).scalar_one_or_none()

        # Confirmed won above, so the resolver is unambiguously right here.
        from src.services.booked_amount import booked_amount

        _booked = booked_amount(opp)

        bundle = {
            "crm_opportunity_id": str(opp.id),
            "crm_short_id": opp.short_id,
            "opportunity_name": opp.name,
            "account": {
                "id": str(acct.id),
                "name": acct.name,
                "region_id": str(acct.region_id),
                "country": acct.country,
                "industry": await industry_name(self.session, acct.industry_type_id),
            },
            "service_offering_id": str(opp.service_offering_id),
            # The hand-off bundle is built for a won deal, so `tcv.amount` is
            # what Delivery staffs and bills against — it must be the BOOKED
            # figure, not the pursuit estimate. The estimate stays available
            # under its own key and `basis` says which is which.
            "tcv": {
                "amount": (
                    str(_booked.amount) if _booked.amount is not None else None
                ),
                "currency": _booked.currency,
                "basis": _booked.basis,
                "estimated_amount": (
                    str(opp.tcv_amount) if opp.tcv_amount is not None else None
                ),
                "estimated_currency": opp.tcv_currency,
            },
            "engagement_type": opp.engagement_type,
            "close_outcome": opp.close_outcome,
            "close_outcome_at": opp.close_outcome_at.isoformat()
                                  if opp.close_outcome_at else None,
            "owner_user_id": str(opp.owner_user_id),
            "expected_close_date": opp.expected_close_date.isoformat()
                                     if opp.expected_close_date else None,
            "is_pass_through": opp.is_pass_through,
            "pass_through_sister_company_id": (
                str(opp.pass_through_sister_company_id)
                if opp.pass_through_sister_company_id else None
            ),
            "sow_reference": {
                "claim_sow_id": sow.claim_sow_id if sow else None,
                "docusign_envelope_id": sow.docusign_envelope_id if sow else None,
                "file_object_key": sow.file_object_key if sow else None,
                "signed_at": sow.signed_at.isoformat() if sow and sow.signed_at else None,
                "total_amount": str(sow.total_amount) if sow else None,
                "currency": sow.currency if sow else None,
            } if sow else None,
            "generated_at": datetime.now(UTC).isoformat(),
            "source": "staffmind",
            "schema_version": "1.0",
        }
        return bundle

    async def push_handoff(
        self,
        opportunity_id: uuid.UUID,
    ) -> dict:
        """Push the hand-off bundle to Delivery PMO.

        Returns a dict with status and either Delivery PMO receipt ID
        (on success) or a queued indicator (on degraded mode).
        """
        if self.actor.role not in (
            "org_admin",
            "super_admin",
            "sales_manager",
            "delivery_pmo_user",
            "delivery_pmo_system",
        ):
            raise PermissionDenied(
                "Only org/sales/PMO roles can push hand-offs."
            )
        bundle = await self.build_handoff_bundle(opportunity_id)
        try:
            receipt = await self._pmo.submit_handoff(bundle)
            log.info(
                "delivery_pmo.handoff_pushed",
                opportunity_id=str(opportunity_id),
                receipt_id=receipt.get("id"),
            )
            return {
                "status": "delivered",
                "receipt": receipt,
                "bundle_size_bytes": len(str(bundle)),
            }
        except DegradedMode as exc:
            log.warning(
                "delivery_pmo.handoff_queued",
                opportunity_id=str(opportunity_id),
                error=str(exc.message),
            )
            return {
                "status": "queued",
                "reason": str(exc.message),
                "bundle_size_bytes": len(str(bundle)),
            }
