"""QuoteService — the light commercial-proposal lifecycle (RD §D, MVP-1).

Draft (AI narrative + deterministic fallback) → send (customer-visible ⇒ L1
via the engine) → customer reply (logged as an Activity; Deal Coach
reassesses) → accept (→ CLM contract request) | decline. Negotiation history
IS the version chain + these Activities + status transitions — no parallel
"negotiation" store. Every mutation is scoped + audited; the send and the
contract request go through the Action Execution Engine.
"""

# SCOPE-EXEMPT (region layer only):
#   a quote hangs off an opportunity; region + partner scope ride `OpportunityService.get`, which
#   every path here goes through.
# The ORG predicate is NOT exempt and is linted separately — see
# scripts/tenancy_allowlist.py for why the two axes are kept apart.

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

#: Sentinel for partial updates — distinguishes "not provided" from "set to
#: null/blank" (a blank narrative on edit means "regenerate via AI").
_UNSET: Any = object()

PROMPT_VERSION = "quote.narrative.v1"


#: Who may void a SETTLED proposal (accepted/declined/replied). Deliberately
#: narrower than DELETE_ROLES — nothing else undoes it.
ADMIN_VOID_ROLES = frozenset({"org_admin", "super_admin"})


class QuoteService(TenantScopedService):
    async def get(
        self, quote_id: uuid.UUID, *, include_discarded: bool = False
    ) -> Quote:
        stmt = select(Quote).where(
            Quote.id == quote_id, Quote.org_id == self.org_id
        )
        if not include_discarded:
            # A discarded draft is gone as far as every caller is concerned;
            # only an explicit recovery path may reach it.
            stmt = stmt.where(Quote.is_deleted.is_(False))
        q = (await self.session.execute(stmt)).scalar_one_or_none()
        if q is None:
            raise NotFound("Quote not found.")
        # Iron Rule 4 through the parent deal: a quote is only visible to
        # actors who can see its opportunity (region + restricted-partner
        # overlay). Cross-scope access 404s — existence is never confirmed.
        from src.services.opportunity_service import OpportunityService

        await OpportunityService(self.session, self.actor).get(q.opportunity_id)
        return q

    async def list_for_opportunity(self, opportunity_id: uuid.UUID) -> list[Quote]:
        """The deal's version chain, newest first. Iron Rule 4 through the
        parent deal (same contract as get()) — visible only to actors who
        can see the opportunity."""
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
        """Draft a new proposal version. The opp is resolved through the
        scoped OpportunityService (cross-org/region → 404). If no narrative
        is supplied, the AI drafts one (real LLM, deterministic fallback)."""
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

        # Both artefacts are drafted together: the document AND the covering
        # email that carries it. A caller supplying its own narrative is taken
        # at its word for the document, and still gets an email drafted -- the
        # two were one text until 2026-08-30 and that is the thing being undone.
        sections: dict[str, str] = {
            k: v.strip() for k, v in (document_sections or {}).items()
            if isinstance(v, str) and v.strip()
        }
        email: dict[str, str] = {}
        if sections:
            # The caller supplied the structured document (the dialog edits it
            # section by section). Derive the flat form from it so `narrative`,
            # the PDF fallback and the send fallback never disagree with it.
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
            # A flat narrative with no sections: a hand-written document. Kept
            # as-is; the document simply has no standard structure.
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
        """Discard a DRAFT proposal created by mistake. Soft-delete, recoverable.

        Why draft-only: the version chain IS the negotiation history (RD §D). A
        quote that was ever sent is referenced by reply Activities, the
        send_proposal intent and audit rows — deleting it would rewrite what the
        customer was actually told. A draft has no customer footprint at all, so
        discarding one is the commercial equivalent of deleting an unsent email.

        Why no approval: nothing customer-visible happens, and there is nothing
        to undo — the row survives and stays recoverable.

        Gated with PIPELINE_WRITE_ROLES, the same authority that may create the
        draft and rewrite every field of it. Requiring manager+ here (the rule-13
        gate for account/contact/lead/opportunity) would be theatre: a rep can
        already blank the narrative and change the amount to anything.

        A draft with a PENDING send approval is refused rather than silently
        orphaning that approval — cancel the approval first.
        """
        q = await self.get(quote_id)  # Iron-Rule-4 scoped via the opportunity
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
        """Void a SENT proposal that should never have gone out — the wrong
        recipient, the wrong version, or a test send against real data.

        Why this exists alongside `discard_draft`: a sent proposal is
        negotiation history and must not be casually removable, so the delete
        path refuses one. But "refuses" left NO remedy for a proposal that is
        not history at all — a mis-send. That is the same gap admin lead
        removal closed: an admin must be able to remove junk from real data.

        Fenced so it can never rewrite genuine commercial history:
          * MANAGER+ / admin only — deliberately narrower than the draft
            discard (a rep may delete their own unsent draft; erasing something
            a customer received is a management decision);
          * a REASON is required and audited — a void with no explanation is
            indistinguishable from covering a mistake up;
          * REFUSED once the customer engaged or the deal moved on it: an
            accepted or declined quote, a recorded reply, or a contract-backed
            or won opportunity. Those make it real history, and the honest
            move there is a new version, not an erasure;
          * soft-delete only — the row, the send's audit trail and the
            `send_proposal` intent all survive. The proposal stops counting as
            the deal's live proposal; the record that it was sent does not
            disappear.
        """
        from src.models.activity_transcript import Activity
        from src.models.opportunity import CloseOutcome
        from src.services.base import DELETE_ROLES

        q = await self.get(quote_id)  # Iron-Rule-4 scoped via the opportunity
        self.require_role(*DELETE_ROLES)
        if not (reason or "").strip():
            raise Validation("A reason is required to void a sent proposal.")

        # An ORG ADMIN may also void a settled proposal (accepted / declined /
        # replied). Requested 2026-08-07: an org has to be able to remove a
        # proposal that should never have existed — a test send against real
        # data, a wrong recipient, a version sent from the wrong deal — and
        # "declined" is the state those most often end up in.
        #
        # Fenced the same way rule 13 fences the recycle-bin purge: the more
        # destructive act gets the NARROWER role (org_admin/super_admin, not
        # the manager+ who may void a plain send), a reason is mandatory, the
        # audit row is written BEFORE the delete, and it stays a SOFT delete —
        # the send's intent, its audit trail and the reply Activities all
        # survive, so what the customer was actually told is never rewritten.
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
        # Won / contract-backed stays refused for EVERYONE: that proposal is
        # the basis of booked revenue and a contract in the CLM, which this
        # system does not own.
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
        """Refuse to discard a draft that a pending approval is about to send.

        Deleting the quote out from under a queued `send_proposal` would leave
        an approval whose subject no longer exists — the reviewer would approve
        a send of nothing. Fail loudly and name the fix.
        """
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
        """Edit a DRAFT proposal in place (before it is sent). Only a draft is
        mutable — a sent/accepted/declined proposal is immutable (draft a NEW
        version to change it). Write-gated + scoped through the parent deal +
        audited. A blank narrative regenerates the AI draft (like create)."""
        q = await self.get(quote_id)  # Iron-Rule-4 scoped via the opportunity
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
                # Blank ⇒ regenerate the AI draft (grounded in the parent deal).
                from src.services.opportunity_service import OpportunityService

                opp = await OpportunityService(self.session, self.actor).get(
                    q.opportunity_id
                )
                sections, email = await self._generate(
                    opp, q.amount, q.currency, q.validity_until
                )
                new_narr = self._sections_to_narrative(sections)
                q.document_sections = sections or None
                # The email is regenerated with the document because they are
                # grounded in the same facts; a regenerated document beside a
                # stale email is how they drift apart again.
                q.email_subject = email.get("subject")
                q.email_body = email.get("body_markdown")
            if new_narr != q.narrative:
                changes["narrative"] = True  # don't dump full text into audit
                q.narrative = new_narr

        # The two artefacts are edited INDEPENDENTLY: correcting the covering
        # email must not touch the document, and vice versa. That separation is
        # the point of the change -- one edit changing both is the behaviour
        # being removed.
        if document_sections is not _UNSET and document_sections is not None:
            cleaned = {
                k: v.strip()
                for k, v in dict(document_sections).items()
                if isinstance(v, str) and v.strip()
            }
            if cleaned != (q.document_sections or {}):
                changes["document_sections"] = True  # text stays out of audit
                q.document_sections = cleaned or None
                # `narrative` is kept in step so the PDF fallback, the send
                # fallback and `preview_narrative` never serve a stale document.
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
        """On-demand AI draft of a proposal narrative WITHOUT persisting a quote
        — powers the 'Draft with AI' button in the editor. Reuses the registered
        `quote-narrative` Skill (prompt_version quote.narrative.v1); scoped via
        the parent deal + AgentDecision-stamped, exactly like create."""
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
        """BOTH artefacts, generated without persisting a quote.

        `preview_narrative` above returns only the document and is kept for the
        callers that already use it. This is what the draft dialog asks for:
        generating the two separately, from two calls, is how a document and its
        covering email drift apart before anyone has even saved them.
        """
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
            # Both forms. `narrative` stays for callers written against it; the
            # SECTIONS are what the editor needs — flattening here meant the
            # dialog edited prose and saved prose, so the structure the model
            # produced never reached the document (found 2026-08-30).
            "narrative": self._sections_to_narrative(sections),
            "document_sections": sections,
            "email_subject": email.get("subject", ""),
            "email_body": email.get("body_markdown", ""),
        }

    # -- Drafting: TWO artefacts, one context --------------------------------

    async def _proposal_context(
        self, opp: Any, amount: Decimal, currency: str,
        validity_until: date | None = None,
    ) -> dict[str, Any]:
        """The deal facts both prompts are grounded in.

        STRUCTURED FIELDS ONLY. Until 2026-08-30 the prompt received exactly
        `{deal name, amount, currency}` -- the account, the contact, the
        offering, the engagement type and the close date were all on the record
        and none of them reached the model, which is why drafts read
        generically.

        Free text (opportunity notes, competitor intel) is deliberately NOT
        here: with no user-authored content in the prompt there is nothing for a
        hostile value to hide in. If notes are ever added they MUST go through
        `prompt_hygiene.fence_untrusted` first (H-7).

        Every lookup is best-effort -- a missing name must never fail a draft,
        so an absent fact is simply absent and the prompts are instructed to
        write around it rather than guess.
        """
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
            except Exception:  # a label is never worth failing a draft over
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
            # WHO IS MAKING THE OFFER. The prompts referred to "a Pinacca
            # seller" until 2026-10-05, so every tenant's proposals were
            # written in the vendor's name — an AppsTek document opened "This
            # proposal sets out Pinacca's offer…". The name now comes from the
            # acting organisation's row, which is the same source the rendered
            # PDF already used for its "From" line; only the prompt was left
            # behind.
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
        # Absent facts are dropped rather than sent as nulls: a prompt full of
        # `null` invites the model to fill them in.
        return {k: v for k, v in ctx.items() if v not in (None, "")}

    async def _sender_name(self, opp: Any) -> str | None:
        """The deal owner's display name -- the email signs off with a real
        person or with nothing, never a placeholder."""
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
        """Draft the requested artefacts. Returns (document_sections, email).

        Either can be asked for alone (2026-08-30): a rep may write the covering
        email themselves and have the document drafted, or the reverse. Both are
        legitimate, and generating the unwanted one anyway would bill a model
        call for output that is discarded.

        One model span, two prompts (`src/agents/skill_proposal.py`). Each falls
        back independently and deterministically -- a provider failure produces
        a plain, factual proposal rather than a blank or an invention (rule 3).
        """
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
        except Exception as exc:  # -- deterministic fallback, never silence
            log.warning("quote.draft_failed", error=str(exc))

        # A fallback only counts as one for an artefact that was ASKED for --
        # an unrequested artefact is absent by choice, not by failure.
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

        # One decision row per artefact: they have different prompts and
        # different versions, so a single stamp could not describe both.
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
                    hitl_status=HitlStatus.NOT_REQUIRED,  # the SEND is governed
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
        """Flatten the sections into `narrative`.

        `narrative` stays populated on every new draft so that everything which
        reads it -- `preview_narrative`, the PDF fallback, the send fallback,
        and every existing test -- keeps working unchanged. It is the
        compatibility surface, not a second source of truth.
        """
        from src.agents.skill_proposal import DOCUMENT_SECTIONS

        return "\n\n".join(
            sections[key] for key, _label in DOCUMENT_SECTIONS if sections.get(key)
        )


    async def document_render_context(
        self, q: Quote, *, sections: Any = _UNSET
    ) -> dict[str, Any]:
        """Every argument `render_quote_pdf` needs, gathered once.

        TWO callers: the preview route and the send handler. They must not each
        assemble this -- two places building the document is exactly the defect
        this whole change exists to remove, and it would drift the same way.

        `sections` overrides what the quote holds. The send passes the INTENT's
        copy, because a reviewer may have amended it and the attachment has to
        be what they approved; the preview passes nothing and gets the current
        draft. Both fall back to `narrative` when there are no sections, which
        is every quote drafted before they existed.
        """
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
            # The customer-facing REFERENCE. Was `opp.short_id` -- our internal
            # deal key, which meant nothing to the reader and published a
            # sequential internal identifier on every proposal (2026-08-30).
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
            # A wall-clock the PREPARER would recognise -- stamping UTC puts a
            # time on the document its author never saw.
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
        """Queue the proposal for the owner's approval (L1 floor) via the
        engine. Returns the ActionIntent (PENDING_APPROVAL).

        The recipient-connected check runs here too, not only at post-approval
        execution — an unrelated-account contact must never even reach the
        approval queue and cost a human a review cycle on an invalid intent."""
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
        # THE FIX. This used to be `body = quote.narrative or subject`, which
        # shipped the document text as the covering email and generated a
        # subject that named neither the customer nor the deal. The quote's own
        # email fields are used now, falling back to the narrative ONLY for
        # quotes drafted before those fields existed.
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
                # Carried on the INTENT so the PDF renders from what the
                # reviewer approved. Rendering from `quote.narrative` while the
                # email came from the payload is what let an approve-with-edit
                # silently desynchronise the message from its attachment.
                "document_sections": quote.document_sections or None,
                # The document in its FLAT form. A hand-written or hand-edited
                # document has no sections -- only the AI path produces them --
                # so a card keyed on `document_sections` alone showed nothing at
                # all for a proposal the rep had typed themselves (found
                # 2026-08-30). The PDF already fell back to this; the reviewer's
                # card had no such fallback.
                "document_text": quote.narrative or None,
                "attach_document": attach_document,
                # The $-effect, snapshotted. 005 §6 asks the approval card's
                # IMPACT line to carry it, and a reviewer should not need a
                # second fetch to see the money they are approving.
                "amount": str(quote.amount),
                "currency": quote.currency,
                # WHO it reaches, by name. The card fell back to "the deal
                # contact" because only the id was carried, which is the one
                # fact a reviewer of a customer-visible send most needs.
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
            # The rationale is shown to the reviewer as "why is this here".
            # It used to be a fixed policy sentence, identical on every proposal
            # and already said by the card's AUTHORITY and UNDO lines — so it
            # occupied a block and told the reviewer nothing (2026-08-30). It
            # now states the specifics of THIS send.
            rationale=(
                f"Proposal v{quote.version} for {opp.name} — "
                f"{quote.currency} {quote.amount:,.0f}"
                + (
                    # Built by hand, not with `%-d`: that is glibc-only and this
                    # codebase already hit the Windows difference once
                    # (quote_pdf.fmt_date carries the same note).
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
        """Capture a customer reply as an Activity on the deal (negotiation
        history) and have the Deal Coach reassess. No parallel store."""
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
        # Event-driven reasoning: the negotiation moved — reassess (best-effort).
        try:
            await DealCoachService(self.session, self.actor).assess(
                quote.opportunity_id, trigger="proposal_reply"
            )
        except Exception as exc:  # — coaching never blocks capture
            log.warning("quote.reply_reassess_failed", error=str(exc))

    async def accept(self, *, quote_id: uuid.UUID) -> Quote:
        """Customer accepts in principle → mark ACCEPTED and initiate the CLM
        contract request through the engine (the accept is the human business
        decision; the request is its operational consequence)."""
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
