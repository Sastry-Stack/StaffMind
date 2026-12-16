"""HITL on transcript tags — Phase 2b-3 + 2b-4 (AGT-06 / AGT-16).

Spec: FR-AN-03 (HITL broadcast gate), §06.16.

Flow:
  1. TranscriptService.process writes TranscriptTag rows in PENDING.
  2. User opens AI Decisions (or the per-opportunity timeline) and
     reviews each tag.
  3. Approve → status=APPROVED + broadcast to opportunity Teams channel
     (NotificationService); for action_item tags, ALSO create an
     ActionItem row routed to the inferred owner (AGT-06).
  4. Reject → status=REJECTED, no side effect.

Iron Rule 4: tags are read/written via this service which inherits
TenantScopedService. The tag's `entity_id` was a placeholder at process
time — approval is where the human optionally re-points it at a real
opportunity/account.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime

from sqlalchemy import func, select

from src.core.exceptions import Conflict, NotFound, PermissionDenied, Validation
from src.models.activity_transcript import (
    TagApprovalStatus,
    TagType,
    TranscriptTag,
)
from src.models.agent_decision import NotificationChannel
from src.services.base import TenantScopedService

_DECIDER_ROLES = frozenset({
    "sales_rep", "pre_sales", "sales_manager",
    "exec", "org_admin", "super_admin",
})


#  # SCOPE-EXEMPT: tag rows themselves are not region/RP-filtered; the
#  Iron Rule 4 gate is enforced at TranscriptTagService.approve time
#  via the SCOPED `.get()` of the target entity (OpportunityService.get
#  etc.). See class docstring for full rationale.
class TranscriptTagService(TenantScopedService):
    """List + approve/reject transcript tags. Approving a tag may:
      * Re-target the tag to a real entity (opportunity/account/contact)
      * Create an ActionItem if tag_type=ACTION_ITEM
      * Broadcast a summary card to the opportunity's Teams channel.

    SCOPE-EXEMPT: tags themselves don't carry region/RP scope, but
    EVERY APPROVE PATH calls the SCOPED service `.get()` on the target
    entity (OpportunityService.get / AccountService.get / etc.), so a
    region-scoped actor cannot approve a tag onto an out-of-scope
    entity. Iron Rule 4 lives at approval time, not at tag-row read.
    """

    async def list_pending(
        self,
        *,
        transcript_id: uuid.UUID | None = None,
        tag_type: TagType | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[TranscriptTag], int]:
        stmt = (
            select(TranscriptTag)
            .where(TranscriptTag.org_id == self.org_id)
            .where(TranscriptTag.approval_status == TagApprovalStatus.PENDING)
        )
        cnt = (
            select(func.count(TranscriptTag.id))
            .where(TranscriptTag.org_id == self.org_id)
            .where(TranscriptTag.approval_status == TagApprovalStatus.PENDING)
        )
        if transcript_id is not None:
            stmt = stmt.where(TranscriptTag.transcript_id == transcript_id)
            cnt = cnt.where(TranscriptTag.transcript_id == transcript_id)
        if tag_type is not None:
            stmt = stmt.where(TranscriptTag.tag_type == tag_type)
            cnt = cnt.where(TranscriptTag.tag_type == tag_type)
        stmt = stmt.order_by(TranscriptTag.created_at.desc()).limit(limit).offset(offset)
        items = (await self.session.execute(stmt)).scalars().all()
        total = int((await self.session.execute(cnt)).scalar_one() or 0)
        return list(items), total

    async def get(self, tag_id: uuid.UUID) -> TranscriptTag:
        t = (await self.session.execute(
            select(TranscriptTag)
            .where(TranscriptTag.org_id == self.org_id)
            .where(TranscriptTag.id == tag_id)
        )).scalar_one_or_none()
        if t is None:
            raise NotFound("Transcript tag not found.")
        return t

    async def approve(
        self,
        tag_id: uuid.UUID,
        *,
        entity_type: str,
        entity_id: uuid.UUID,
        broadcast: bool = True,
        owner_user_id: uuid.UUID | None = None,
        due_date: date | None = None,
    ) -> TranscriptTag:
        """Approve a tag.

        For tag_type=ACTION_ITEM: also create an ActionItem row on the
        targeted opportunity/lead, with owner + due_date (AGT-06).
        For all approvals: optionally broadcast a summary card to the
        opportunity Teams channel (FR-AN-03).
        """
        if self.actor.role not in _DECIDER_ROLES:
            raise PermissionDenied(
                "Your role cannot decide on transcript tags.",
                details={"actor_role": self.actor.role},
            )
        if entity_type not in ("opportunities", "accounts", "contacts", "leads"):
            raise Validation(
                "entity_type must be one of opportunities/accounts/contacts/leads."
            )
        tag = await self.get(tag_id)
        if tag.approval_status != TagApprovalStatus.PENDING:
            raise Conflict(
                f"Tag is in terminal state {tag.approval_status.value!r}."
            )

        # Iron Rule 4 — verify the actor can SEE the target entity.
        if entity_type == "opportunities":
            from src.services.opportunity_service import OpportunityService
            await OpportunityService(self.session, self.actor).get(entity_id)
        elif entity_type == "accounts":
            from src.services.account_service import AccountService
            await AccountService(self.session, self.actor).get(entity_id)
        elif entity_type == "contacts":
            from src.services.contact_service import ContactService
            await ContactService(self.session, self.actor).get(entity_id)
        elif entity_type == "leads":
            from src.services.lead_service import LeadService
            await LeadService(self.session, self.actor).get(entity_id)

        # Re-target + approve.
        tag.entity_type = entity_type
        tag.entity_id = entity_id
        tag.approval_status = TagApprovalStatus.APPROVED
        tag.approved_by_user_id = self.actor.user_id
        tag.approved_at = datetime.now(UTC)

        # AGT-06 — Action-item routing, now through the Action Execution
        # Engine (MISSION-002). The human's tag approval IS the authority:
        # pre_approved_by routes the intent AUTO, and the engine executes,
        # audits, and notifies with the full correlation chain.
        if tag.tag_type == TagType.ACTION_ITEM and entity_type in ("opportunities", "leads"):
            from src.services.action_engine import ActionEngine

            await ActionEngine(self.session, self.actor).submit(
                intent_type="create_task",
                subject_type=entity_type,
                subject_id=entity_id,
                payload={
                    "entity_type": entity_type,
                    "entity_id": str(entity_id),
                    "title": tag.tag_content or "(transcript-derived action)",
                    "owner_user_id": str(owner_user_id) if owner_user_id else None,
                    "due_date": due_date.isoformat() if due_date else None,
                },
                evidence_refs=[f"transcript:{tag.transcript_id}", f"tag:{tag.id}"],
                actor_kind="agent",
                actor_agent_id="scribe",
                trigger_ref=f"tag:{tag.id}:task",
                rationale="Action item extracted from the meeting; approved by the reviewer.",
                pre_approved_by=self.actor.user_id,
                on_behalf_of_user_id=owner_user_id,
            )

        await self.session.flush()
        await self.write_audit(
            action="transcript_tag.approved",
            entity_type="transcript_tags",
            entity_id=tag.id,
            context={
                "target_entity_type": entity_type,
                "target_entity_id": str(entity_id),
                "tag_type": tag.tag_type.value,
                "broadcast": broadcast,
            },
        )

        # FR-AN-03 — broadcast to opportunity Teams channel.
        if broadcast and entity_type == "opportunities":
            await self._broadcast(tag, entity_id)
        return tag

    async def reject(
        self, tag_id: uuid.UUID, *, reason: str | None = None
    ) -> TranscriptTag:
        if self.actor.role not in _DECIDER_ROLES:
            raise PermissionDenied(
                "Your role cannot decide on transcript tags.",
                details={"actor_role": self.actor.role},
            )
        tag = await self.get(tag_id)
        if tag.approval_status != TagApprovalStatus.PENDING:
            raise Conflict(
                f"Tag is in terminal state {tag.approval_status.value!r}."
            )
        tag.approval_status = TagApprovalStatus.REJECTED
        tag.approved_by_user_id = self.actor.user_id
        tag.approved_at = datetime.now(UTC)
        await self.session.flush()
        await self.write_audit(
            action="transcript_tag.rejected",
            entity_type="transcript_tags",
            entity_id=tag.id,
            context={"reason": reason, "tag_type": tag.tag_type.value},
        )
        return tag

    async def _broadcast(self, tag: TranscriptTag, opportunity_id: uuid.UUID) -> None:
        """FR-AN-03 — post the approved tag as a Teams notification to
        the opportunity owner. We don't have direct Teams-channel-write
        plumbing in Phase 2b without the bot manifest deployed, so we
        send via the existing NotificationService (Teams DM path) which
        the dispatcher worker picks up."""
        from src.services.notification_service import NotificationService
        from src.services.opportunity_service import OpportunityService

        opp = await OpportunityService(self.session, self.actor).get(opportunity_id)
        title_prefix = {
            TagType.DECISION: "Meeting decision",
            TagType.LESSON: "Meeting lesson",
            TagType.ACTION_ITEM: "Action item",
            TagType.MENTION: "Mention",
            TagType.SENTIMENT: "Sentiment",
        }.get(tag.tag_type, "Transcript tag")
        await NotificationService(self.session, self.actor).enqueue(
            recipient_user_id=opp.owner_user_id,
            channel=NotificationChannel.TEAMS,
            # The deal's NAME — `short_id` is an agent-citation handle, not
            # something a person can look up in the product.
            title=f"{title_prefix} approved on {opp.name}",
            body=tag.tag_content or "",
            linked_entity_type="opportunities",
            linked_entity_id=opportunity_id,
        )
