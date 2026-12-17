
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
    document_sections: dict[str, str] | None = None


class UpdateDraftBody(BaseModel):
    amount: Decimal | None = None
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    validity_until: date | None = None
    narrative: str | None = None
    document_sections: dict[str, str] | None = None
    email_subject: str | None = None
    email_body: str | None = None


class DraftNarrativeBody(BaseModel):
    opportunity_id: uuid.UUID
    amount: Decimal | None = None
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    want_document: bool = True
    want_email: bool = True


class SendBody(BaseModel):
    to_contact_id: uuid.UUID
    subject: str | None = None
    attach_document: bool = True


class ReplyBody(BaseModel):
    note: str = Field(min_length=1, max_length=4000)
    disposition: str = "negotiating"


class DeclineBody(BaseModel):
    note: str | None = None


class VoidBody(BaseModel):
    reason: str = Field(min_length=3, max_length=500)


@router.get("")
async def list_quotes(
    actor: CurrentActor,
    session: DbSession,
    opportunity_id: uuid.UUID,
) -> dict[str, Any]:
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
    await QuoteService(session, actor).discard_draft(quote_id=quote_id)


@router.post("/{quote_id}/void", status_code=204, response_model=None)
async def void_quote(
    actor: CurrentActor, session: DbSession, quote_id: uuid.UUID, body: VoidBody
) -> None:
    await QuoteService(session, actor).void_sent(quote_id=quote_id, reason=body.reason)


@router.get("/{quote_id}/document.pdf", response_model=None)
async def preview_document(
    actor: CurrentActor, session: DbSession, quote_id: uuid.UUID
) -> Response:
    from src.services.quote_pdf import quote_pdf_filename, render_quote_pdf

    svc = QuoteService(session, actor)
    q = await svc.get(quote_id)
    ctx = await svc.document_render_context(q)
    pdf = render_quote_pdf(**ctx)
    name = quote_pdf_filename(ctx["quote_number"], q.version)
    return Response(
        content=pdf,
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="{name}"'},
    )


@router.post("/draft-narrative")
async def draft_narrative(
    actor: CurrentActor, session: DbSession, body: DraftNarrativeBody
) -> dict[str, Any]:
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
