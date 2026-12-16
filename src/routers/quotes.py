"""Quotes / proposals HTTP surface (MVP-1, RD §D).

Thin surface over QuoteService: draft → send (L1 via the engine) → record
customer reply → accept (→ CLM contract request) | decline. The seller
makes the business decisions; the AI organization does the operational work.
"""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Response
from pydantic import BaseModel, Field

from src.core.deps import CurrentActor, DbSession
from src.services.quote_service import QuoteService

router = APIRouter(prefix="/api/v1/quotes", tags=["quotes"])


def _quote_out(q: Any) -> dict[str, Any]:
    return {
        "id": str(q.id),
        "opportunity_id": str(q.opportunity_id),
        "version": q.version,
        "status": q.status.value,
        "currency": q.currency,
        "amount": str(q.amount),
        "narrative": q.narrative,
        # The two artefacts, separately (2026-08-30). `narrative` stays for
        # every caller that already reads it; these are what the draft dialog
        # edits independently.
        "document_sections": q.document_sections or {},
        "email_subject": q.email_subject,
        "email_body": q.email_body,
        "validity_until": q.validity_until.isoformat() if q.validity_until else None,
        "sent_at": q.sent_at.isoformat() if q.sent_at else None,
        "accepted_at": q.accepted_at.isoformat() if q.accepted_at else None,
    }


class DraftBody(BaseModel):
    opportunity_id: uuid.UUID
    amount: Decimal
    currency: str = Field(min_length=3, max_length=3)
    validity_until: date | None = None
    narrative: str | None = None
    #: The document's standard sections. Supplied by the editor, which edits
    #: them section by section rather than as one blob.
    document_sections: dict[str, str] | None = None


class UpdateDraftBody(BaseModel):
    """Partial edit of a DRAFT proposal — only fields present change; a blank
    narrative regenerates the AI draft."""
    amount: Decimal | None = None
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    validity_until: date | None = None
    narrative: str | None = None
    #: The document's standard sections, and the covering email. Each is edited
    #: on its own -- correcting the email must not touch the document, which is
    #: the whole point of them being two artefacts.
    document_sections: dict[str, str] | None = None
    email_subject: str | None = None
    email_body: str | None = None


class DraftNarrativeBody(BaseModel):
    opportunity_id: uuid.UUID
    amount: Decimal | None = None
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    #: Which artefact(s) to draft. Both by default -- the existing behaviour.
    #: A rep may write one themselves and have the other drafted, and asking
    #: for one should not pay for a model call whose output is thrown away.
    want_document: bool = True
    want_email: bool = True


class SendBody(BaseModel):
    to_contact_id: uuid.UUID
    subject: str | None = None
    #: Defaults to True -- today's behaviour. False sends the covering note
    #: alone, which is a deliberate choice and not a failure to attach.
    attach_document: bool = True


class ReplyBody(BaseModel):
    note: str = Field(min_length=1, max_length=4000)
    disposition: str = "negotiating"


class DeclineBody(BaseModel):
    note: str | None = None


class VoidBody(BaseModel):
    """Voiding a SENT proposal requires saying why — an unexplained erasure of
    something a customer received is indistinguishable from a cover-up."""
    reason: str = Field(min_length=3, max_length=500)


@router.get("")
async def list_quotes(
    actor: CurrentActor,
    session: DbSession,
    opportunity_id: uuid.UUID,
) -> dict[str, Any]:
    """The deal's proposal version chain (newest first). Scoped through
    the parent opportunity — cross-region/partner reads 404."""
    rows = await QuoteService(session, actor).list_for_opportunity(opportunity_id)
    return {"items": [_quote_out(q) for q in rows]}


@router.post("", status_code=201)
async def draft_quote(
    actor: CurrentActor, session: DbSession, body: DraftBody
) -> dict[str, Any]:
    q = await QuoteService(session, actor).create_draft(
        opportunity_id=body.opportunity_id,
        amount=body.amount,
        currency=body.currency,
        validity_until=body.validity_until,
        narrative=body.narrative,
        document_sections=body.document_sections,
    )
    return _quote_out(q)


@router.patch("/{quote_id}")
async def update_quote(
    actor: CurrentActor, session: DbSession, quote_id: uuid.UUID, body: UpdateDraftBody
) -> dict[str, Any]:
    """Edit a draft proposal (amount / currency / validity / narrative). Only
    fields present in the request body are changed."""

    fs = body.model_fields_set
    kwargs: dict[str, Any] = {}
    if "amount" in fs:
        kwargs["amount"] = body.amount
    if "currency" in fs:
        kwargs["currency"] = body.currency
    if "validity_until" in fs:
        kwargs["validity_until"] = body.validity_until
    if "narrative" in fs:
        kwargs["narrative"] = body.narrative
    for field in ("document_sections", "email_subject", "email_body"):
        if field in fs:
            kwargs[field] = getattr(body, field)
    q = await QuoteService(session, actor).update_draft(quote_id=quote_id, **kwargs)
    return _quote_out(q)


