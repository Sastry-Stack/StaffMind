"""Proposal + follow-up email, end to end on real Postgres.

The defects these pin, all found 2026-08-05:

  * a proposal reported EXECUTED and flipped the quote to SENT while the
    message had only reached a LOCAL MAIL CATCHER — every signal in the system
    said the customer had it. Delivery truth now travels in the intent result
    and the audit row, and a catcher is refused outright in production.
  * "send the proposal" sent a plain-text paragraph with NO proposal attached.
  * customer-facing mail went From no-reply@ with no Reply-To, so a reply
    reached nobody.
  * outbound email had TWO implementations with two config sources; there is
    now one exit (EmailService) and every send writes an audit row.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from sqlalchemy import select

from src.core.exceptions import Conflict
from src.models.action_intent import ActionIntent, IntentStatus
from src.models.audit_log import AuditLog
from src.models.contact import Contact
from src.models.quote import QuoteStatus
from src.models.service_offering import ServiceOffering
from src.services.action_engine import ActionEngine
from src.services.approval_request_service import ApprovalRequestService
from src.services.opportunity_service import OpportunityService
from src.services.quote_service import QuoteService

pytestmark = pytest.mark.integration


def _use_channel(monkeypatch, *, host: str, production: bool,
                 test_mode: bool = False, test_recipients: str = ""):
    """Swap ONLY the email channel + environment; every other setting stays
    real. Patched where EmailService looks it up (module-level import)."""
    from src.core.config import get_settings as _real

    real = _real()

    class _Cfg:
        # These tests are about the SMTP RELAY (a local catcher must be
        # reported as captured, never delivered). Pin the provider so the
        # assertion holds regardless of what EMAIL_PROVIDER the developer's
        # .env selects — with EMAIL_PROVIDER=acs the relay host is irrelevant,
        # because ACS carries the message and there is no sink to detect.
        EMAIL_PROVIDER = "smtp"
        # Explicit, so a test never inherits the deployment's safety net.
        EMAIL_TEST_MODE = test_mode
        EMAIL_TEST_RECIPIENTS = test_recipients
        EMAIL_TEST_REDIRECT_TO = ""

        @property
        def email_test_recipients_list(self):
            return [a.strip() for a in test_recipients.split(",") if a.strip()]
        SMTP_HOST = host
        SMTP_PORT = 1025
        SMTP_FROM_ADDRESS = "no-reply@pinacca.com"
        SMTP_USERNAME = ""
        SMTP_PASSWORD = ""

        def __getattr__(self, name):
            return getattr(real, name)

        @property
        def is_production(self):
            return production

    cfg = _Cfg()
    monkeypatch.setattr("src.services.email_service.get_settings", lambda: cfg)


async def _setup(session, actor_for, w):
    off = ServiceOffering(org_id=w.org_a.id, name="P", code=f"P-{uuid.uuid4().hex[:6]}")
    session.add(off)
    await session.flush()
    rep = actor_for(w.user_rep_a1)
    opp = await OpportunityService(session, rep).create(
        name=f"EmailProp-{uuid.uuid4().hex[:6]}",
        account_id=w.account_a1.id,
        service_offering_id=off.id,
        region_id=w.region_a1.id,
        tcv_currency="USD",
        tcv_amount=Decimal("265870"),
        probability_pct=50,
        has_promise=True,
    )
    contact = Contact(
        org_id=w.org_a.id, account_id=w.account_a1.id, first_name="Dana",
        last_name="Buyer", email=f"dana-{uuid.uuid4().hex[:6]}@customer.test",
    )
    session.add(contact)
    await session.flush()
    quote = await QuoteService(session, rep).create_draft(
        opportunity_id=opp.id, currency="USD", amount=Decimal("265870"),
        narrative="Two-phase delivery.\n\nPhase one covers discovery.",
    )
    return opp, contact, quote


async def _send(session, actor_for, w, contact, quote):
    """submit → approve → execute, the real customer-visible L1 path."""
    rep = actor_for(w.user_rep_a1)
    intent = await QuoteService(session, rep).submit_send(
        quote_id=quote.id, to_contact_id=contact.id,
        subject="Our proposal for you",
    )
    await ApprovalRequestService(session, rep).approve(intent.approval_request_id)
    return await ActionEngine(session, rep).execute_approved(intent.id)


@pytest.mark.asyncio
async def test_proposal_carries_its_document_reply_to_and_html(
    session, seeded_world, actor_for, captured_emails, monkeypatch
):
    _use_channel(monkeypatch, host="smtp.sendgrid.net", production=False)
    w = seeded_world
    opp, contact, quote = await _setup(session, actor_for, w)
    executed = await _send(session, actor_for, w, contact, quote)

    assert executed.status == IntentStatus.EXECUTED
    assert len(captured_emails) == 1
    msg = captured_emails[0]
    assert msg["to"] == contact.email

    # A proposal is a DOCUMENT: the quote PDF is attached, named for the deal.
    assert msg["attachments"], "the proposal PDF must be attached"
    assert msg["attachments"][0].endswith(".pdf")
    assert opp.short_id in msg["attachments"][0]
    assert "application/pdf" in msg["content_types"]
    assert executed.result["attachment"] == msg["attachments"][0]

    # …with a real HTML alternative, not text alone.
    assert "text/html" in msg["content_types"]
    assert "text/plain" in msg["content_types"]

    # A reply must reach a human, never no-reply@.
    assert msg["reply_to"], "customer-facing mail must carry Reply-To"

    assert (await QuoteService(session, actor_for(w.user_rep_a1)).get(quote.id)
            ).status == QuoteStatus.SENT


@pytest.mark.asyncio
async def test_local_catcher_is_reported_as_captured_not_delivered(
    session, seeded_world, actor_for, captured_emails, monkeypatch
):
    """The original defect: mail parked in Mailpit was indistinguishable from
    mail a customer received."""
    _use_channel(monkeypatch, host="mailpit", production=False)
    w = seeded_world
    _opp, contact, quote = await _setup(session, actor_for, w)
    executed = await _send(session, actor_for, w, contact, quote)

    assert executed.result["delivered"] is False
    assert "dev_sink" in executed.result["channel"]
    assert "NOT delivered" in executed.result["delivery_note"]

    audit = (
        await session.execute(
            select(AuditLog)
            .where(AuditLog.org_id == w.org_a.id)
            .where(AuditLog.action == "email.captured_locally")
        )
    ).scalars().all()
    assert audit, "a captured (undelivered) send must be auditable as such"
    assert audit[-1].context["to"] == contact.email
    assert audit[-1].context["purpose"] == "send_proposal"


@pytest.mark.asyncio
async def test_real_relay_reports_delivered_and_audits_the_send(
    session, seeded_world, actor_for, captured_emails, monkeypatch
):
    _use_channel(monkeypatch, host="smtp.sendgrid.net", production=False)
    w = seeded_world
    _opp, contact, quote = await _setup(session, actor_for, w)
    executed = await _send(session, actor_for, w, contact, quote)

    assert executed.result["delivered"] is True
    assert "dev_sink" not in executed.result["channel"]
    sent = (
        await session.execute(
            select(AuditLog)
            .where(AuditLog.org_id == w.org_a.id)
            .where(AuditLog.action == "email.sent")
        )
    ).scalars().all()
    assert sent
    assert sent[-1].context["attachments"], "the PDF must be recorded in audit"
    assert sent[-1].context["reply_to"]


@pytest.mark.asyncio
async def test_production_refuses_a_local_catcher_and_leaves_the_quote_unsent(
    session, seeded_world, actor_for, captured_emails, monkeypatch
):
    """Mock-in-dev, fail-loud-in-prod: a catcher in production would mean
    believing customers received proposals that never left the building."""
    _use_channel(monkeypatch, host="mailpit", production=True)
    w = seeded_world
    _opp, contact, quote = await _setup(session, actor_for, w)
    rep = actor_for(w.user_rep_a1)
    intent = await QuoteService(session, rep).submit_send(
        quote_id=quote.id, to_contact_id=contact.id, subject="s",
    )
    await ApprovalRequestService(session, rep).approve(intent.approval_request_id)
    with pytest.raises(Conflict, match="NOT sent"):
        await ActionEngine(session, rep).execute_approved(intent.id)

    assert captured_emails == [], "nothing may reach the wire"
    assert (await QuoteService(session, rep).get(quote.id)).status != QuoteStatus.SENT, (
        "a refused send must never advance the quote"
    )
    row = (
        await session.execute(select(ActionIntent).where(ActionIntent.id == intent.id))
    ).scalar_one()
    assert row.status == IntentStatus.FAILED


@pytest.mark.asyncio
async def test_unconfigured_email_refuses_instead_of_pretending(
    session, seeded_world, actor_for, captured_emails, monkeypatch
):
    """No relay at all: the approved proposal must fail visibly, not vanish."""
    _use_channel(monkeypatch, host="", production=False)
    w = seeded_world
    _opp, contact, quote = await _setup(session, actor_for, w)
    rep = actor_for(w.user_rep_a1)
    intent = await QuoteService(session, rep).submit_send(
        quote_id=quote.id, to_contact_id=contact.id, subject="s",
    )
    await ApprovalRequestService(session, rep).approve(intent.approval_request_id)
    with pytest.raises(Conflict, match="NOT sent"):
        await ActionEngine(session, rep).execute_approved(intent.id)

    assert captured_emails == []

    # WHERE the failure is recorded, and why: the engine runs each handler in a
    # SAVEPOINT and rolls it back on failure, so an `email.failed` row written
    # inside the handler cannot survive — by design, since the handler's
    # partial work must not persist either. The engine's own ledger is the
    # record for engine-driven sends: the intent lands FAILED with the reason.
    # (`email.failed` still lands for callers outside the engine — notification
    # fallback, digests, password reset — whose transactions are not unwound.)
    row = (
        await session.execute(select(ActionIntent).where(ActionIntent.id == intent.id))
    ).scalar_one()
    assert row.status == IntentStatus.FAILED
    assert "not connected" in (row.error or ""), row.error
    assert (await QuoteService(session, rep).get(quote.id)).status != QuoteStatus.SENT


@pytest.mark.asyncio
async def test_test_mode_protects_real_customer_contacts(
    session, seeded_world, actor_for, captured_emails, monkeypatch
):
    """This database holds REAL contacts migrated from Dynamics. With
    EMAIL_TEST_MODE on, a proposal must reach the approved TEST mailboxes and
    never the customer — while still recording who it was meant for."""
    _use_channel(monkeypatch, host="smtp.sendgrid.net", production=False,
                 test_mode=True,
                 test_recipients="skoonisetty@pinacca.com,nnarasimhaiah@pinacca.com")
    w = seeded_world
    _opp, contact, quote = await _setup(session, actor_for, w)
    executed = await _send(session, actor_for, w, contact, quote)

    msg = captured_emails[0]
    # BOTH approved mailboxes, and nobody else.
    assert "skoonisetty@pinacca.com" in msg["to"]
    assert "nnarasimhaiah@pinacca.com" in msg["to"]
    assert contact.email not in (msg["to"] or ""), "the customer was NOT emailed"
    assert msg["subject"].startswith("[LOCAL TEST]")

    # The result never claims a customer send that went to a test inbox.
    assert executed.result["sent_to"] == contact.email  # intended recipient
    assert "was NOT emailed" in executed.result.get("delivery_note", "")

    audit = (
        await session.execute(
            select(AuditLog)
            .where(AuditLog.org_id == w.org_a.id)
            .where(AuditLog.action == "email.sent")
        )
    ).scalars().all()
    assert "skoonisetty@pinacca.com" in audit[-1].context["to"]
    assert "nnarasimhaiah@pinacca.com" in audit[-1].context["to"]
    assert audit[-1].context["intended_to"] == contact.email
    assert audit[-1].context["test_mode"] is True


@pytest.mark.asyncio
async def test_test_mode_in_production_is_refused_not_silently_honoured(
    session, seeded_world, actor_for, captured_emails, monkeypatch
):
    """Diverting customer mail to a test mailbox in production would mean
    customers silently never receive proposals. Refuse instead."""
    _use_channel(monkeypatch, host="smtp.sendgrid.net", production=True,
                 test_mode=True,
                 test_recipients="skoonisetty@pinacca.com,nnarasimhaiah@pinacca.com")
    w = seeded_world
    _opp, contact, quote = await _setup(session, actor_for, w)
    rep = actor_for(w.user_rep_a1)
    intent = await QuoteService(session, rep).submit_send(
        quote_id=quote.id, to_contact_id=contact.id, subject="s",
    )
    await ApprovalRequestService(session, rep).approve(intent.approval_request_id)
    with pytest.raises(Conflict, match="NOT sent"):
        await ActionEngine(session, rep).execute_approved(intent.id)
    assert captured_emails == []


@pytest.mark.asyncio
async def test_a_mis_sent_proposal_can_be_voided_by_a_manager(
    session, seeded_world, actor_for, captured_emails, monkeypatch
):
    """A SENT proposal is normally negotiation history and the delete path
    refuses it — which left NO remedy for a mis-send (wrong recipient, wrong
    version, or a test against real data). Voiding is that remedy: manager+,
    reason required, soft, and the send's audit trail survives."""
    _use_channel(monkeypatch, host="smtp.sendgrid.net", production=False)
    w = seeded_world
    opp, contact, quote = await _setup(session, actor_for, w)
    await _send(session, actor_for, w, contact, quote)
    rep = actor_for(w.user_rep_a1)
    assert (await QuoteService(session, rep).get(quote.id)).status == QuoteStatus.SENT

    # A rep may not erase something a customer received.
    from src.core.exceptions import PermissionDenied

    with pytest.raises(PermissionDenied):
        await QuoteService(session, rep).void_sent(
            quote_id=quote.id, reason="oops")

    # A reason is not optional.
    mgr = actor_for(w.user_exec_a)
    with pytest.raises(Exception):
        await QuoteService(session, mgr).void_sent(quote_id=quote.id, reason="  ")

    await QuoteService(session, mgr).void_sent(
        quote_id=quote.id, reason="Test send during email work.")

    # Gone from the deal's proposals…
    remaining = await QuoteService(session, mgr).list_for_opportunity(opp.id)
    assert all(q.id != quote.id for q in remaining)

    # …but the void AND the original send are still on the record.
    actions = {
        a.action for a in (
            await session.execute(
                select(AuditLog).where(AuditLog.org_id == w.org_a.id)
            )
        ).scalars().all()
    }
    assert "quote.voided" in actions
    assert "email.sent" in actions, "the send must remain auditable"


@pytest.mark.asyncio
async def test_void_is_refused_once_the_customer_engaged(
    session, seeded_world, actor_for, captured_emails, monkeypatch
):
    """Real negotiation history must not be erasable: once the customer has
    replied, the answer is a new version, not a void."""
    _use_channel(monkeypatch, host="smtp.sendgrid.net", production=False)
    w = seeded_world
    _opp, contact, quote = await _setup(session, actor_for, w)
    await _send(session, actor_for, w, contact, quote)
    rep = actor_for(w.user_rep_a1)
    await QuoteService(session, rep).record_customer_reply(
        quote_id=quote.id, note="Can you improve the terms?",
        disposition="negotiating",
    )
    with pytest.raises(Conflict, match="replied"):
        await QuoteService(session, actor_for(w.user_exec_a)).void_sent(
            quote_id=quote.id, reason="tidy up")
