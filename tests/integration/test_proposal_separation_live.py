"""The proposal's email and its document are TWO artefacts (UAT 2026-08-30).

Before this, `QuoteService.submit_send` did:

    body = quote.narrative or subject

so the covering email WAS the document, word for word, and the subject was a
bare "Proposal — USD 250,000" naming neither the customer nor the deal. The
approver could edit the email in Approvals, but the PDF still rendered from
`quote.narrative` — so an approve-with-edit left the message and its attachment
saying different things, silently.

Every test here is a property that was broken or absent then. The two marked
TOMBSTONE are the ones that would have caught the original defect.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest

from src.models.action_intent import IntentStatus
from src.models.contact import Contact
from src.models.service_offering import ServiceOffering
from src.services.action_engine import ActionEngine
from src.services.opportunity_service import OpportunityService
from src.services.quote_service import QuoteService

pytestmark = pytest.mark.integration


async def _deal_with_contact(session, actor, w):
    """An open deal plus a contact on its account, which the send requires."""
    off = ServiceOffering(
        org_id=w.org_a.id, name="PS", code=f"PS-{uuid.uuid4().hex[:6]}"
    )
    session.add(off)
    await session.flush()
    opp = await OpportunityService(session, actor).create(
        name=f"Prop-{uuid.uuid4().hex[:6]}",
        account_id=w.account_a1.id,
        service_offering_id=off.id,
        region_id=w.region_a1.id,
        tcv_currency="USD",
        tcv_amount=Decimal("250000"),
        probability_pct=50,
    )
    contact = Contact(
        org_id=w.org_a.id, account_id=w.account_a1.id,
        first_name="Dana", last_name="Reed",
        email=f"dana-{uuid.uuid4().hex[:5]}@customer.test",
    )
    session.add(contact)
    await session.flush()
    return opp, contact


@pytest.mark.asyncio
async def test_the_email_and_the_document_are_different_text(
    session, seeded_world, actor_for
):
    """TOMBSTONE. `body = quote.narrative` made these identical by
    construction."""
    w = seeded_world
    rep = actor_for(w.user_rep_a1)
    opp, _ = await _deal_with_contact(session, rep, w)

    q = await QuoteService(session, rep).create_draft(
        opportunity_id=opp.id, amount=Decimal("125000"), currency="USD"
    )
    assert q.email_body, "a draft must carry a covering email"
    assert q.narrative, "a draft must carry a document"
    assert q.email_body.strip() != q.narrative.strip()


@pytest.mark.asyncio
async def test_the_subject_is_not_a_bare_amount(session, seeded_world, actor_for):
    w = seeded_world
    rep = actor_for(w.user_rep_a1)
    opp, _ = await _deal_with_contact(session, rep, w)

    q = await QuoteService(session, rep).create_draft(
        opportunity_id=opp.id, amount=Decimal("125000"), currency="USD"
    )
    assert q.email_subject
    assert q.email_subject != "Proposal — USD 125,000"


@pytest.mark.asyncio
async def test_the_send_carries_the_email_not_the_document(
    session, seeded_world, actor_for
):
    w = seeded_world
    rep = actor_for(w.user_rep_a1)
    opp, contact = await _deal_with_contact(session, rep, w)
    svc = QuoteService(session, rep)

    q = await svc.create_draft(
        opportunity_id=opp.id, amount=Decimal("125000"), currency="USD"
    )
    intent = await svc.submit_send(quote_id=q.id, to_contact_id=contact.id)
    p = intent.payload
    assert p["body_markdown"].strip() == (q.email_body or "").strip()
    assert p["body_markdown"].strip() != (q.narrative or "").strip()
    # The document rides along so the attachment renders from what was approved.
    assert p["document_sections"]
    assert p["attach_document"] is True


@pytest.mark.asyncio
async def test_editing_the_email_at_approval_leaves_the_document_alone(
    session, seeded_world, actor_for
):
    """TOMBSTONE for the silent divergence: the reviewer could rewrite the
    message while the attachment still rendered the original text."""
    w = seeded_world
    owner = actor_for(w.user_rep_a1)  # amending is owner/on-behalf-of/manager
    opp, contact = await _deal_with_contact(session, owner, w)
    svc = QuoteService(session, owner)

    q = await svc.create_draft(
        opportunity_id=opp.id, amount=Decimal("125000"), currency="USD"
    )
    intent = await svc.submit_send(quote_id=q.id, to_contact_id=contact.id)
    before = dict(intent.payload["document_sections"])

    await ActionEngine(session, owner).amend_payload(
        intent.id, changes={"body_markdown": "A completely rewritten note."}
    )
    await session.refresh(intent)
    assert intent.payload["body_markdown"] == "A completely rewritten note."
    assert intent.payload["document_sections"] == before


@pytest.mark.asyncio
async def test_the_reviewer_can_actually_amend_the_document(
    session, seeded_world, actor_for
):
    """Regression for a defect introduced BY this change and caught in live
    testing: `amend_payload` filtered edits with `isinstance(v, str)`, so a
    dict was silently dropped. The amend reported success and changed nothing —
    an approver could correct the document, see no error, and send the
    uncorrected one.
    """
    w = seeded_world
    owner = actor_for(w.user_rep_a1)  # amending is owner/on-behalf-of/manager
    opp, contact = await _deal_with_contact(session, owner, w)
    svc = QuoteService(session, owner)

    q = await svc.create_draft(
        opportunity_id=opp.id, amount=Decimal("125000"), currency="USD"
    )
    intent = await svc.submit_send(quote_id=q.id, to_contact_id=contact.id)
    email_before = intent.payload["body_markdown"]

    await ActionEngine(session, owner).amend_payload(
        intent.id,
        changes={
            "document_sections": {
                **intent.payload["document_sections"],
                "executive_summary": "Corrected by the reviewer.",
            }
        },
    )
    await session.refresh(intent)
    assert (
        intent.payload["document_sections"]["executive_summary"]
        == "Corrected by the reviewer."
    )
    # ... and the email it did not touch is untouched.
    assert intent.payload["body_markdown"] == email_before


@pytest.mark.asyncio
async def test_wiring_is_still_not_reviewer_editable(
    session, seeded_world, actor_for
):
    """`attach_document` is a decision about what is sent, not the words in
    it — the whitelist is "the words, never the wiring"."""
    from src.core.exceptions import Validation

    w = seeded_world
    owner = actor_for(w.user_rep_a1)  # amending is owner/on-behalf-of/manager
    opp, contact = await _deal_with_contact(session, owner, w)
    svc = QuoteService(session, owner)

    q = await svc.create_draft(
        opportunity_id=opp.id, amount=Decimal("125000"), currency="USD"
    )
    intent = await svc.submit_send(quote_id=q.id, to_contact_id=contact.id)
    for field, value in (
        ("attach_document", False),
        ("to_contact_id", str(uuid.uuid4())),
    ):
        with pytest.raises(Validation):
            await ActionEngine(session, owner).amend_payload(
                intent.id, changes={field: value}
            )


@pytest.mark.asyncio
async def test_choosing_not_to_attach_is_recorded_on_the_intent(
    session, seeded_world, actor_for
):
    w = seeded_world
    rep = actor_for(w.user_rep_a1)
    opp, contact = await _deal_with_contact(session, rep, w)
    svc = QuoteService(session, rep)

    q = await svc.create_draft(
        opportunity_id=opp.id, amount=Decimal("125000"), currency="USD"
    )
    intent = await svc.submit_send(
        quote_id=q.id, to_contact_id=contact.id, attach_document=False
    )
    assert intent.payload["attach_document"] is False


@pytest.mark.asyncio
async def test_a_legacy_quote_with_only_a_narrative_still_sends(
    session, seeded_world, actor_for
):
    """Every quote drafted before this change has `narrative` and nothing else.
    The send must fall back to it rather than refuse or send an empty body."""
    w = seeded_world
    rep = actor_for(w.user_rep_a1)
    opp, contact = await _deal_with_contact(session, rep, w)
    svc = QuoteService(session, rep)

    q = await svc.create_draft(
        opportunity_id=opp.id, amount=Decimal("125000"), currency="USD"
    )
    # Rewind it to the old shape.
    q.email_subject = None
    q.email_body = None
    q.document_sections = None
    await session.flush()

    intent = await svc.submit_send(quote_id=q.id, to_contact_id=contact.id)
    assert intent.payload["body_markdown"].strip() == q.narrative.strip()
    assert intent.payload["document_sections"] is None
    assert intent.status is IntentStatus.PENDING_APPROVAL


@pytest.mark.asyncio
async def test_the_document_renders_with_and_without_sections(
    session, seeded_world, actor_for
):
    """The preview path, and the compatibility fallback beside it."""
    from src.services.quote_pdf import render_quote_pdf

    w = seeded_world
    rep = actor_for(w.user_rep_a1)
    opp, _ = await _deal_with_contact(session, rep, w)
    svc = QuoteService(session, rep)

    q = await svc.create_draft(
        opportunity_id=opp.id, amount=Decimal("125000"), currency="USD"
    )
    ctx = await svc.document_render_context(q)
    assert ctx["sections"], "a fresh draft renders from its sections"
    assert render_quote_pdf(**ctx)[:4] == b"%PDF"

    legacy = await svc.document_render_context(q, sections=None)
    assert legacy["sections"] is None
    assert render_quote_pdf(**legacy)[:4] == b"%PDF"


@pytest.mark.asyncio
async def test_editing_one_artefact_never_rewrites_the_other(
    session, seeded_world, actor_for
):
    """The draft-time equivalent of the approval-time property above."""
    w = seeded_world
    rep = actor_for(w.user_rep_a1)
    opp, _ = await _deal_with_contact(session, rep, w)
    svc = QuoteService(session, rep)

    q = await svc.create_draft(
        opportunity_id=opp.id, amount=Decimal("125000"), currency="USD"
    )
    doc_before = dict(q.document_sections or {})

    q = await svc.update_draft(quote_id=q.id, email_body="My own note.")
    assert q.email_body == "My own note."
    assert dict(q.document_sections or {}) == doc_before

    email_before = q.email_body
    q = await svc.update_draft(
        quote_id=q.id,
        document_sections={**doc_before, "executive_summary": "My own summary."},
    )
    assert q.document_sections["executive_summary"] == "My own summary."
    assert q.email_body == email_before
    # `narrative` is kept in step, so the PDF fallback never serves stale text.
    assert "My own summary." in q.narrative


@pytest.mark.asyncio
async def test_a_cross_region_actor_cannot_render_the_document(
    session, seeded_world, actor_for
):
    """The preview rides the quote's own read gate (Iron Rule 4)."""
    from src.core.exceptions import NotFound

    w = seeded_world
    rep = actor_for(w.user_rep_a1)
    opp, _ = await _deal_with_contact(session, rep, w)
    q = await QuoteService(session, rep).create_draft(
        opportunity_id=opp.id, amount=Decimal("125000"), currency="USD"
    )
    await session.commit()

    outsider = QuoteService(session, actor_for(w.user_pre_sales_a2))
    with pytest.raises(NotFound):
        await outsider.get(q.id)