@router.delete("/{quote_id}", status_code=204, response_model=None)
async def delete_quote(
    actor: CurrentActor, session: DbSession, quote_id: uuid.UUID
) -> None:
    """Discard a DRAFT proposal created by mistake — soft-delete, recoverable.

    Draft-only: a sent proposal is negotiation history (RD §D). No approval
    step — nothing customer-visible happens and the row survives. Refused if a
    send approval is already pending on this quote.
    """
    await QuoteService(session, actor).discard_draft(quote_id=quote_id)


@router.post("/{quote_id}/void", status_code=204, response_model=None)
async def void_quote(
    actor: CurrentActor, session: DbSession, quote_id: uuid.UUID, body: VoidBody
) -> None:
    """Void a SENT proposal that should never have gone out — wrong recipient,
    wrong version, or a test send against real data.

    Manager+/admin, reason required and audited. REFUSED once the customer
    engaged (reply, accept, decline) or the deal is won/contract-backed: then
    the proposal is genuine history and the answer is a new version. Soft
    delete — the send's audit trail and intent survive.
    """
    await QuoteService(session, actor).void_sent(quote_id=quote_id, reason=body.reason)


@router.get("/{quote_id}/document.pdf", response_model=None)
async def preview_document(
    actor: CurrentActor, session: DbSession, quote_id: uuid.UUID
) -> Response:
    """The proposal document, rendered from its CURRENT content.

    Until 2026-08-30 `render_quote_pdf` was called from exactly one place --
    inside the send, after approval -- and the bytes went straight into the
    attachment. They were never stored and no route returned them, so the
    customer was the first person ever to see the rendered document. A reviewer
    approving a customer-facing file sight-unseen is the same "approve blind"
    problem the approval card exists to prevent.

    Rendered on demand, stored nowhere: the file is a projection of the record,
    so there is nothing to keep in sync and nothing that can go stale. It also
    means this works in an environment with no document storage configured.

    Scoped by the quote's own read (`QuoteService.get` -> the parent deal),
    so cross-org and cross-region are 404 exactly as everywhere else.
    """
    from src.services.quote_pdf import quote_pdf_filename, render_quote_pdf

    svc = QuoteService(session, actor)
    q = await svc.get(quote_id)
    ctx = await svc.document_render_context(q)
    pdf = render_quote_pdf(**ctx)
    name = quote_pdf_filename(ctx["quote_number"], q.version)
    return Response(
        content=pdf,
        media_type="application/pdf",
        # `inline`: this is a preview, so it opens in the viewer rather than
        # landing in Downloads as a file the reviewer then has to clean up.
        headers={"Content-Disposition": f'inline; filename="{name}"'},
    )


@router.post("/draft-narrative")
async def draft_narrative(
    actor: CurrentActor, session: DbSession, body: DraftNarrativeBody
) -> dict[str, Any]:
    """On-demand AI draft for the dialog's Generate button — BOTH the document
    and the covering email, without persisting a quote.

    Still returns `narrative`, so any caller written against the old shape keeps
    working; the two email keys are additive.
    """
    return await QuoteService(session, actor).preview_draft(
        opportunity_id=body.opportunity_id,
        amount=body.amount,
        currency=body.currency,
        want_document=body.want_document,
        want_email=body.want_email,
    )


@router.post("/{quote_id}/send")
async def send_quote(
    actor: CurrentActor, session: DbSession, quote_id: uuid.UUID, body: SendBody
) -> dict[str, Any]:
    intent = await QuoteService(session, actor).submit_send(
        quote_id=quote_id,
        to_contact_id=body.to_contact_id,
        subject=body.subject,
        attach_document=body.attach_document,
    )
    return {
        "intent_id": str(intent.id),
        "status": intent.status.value,
        "approval_request_id": (
            str(intent.approval_request_id) if intent.approval_request_id else None
        ),
    }


@router.post("/{quote_id}/reply")
async def reply_quote(
    actor: CurrentActor, session: DbSession, quote_id: uuid.UUID, body: ReplyBody
) -> dict[str, Any]:
    await QuoteService(session, actor).record_customer_reply(
        quote_id=quote_id, note=body.note, disposition=body.disposition
    )
    return {"status": "recorded"}


@router.post("/{quote_id}/accept")
async def accept_quote(
    actor: CurrentActor, session: DbSession, quote_id: uuid.UUID
) -> dict[str, Any]:
    q = await QuoteService(session, actor).accept(quote_id=quote_id)
    return _quote_out(q)


@router.post("/{quote_id}/decline")
async def decline_quote(
    actor: CurrentActor, session: DbSession, quote_id: uuid.UUID, body: DeclineBody
) -> dict[str, Any]:
    q = await QuoteService(session, actor).decline(quote_id=quote_id, note=body.note)
    return _quote_out(q)
