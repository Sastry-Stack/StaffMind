"""Every outbound email flow goes through the ONE exit.

Before this, four flows sent mail four different ways: proposals and follow-ups
via a global env-configured helper, digests via a SECOND complete SMTP
implementation reading per-org settings, notifications via the helper again, and
password reset likewise. Consequences that actually bit:

  * the live-data redirect protected only the flows that used EmailService — a
    digest or notification could still reach a real address;
  * nothing but the proposal path wrote an audit row, so "did we email them?"
    was unanswerable for the rest;
  * two config sources meant two silent failure modes.

These tests pin the consolidation: one socket, one audit trail, one safety net.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from src.models.audit_log import AuditLog
from src.models.user import User, UserRole
from src.services.email_service import EmailService

pytestmark = pytest.mark.integration


def _cfg(monkeypatch, *, host="smtp.sendgrid.net", test_recipients="", production=False):
    from src.core.config import get_settings as _real

    real = _real()

    class _C:
        # These exercise the SMTP RELAY path (a local catcher must be reported
        # as captured, never delivered). Pin the provider so the assertion does
        # not depend on the developer's EMAIL_PROVIDER: with acs the relay host
        # is irrelevant, since ACS carries the message and there is no sink.
        EMAIL_PROVIDER = "smtp"
        SMTP_HOST = host
        SMTP_PORT = 587
        SMTP_FROM_ADDRESS = "no-reply@pinacca.com"
        SMTP_USERNAME = ""
        SMTP_PASSWORD = ""
        EMAIL_TEST_MODE = bool(test_recipients)
        EMAIL_TEST_RECIPIENTS = test_recipients

        @property
        def email_test_recipients_list(self):
            return [a.strip() for a in test_recipients.split(",") if a.strip()]
        GRAPH_MAIL_ENABLED = False

        def __getattr__(self, name):
            return getattr(real, name)

        @property
        def is_production(self):
            return production

    monkeypatch.setattr("src.services.email_service.get_settings", lambda: _C())


async def _member(session, w, email: str) -> User:
    u = User(
        org_id=w.org_a.id, email=email, first_name="Digest", last_name="Reader",
        role=UserRole.SALES_REP, region_id=w.region_a1.id,
    )
    session.add(u)
    await session.flush()
    return u


@pytest.mark.asyncio
async def test_digest_uses_the_one_exit_and_is_audited(
    session, seeded_world, actor_for, captured_emails, monkeypatch
):
    """digest_service had its own SMTP stack; now it delegates. A digest is
    best-effort, so it reports status rather than raising."""
    from src.services.digest_service import DigestService

    _cfg(monkeypatch)
    w = seeded_world
    svc = DigestService(session, actor_for(w.user_rep_a1))
    status = await svc._send_email(
        to_email="rep@pinacca.com", subject="Your daily digest",
        html_body="<p>hi</p>", text_body="hi",
    )
    assert status == "sent"
    assert len(captured_emails) == 1
    assert captured_emails[0]["to"] == "rep@pinacca.com"
    # …and it left a trace, which the old implementation never did.
    rows = (
        await session.execute(
            select(AuditLog)
            .where(AuditLog.org_id == w.org_a.id)
            .where(AuditLog.action == "email.sent")
        )
    ).scalars().all()
    assert rows and rows[-1].context["purpose"] == "digest"


@pytest.mark.asyncio
async def test_digest_reports_captured_when_the_relay_is_a_local_catcher(
    session, seeded_world, actor_for, captured_emails, monkeypatch
):
    from src.services.digest_service import DigestService

    _cfg(monkeypatch, host="mailpit")
    w = seeded_world
    status = await DigestService(session, actor_for(w.user_rep_a1))._send_email(
        to_email="rep@pinacca.com", subject="s", html_body="<p>x</p>", text_body="x",
    )
    assert status == "captured_locally"


@pytest.mark.asyncio
async def test_digest_never_raises_when_email_is_unconfigured(
    session, seeded_world, actor_for, captured_emails, monkeypatch
):
    """A nightly sweep must not die because one org has no relay."""
    from src.services.digest_service import DigestService

    _cfg(monkeypatch, host="")
    w = seeded_world
    status = await DigestService(session, actor_for(w.user_rep_a1))._send_email(
        to_email="rep@pinacca.com", subject="s", html_body="<p>x</p>", text_body="x",
    )
    assert status.startswith("failed:")
    assert captured_emails == []


@pytest.mark.asyncio
async def test_test_mode_now_protects_digests_too(
    session, seeded_world, actor_for, captured_emails, monkeypatch
):
    """The whole point of consolidating: the live-data safety net used to cover
    proposals only, so a digest could still mail a real address."""
    from src.services.digest_service import DigestService

    _cfg(monkeypatch, test_recipients="skoonisetty@pinacca.com,nnarasimhaiah@pinacca.com")
    w = seeded_world
    await DigestService(session, actor_for(w.user_rep_a1))._send_email(
        to_email="real.person@customer.example", subject="Digest",
        html_body="<p>x</p>", text_body="x",
    )
    msg = captured_emails[0]
    assert "skoonisetty@pinacca.com" in msg["to"]
    assert "nnarasimhaiah@pinacca.com" in msg["to"]
    assert "real.person@customer.example" not in msg["to"]
    assert msg["subject"].startswith("[LOCAL TEST]")


@pytest.mark.asyncio
async def test_notification_email_goes_through_the_one_exit(
    session, seeded_world, actor_for, captured_emails, monkeypatch
):
    from src.models.agent_decision import Notification, NotificationChannel
    from src.services.notification_service import NotificationService

    _cfg(monkeypatch)
    w = seeded_world
    recipient = await _member(session, w, f"notify-{uuid.uuid4().hex[:6]}@pinacca.com")
    n = Notification(
        org_id=w.org_a.id, recipient_user_id=recipient.id,
        channel=NotificationChannel.EMAIL, title="A deal needs you",
        body="Two risks appeared on Northbridge.",
    )
    session.add(n)
    await session.flush()

    await NotificationService(session, actor_for(w.user_rep_a1)).dispatch_one(n)

    assert len(captured_emails) == 1
    assert captured_emails[0]["to"] == recipient.email
    rows = (
        await session.execute(
            select(AuditLog)
            .where(AuditLog.org_id == w.org_a.id)
            .where(AuditLog.action == "email.sent")
        )
    ).scalars().all()
    assert rows and rows[-1].context["purpose"] == "notification"


@pytest.mark.asyncio
async def test_configuration_test_send_targets_the_caller_only(
    session, seeded_world, actor_for, captured_emails, monkeypatch
):
    """Settings → Email Integration → "Send test email" must exercise the real
    path, and must never become a "send to anyone" gadget."""
    _cfg(monkeypatch)
    w = seeded_world
    admin = await _member(session, w, f"admin-{uuid.uuid4().hex[:6]}@pinacca.com")
    admin.role = UserRole.ORG_ADMIN
    await session.flush()

    outcome = await EmailService(session, actor_for(admin)).send(
        to_address=admin.email,
        subject="StaffMind — email configuration test",
        text_body="test",
        purpose="configuration_test",
        entity_type="organizations",
        entity_id=w.org_a.id,
    )
    assert outcome.delivered is True
    assert captured_emails[0]["to"] == admin.email
    rows = (
        await session.execute(
            select(AuditLog)
            .where(AuditLog.org_id == w.org_a.id)
            .where(AuditLog.action == "email.sent")
        )
    ).scalars().all()
    assert rows[-1].context["purpose"] == "configuration_test"
