# SCOPE-EXEMPT: region layer is not applied to this table by design


from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select

from src.core.exceptions import Conflict, NotFound, Validation
from src.core.logging import get_logger
from src.models.quote import Quote, QuoteStatus
from src.services.base import PIPELINE_WRITE_ROLES, TenantScopedService

log = get_logger(__name__)

_UNSET: Any = object()

PROMPT_VERSION = "quote.narrative.v1"


ADMIN_VOID_ROLES = frozenset({"org_admin", "super_admin"})


class QuoteService(TenantScopedService):
    async def get(
        self, quote_id: uuid.UUID, *, include_discarded: bool = False
    ) -> Quote:
        stmt = select(Quote).where(
            Quote.id == quote_id, Quote.org_id == self.org_id
        )
        if not include_discarded:
            stmt = stmt.where(Quote.is_deleted.is_(False))
        q = (await self.session.execute(stmt)).scalar_one_or_none()
        if q is None:
            raise NotFound("Quote not found.")
        from src.services.opportunity_service import OpportunityService

        await OpportunityService(self.session, self.actor).get(q.opportunity_id)
        return q

    async def list_for_opportunity(self, opportunity_id: uuid.UUID) -> list[Quote]:
        from src.services.opportunity_service import OpportunityService

        await OpportunityService(self.session, self.actor).get(opportunity_id)
        return list(
            (
                await self.session.execute(
                    select(Quote)
                    .where(Quote.org_id == self.org_id)
                    .where(Quote.opportunity_id == opportunity_id)
                    .where(Quote.is_deleted.is_(False))
                    .order_by(Quote.version.desc())
                )
            ).scalars().all()
        )

    async def create_draft(
        self,
        *,
        opportunity_id: uuid.UUID,
        amount: Decimal,
        currency: str,
        validity_until: date | None = None,
        narrative: str | None = None,
        document_sections: dict[str, str] | None = None,
    ) -> Quote:
        from src.services.opportunity_service import OpportunityService

        opp = await OpportunityService(self.session, self.actor).get(opportunity_id)
        if amount is None or amount < 0:
            raise Validation("amount must be ≥ 0.")

        next_version = int(
            (
                await self.session.execute(
                    select(func.coalesce(func.max(Quote.version), 0)).where(
                        Quote.org_id == self.org_id,
                        Quote.opportunity_id == opportunity_id,
                    )
                )
            ).scalar_one()
            or 0
        ) + 1

        sections: dict[str, str] = {
            k: v.strip() for k, v in (document_sections or {}).items()
            if isinstance(v, str) and v.strip()
        }
        email: dict[str, str] = {}
        if sections:
            narrative = self._sections_to_narrative(sections)
            _s, email = await self._generate(
                opp, amount, currency, validity_until, want_document=False
            )
        elif narrative is None:
            sections, email = await self._generate(
                opp, amount, currency, validity_until
            )
            narrative = self._sections_to_narrative(sections)
        else:
            _s, email = await self._generate(
                opp, amount, currency, validity_until, want_document=False
            )

        quote = Quote(
            org_id=self.org_id,
            opportunity_id=opportunity_id,
            version=next_version,
            status=QuoteStatus.DRAFT,
            currency=currency,
            amount=amount,
            narrative=narrative,
            document_sections=sections or None,
            email_subject=email.get("subject"),
            email_body=email.get("body_markdown"),
            validity_until=validity_until,
        )
        self.session.add(quote)
        await self.session.flush()
        await self.write_audit(
            action="quote.drafted",
            entity_type="quotes",
            entity_id=quote.id,
            context={"opportunity_id": str(opportunity_id), "version": next_version},
        )
        return quote

    async def discard_draft(self, *, quote_id: uuid.UUID) -> None:
        q = await self.get(quote_id)
        self.require_role(*PIPELINE_WRITE_ROLES)
        if q.status != QuoteStatus.DRAFT:
            raise Validation(
                "Only a draft proposal can be deleted. A proposal that has been "
                "sent is part of the negotiation history — draft a new version "
                "instead.",
                details={"status": q.status.value},
            )
        await self._assert_no_pending_send(q)

        q.is_deleted = True
        q.deleted_at = datetime.now(UTC)
        q.deleted_by = self.actor.user_id
        await self.write_audit(
            action="quote.discarded",
            entity_type="quotes",
            entity_id=q.id,
            context={
                "opportunity_id": str(q.opportunity_id),
                "version": q.version,
                "by_role": self.actor.role,
            },
        )
        await self.session.flush()

    async def void_sent(self, *, quote_id: uuid.UUID, reason: str) -> None:
        from src.models.activity_transcript import Activity
        from src.models.opportunity import CloseOutcome
        from src.services.base import DELETE_ROLES

        q = await self.get(quote_id)
        self.require_role(*DELETE_ROLES)
        if not (reason or "").strip():
            raise Validation("A reason is required to void a sent proposal.")

        is_admin = self.actor.role in ADMIN_VOID_ROLES
        if q.status != QuoteStatus.SENT and not is_admin:
            raise Validation(
                "Only a SENT proposal is voided. A draft is deleted; an "
                "accepted or declined proposal is settled history — an org "
                "admin can still remove one that should never have been sent.",
                details={"status": q.status.value},
            )

        from src.services.opportunity_service import OpportunityService

        opp = await OpportunityService(self.session, self.actor).get(q.opportunity_id)
        if opp.close_outcome is CloseOutcome.WON or opp.contract_id:
            raise Conflict(
                "This deal is won or contract-backed — the proposal behind it "
                "is real history and cannot be voided. Handle it in the CLM.",
                details={"opportunity_id": str(opp.id)},
            )
        replied = (
            await self.session.execute(
                select(Activity.id)
                .where(Activity.opportunity_id == q.opportunity_id)
                .where(Activity.subject.like("Customer reply%"))
                .limit(1)
            )
        ).first()
        if replied and not is_admin:
            raise Conflict(
                "The customer has replied on this deal, so the proposal they "
                "responded to is negotiation history. Send a new version "
                "instead of voiding this one.",
            )

        q.is_deleted = True
        q.deleted_at = datetime.now(UTC)
        q.deleted_by = self.actor.user_id
        await self.write_audit(
            action="quote.voided",
            entity_type="quotes",
            entity_id=q.id,
            context={
                "opportunity_id": str(q.opportunity_id),
                "version": q.version,
                "reason": reason.strip()[:500],
                "by_role": self.actor.role,
                "was_sent_at": q.sent_at.isoformat() if q.sent_at else None,
            },
        )
        await self.session.flush()

    async def _assert_no_pending_send(self, q: Quote) -> None:
        from src.models.action_intent import ActionIntent, IntentStatus

        rows = (
            await self.session.execute(
                select(ActionIntent)
                .where(ActionIntent.org_id == self.org_id)
                .where(ActionIntent.intent_type == "send_proposal")
                .where(
                    ActionIntent.status.in_(
                        [IntentStatus.PENDING_APPROVAL, IntentStatus.APPROVED]
                    )
                )
            )
        ).scalars().all()
        for intent in rows:
            payload = intent.payload or {}
            if str(payload.get("quote_id")) == str(q.id):
                raise Validation(
                    "This proposal has a send awaiting approval. Reject or "
                    "cancel that approval first, then delete the draft.",
                    details={"intent_id": str(intent.id)},
                )

    async def update_draft(
        self,
        *,
        quote_id: uuid.UUID,
        amount: Any = _UNSET,
        currency: Any = _UNSET,
        validity_until: Any = _UNSET,
        narrative: Any = _UNSET,
        document_sections: Any = _UNSET,
        email_subject: Any = _UNSET,
        email_body: Any = _UNSET,
    ) -> Quote:
        q = await self.get(quote_id)
        self.require_role(*PIPELINE_WRITE_ROLES)
        if q.status != QuoteStatus.DRAFT:
            raise Validation(
                "Only a draft proposal can be edited. Draft a new version to "
                "revise a proposal that has already been sent.",
                details={"status": q.status.value},
            )

        changes: dict[str, Any] = {}
        if currency is not _UNSET and currency and currency != q.currency:
            changes["currency"] = {"from": q.currency, "to": currency}
            q.currency = currency
        if amount is not _UNSET and amount is not None:
            amt = Decimal(str(amount))
            if amt < 0:
                raise Validation("amount must be ≥ 0.")
            if amt != q.amount:
                changes["amount"] = {"from": str(q.amount), "to": str(amt)}
                q.amount = amt
        if validity_until is not _UNSET and validity_until != q.validity_until:
            changes["validity_until"] = {
                "from": q.validity_until.isoformat() if q.validity_until else None,
                "to": validity_until.isoformat() if validity_until else None,
            }
            q.validity_until = validity_until
        if narrative is not _UNSET:
            new_narr = (narrative or "").strip()
            if not new_narr:
                from src.services.opportunity_service import OpportunityService

                opp = await OpportunityService(self.session, self.actor).get(
                    q.opportunity_id
                )
                sections, email = await self._generate(
                    opp, q.amount, q.currency, q.validity_until
                )
                new_narr = self._sections_to_narrative(sections)
                q.document_sections = sections or None
                q.email_subject = email.get("subject")
                q.email_body = email.get("body_markdown")
            if new_narr != q.narrative:
                changes["narrative"] = True
                q.narrative = new_narr

        if document_sections is not _UNSET and document_sections is not None:
            cleaned = {
                k: v.strip()
                for k, v in dict(document_sections).items()
                if isinstance(v, str) and v.strip()
            }
            if cleaned != (q.document_sections or {}):
                changes["document_sections"] = True
                q.document_sections = cleaned or None
                q.narrative = self._sections_to_narrative(cleaned)
        if email_subject is not _UNSET:
            new_subject = (email_subject or "").strip()[:255] or None
            if new_subject != q.email_subject:
                changes["email_subject"] = True
                q.email_subject = new_subject
        if email_body is not _UNSET:
            new_body = (email_body or "").strip() or None
            if new_body != q.email_body:
                changes["email_body"] = True
                q.email_body = new_body

        if not changes:
            return q
        await self.session.flush()
        await self.write_audit(
            action="quote.updated",
            entity_type="quotes",
            entity_id=q.id,
            context={"opportunity_id": str(q.opportunity_id), "changes": changes},
        )
        return q

    async def preview_narrative(
        self,
        *,
        opportunity_id: uuid.UUID,
        amount: Decimal | None = None,
        currency: str | None = None,
    ) -> str:
        from src.services.opportunity_service import OpportunityService

        opp = await OpportunityService(self.session, self.actor).get(opportunity_id)
        self.require_role(*PIPELINE_WRITE_ROLES)
        amt = Decimal(str(amount)) if amount is not None else (opp.tcv_amount or Decimal("0"))
        sections, _email = await self._generate(
            opp, amt, currency or opp.tcv_currency
        )
        return self._sections_to_narrative(sections)

    async def preview_draft(
        self,
        *,
        opportunity_id: uuid.UUID,
        amount: Decimal | None = None,
        currency: str | None = None,
        want_document: bool = True,
        want_email: bool = True,
    ) -> dict[str, str]:
        from src.services.opportunity_service import OpportunityService

        opp = await OpportunityService(self.session, self.actor).get(opportunity_id)
        amt = Decimal(str(amount)) if amount is not None else (
            opp.tcv_amount or Decimal("0")
        )
        sections, email = await self._generate(
            opp, amt, currency or opp.tcv_currency,
            want_document=want_document, want_email=want_email,
        )
        return {
            "narrative": self._sections_to_narrative(sections),
            "document_sections": sections,
            "email_subject": email.get("subject", ""),
            "email_body": email.get("body_markdown", ""),
        }


    async def _proposal_context(
        self, opp: Any, amount: Decimal, currency: str,
        validity_until: date | None = None,
    ) -> dict[str, Any]:
        from src.models.account import Account
        from src.models.contact import Contact
        from src.models.region import Region
        from src.models.service_offering import ServiceOffering

        async def name_of(model: Any, pk: Any, col: str = "name") -> str | None:
            if not pk:
                return None
            try:
                return (
                    await self.session.execute(
                        select(getattr(model, col)).where(model.id == pk)
                    )
                ).scalar_one_or_none()
            except Exception:
                return None

        contact_name = None
        if opp.primary_contact_id:
            row = (
                await self.session.execute(
                    select(Contact.first_name, Contact.last_name).where(
                        Contact.id == opp.primary_contact_id
                    )
                )
            ).first()
            if row:
                contact_name = " ".join(x for x in row if x).strip() or None

        from src.models.organization import Organization as _Org

        ctx = {
            "seller_name": await name_of(_Org, self.org_id),
            "opportunity_name": opp.name,
            "account_name": await name_of(Account, opp.account_id),
            "contact_name": contact_name,
            "service_offering": await name_of(
                ServiceOffering, opp.service_offering_id
            ),
            "engagement_type": (
                opp.engagement_type.value if opp.engagement_type else None
            ),
            "stage": opp.stage.value if opp.stage else None,
            "region": await name_of(Region, opp.region_id),
            "amount": str(amount),
            "currency": currency,
            "expected_close_date": (
                str(opp.expected_close_date) if opp.expected_close_date else None
            ),
            "validity_until": str(validity_until) if validity_until else None,
        }
        return {k: v for k, v in ctx.items() if v not in (None, "")}

    async def _sender_name(self, opp: Any) -> str | None:
        from src.models.user import User

        try:
            return (
                await self.session.execute(
                    select(User.full_name).where(User.id == opp.owner_user_id)
                )
            ).scalar_one_or_none()
        except Exception:
            return None

    async def _generate(
        self, opp: Any, amount: Decimal, currency: str,
        validity_until: date | None = None,
        *,
        want_document: bool = True,
        want_email: bool = True,
    ) -> tuple[dict[str, str], dict[str, str]]:
        from src.agents import skill_proposal as skill
        from src.integrations.llm import get_llm_client
        from src.models.agent_decision import AgentDecision, HitlStatus

        ctx = await self._proposal_context(opp, amount, currency, validity_until)
        sender = await self._sender_name(opp)

        sections: dict[str, str] | None = None
        email: dict[str, str] | None = None
        doc_resp = mail_resp = None
        try:
            client = get_llm_client()
            if want_document:
                sections, doc_resp = await skill.draft_document_sections(
                    client, context=ctx
                )
            if want_email:
                email, mail_resp = await skill.draft_covering_email(
                    client, context=ctx, sender_name=sender
                )
        except Exception as exc:
            log.warning("quote.draft_failed", error=str(exc))

        used_fallback = (want_document and sections is None) or (
            want_email and email is None
        )
        sections = (
            (sections or skill.fallback_document_sections(ctx))
            if want_document else {}
        )
        email = (
            (email or skill.fallback_covering_email(ctx, sender))
            if want_email else {}
        )

        input_hash = hashlib.sha256(
            json.dumps(ctx, sort_keys=True, default=str).encode()
        ).hexdigest()
        stamps = []
        if want_document:
            stamps.append(("quote.draft_document", skill.DOCUMENT_PROMPT_VERSION,
                           {"sections": sections}, doc_resp))
        if want_email:
            stamps.append(("quote.draft_email", skill.EMAIL_PROMPT_VERSION,
                           email, mail_resp))
        for agent_id, version, output, resp in stamps:
            self.session.add(
                AgentDecision(
                    org_id=self.org_id,
                    agent_id=agent_id,
                    agent_version="1.0",
                    triggered_by="quote_draft",
                    input_summary=f"proposal draft for {opp.name}",
                    output=output,
                    confidence=getattr(resp, "confidence", None),
                    rationale=getattr(resp, "rationale", None)
                    or ("deterministic fallback" if used_fallback else None),
                    latency_ms=0,
                    llm_provider=getattr(resp, "provider", None),
                    llm_cost_usd=getattr(resp, "cost_usd", None),
                    hitl_status=HitlStatus.NOT_REQUIRED,
                    linked_entity_type="opportunities",
                    linked_entity_id=opp.id,
                    prompt_version=version,
                    model_name=getattr(resp, "model", None),
                    input_hash=input_hash,
                )
            )
        await self.session.flush()
        return sections, email

    @staticmethod
    def _sections_to_narrative(sections: dict[str, str]) -> str:
        from src.agents.skill_proposal import DOCUMENT_SECTIONS

        return "\n\n".join(
            sections[key] for key, _label in DOCUMENT_SECTIONS if sections.get(key)
        )


    async def document_render_context(
        self, q: Quote, *, sections: Any = _UNSET
    ) -> dict[str, Any]:
        from src.models.account import Account
        from src.models.organization import Organization
        from src.models.user import User
        from src.services.opportunity_service import OpportunityService
        from src.services.quote_pdf import local_now

        opp = await OpportunityService(self.session, self.actor).get(q.opportunity_id)

        async def one(col: Any, where: Any) -> Any:
            try:
                return (
                    await self.session.execute(select(col).where(where))
                ).scalar_one_or_none()
            except Exception:
                return None

        account_name = await one(Account.name, Account.id == opp.account_id)
        org_name = await one(Organization.name, Organization.id == self.org_id)
        owner_name = await one(User.full_name, User.id == opp.owner_user_id)
        owner_tz = await one(User.timezone, User.id == opp.owner_user_id)

        from src.models.service_offering import ServiceOffering

        offering = await one(
            ServiceOffering.name, ServiceOffering.id == opp.service_offering_id
        )
        return {
            "quote_number": opp.name,
            "offering": offering,
            "version": q.version,
            "account_name": account_name or "",
            "opportunity_name": opp.name,
            "amount": q.amount,
            "currency": q.currency,
            "validity_until": q.validity_until,
            "narrative": q.narrative,
            "sections": (
                q.document_sections if sections is _UNSET else sections
            ) or None,
            "org_name": org_name or "",
            "prepared_by": owner_name,
            "prepared_on": local_now(owner_tz),
        }

    async def submit_send(
        self,
        *,
        quote_id: uuid.UUID,
        to_contact_id: uuid.UUID,
        subject: str | None = None,
        attach_document: bool = True,
    ) -> Any:
        from src.models.contact import Contact
        from src.services.action_engine import ActionEngine
        from src.services.opportunity_service import OpportunityService

        quote = await self.get(quote_id)
        if quote.status not in (QuoteStatus.DRAFT, QuoteStatus.SENT):
            raise Conflict(f"Quote in status {quote.status.value!r} cannot be sent.")
        opp = await OpportunityService(self.session, self.actor).get(quote.opportunity_id)
        contact = (
            await self.session.execute(
                select(Contact).where(
                    Contact.id == to_contact_id, Contact.org_id == self.org_id
                )
            )
        ).scalar_one_or_none()
        if contact is None:
            raise NotFound("Recipient contact not found in this tenant.")
        await self.assert_recipient_connected(contact, opp)
        subject = (
            subject
            or quote.email_subject
            or f"Proposal — {quote.currency} {quote.amount:,.0f}"
        )
        body = quote.email_body or quote.narrative or subject
        return await ActionEngine(self.session, self.actor).submit(
            intent_type="send_proposal",
            subject_type="opportunities",
            subject_id=quote.opportunity_id,
            payload={
                "quote_id": str(quote.id),
                "opportunity_id": str(quote.opportunity_id),
                "to_contact_id": str(to_contact_id),
                "subject": subject[:255],
                "body_markdown": body[:20_000],
                "document_sections": quote.document_sections or None,
                "document_text": quote.narrative or None,
                "attach_document": attach_document,
                "amount": str(quote.amount),
                "currency": quote.currency,
                "to_contact_name": (
                    " ".join(
                        x for x in (contact.first_name, contact.last_name) if x
                    ).strip()
                    or contact.email
                ),
            },
            evidence_refs=[f"quote:{quote.id}"],
            actor_kind="agent",
            actor_agent_id="platform",
            trigger_ref=f"quote:{quote.id}:send",
            rationale=(
                f"Proposal v{quote.version} for {opp.name} — "
                f"{quote.currency} {quote.amount:,.0f}"
                + (
                    ", valid until "
                    f"{quote.validity_until.day} "
                    f"{quote.validity_until.strftime('%b')} "
                    f"{quote.validity_until.year}"
                    if quote.validity_until else ""
                )
                + "."
            ),
            on_behalf_of_user_id=None,
        )

    async def record_customer_reply(
        self, *, quote_id: uuid.UUID, note: str, disposition: str = "negotiating"
    ) -> None:
        from src.models.activity_transcript import ActivityType
        from src.services.activity_service import ActivityService
        from src.services.deal_coach_service import DealCoachService

        quote = await self.get(quote_id)
        await ActivityService(self.session, self.actor).create(
            activity_type=ActivityType.EMAIL,
            occurred_at=datetime.now(UTC),
            subject=f"Customer reply to proposal v{quote.version} ({disposition})",
            body=note,
            opportunity_id=quote.opportunity_id,
        )
        await self.write_audit(
            action="quote.customer_reply",
            entity_type="quotes",
            entity_id=quote.id,
            context={"disposition": disposition},
        )
        try:
            await DealCoachService(self.session, self.actor).assess(
                quote.opportunity_id, trigger="proposal_reply"
            )
        except Exception as exc:
            log.warning("quote.reply_reassess_failed", error=str(exc))

    async def accept(self, *, quote_id: uuid.UUID) -> Quote:
        from src.services.action_engine import ActionEngine

        quote = await self.get(quote_id)
        if quote.status not in (QuoteStatus.SENT, QuoteStatus.ACCEPTED):
            raise Conflict(
                f"Only a SENT proposal can be accepted (got {quote.status.value!r})."
            )
        already = quote.status == QuoteStatus.ACCEPTED
        quote.status = QuoteStatus.ACCEPTED
        quote.accepted_at = quote.accepted_at or datetime.now(UTC)
        await self.session.flush()
        await self.write_audit(
            action="quote.accepted",
            entity_type="quotes",
            entity_id=quote.id,
            context={"opportunity_id": str(quote.opportunity_id)},
        )
        if not already:
            await ActionEngine(self.session, self.actor).submit(
                intent_type="request_contract",
                subject_type="opportunities",
                subject_id=quote.opportunity_id,
                payload={
                    "opportunity_id": str(quote.opportunity_id),
                    "contract_value": str(quote.amount),
                    "contract_currency": quote.currency,
                },
                evidence_refs=[f"quote:{quote.id}"],
                actor_kind="agent",
                actor_agent_id="platform",
                trigger_ref=f"quote:{quote.id}:request_contract",
                rationale="Customer accepted the proposal — initiate the CLM contract.",
            )
        return quote

    async def decline(self, *, quote_id: uuid.UUID, note: str | None = None) -> Quote:
        quote = await self.get(quote_id)
        if quote.status not in (QuoteStatus.SENT, QuoteStatus.DRAFT):
            raise Conflict(f"Cannot decline a quote in status {quote.status.value!r}.")
        quote.status = QuoteStatus.DECLINED
        quote.declined_at = datetime.now(UTC)
        await self.session.flush()
        await self.write_audit(
            action="quote.declined",
            entity_type="quotes",
            entity_id=quote.id,
            context={"note": (note or "")[:300]},
        )
        return quote
