"""SMTP TLS negotiation — secure by default, works with a local sink.

Rewired 2026-08-06 onto `notifications/providers/smtp.py`: the rule did not
change, only its home. The old `integrations/smtp_email.py` was deleted when
outbound email moved behind the port, and a security floor without a test is
how it comes back.

Found live (2026-07-26): every send raised "STARTTLS extension not supported
by server" against a local mail sink, because `send_email` called
`starttls()` unconditionally. Real relays advertise STARTTLS; dev sinks
(mailpit/MailHog) do not.

The rule (secure without being unusable):
  * server advertises STARTTLS → always upgrade, then send;
  * no STARTTLS **and credentials are configured** → REFUSE. Never put a
    username/password on a cleartext connection;
  * no STARTTLS and no credentials → proceed (an unauthenticated local sink).
"""

from __future__ import annotations

import pytest

from src.core.exceptions import DegradedMode


class _FakeSMTP:
    """Minimal smtplib.SMTP stand-in recording what the sender did."""

    def __init__(self, advertises_starttls: bool):
        self._advertises = advertises_starttls
        self.starttls_called = False
        self.login_called = False
        self.sent = None

    # context-manager protocol
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def has_extn(self, name: str) -> bool:
        return name.lower() == "starttls" and self._advertises

    def ehlo(self):
        return (250, b"ok")

    def starttls(self):
        if not self._advertises:
            raise RuntimeError("STARTTLS extension not supported by server.")
        self.starttls_called = True

    def login(self, user, password):
        self.login_called = True

    def send_message(self, msg):
        self.sent = msg
        return {}


def _provider(monkeypatch, fake, *, username="", password=""):
    """Build the SMTP adapter with smtplib.SMTP replaced by the fake."""
    import smtplib

    from src.notifications.providers.smtp import SmtpEmailProvider, SmtpTransport

    monkeypatch.setattr(smtplib, "SMTP", lambda host, port, timeout=15: fake)
    return SmtpEmailProvider(transport=SmtpTransport(
        host="mailpit", port=1025, from_address="no-reply@pinacca.com",
        username=username or None, password=password or None,
    ))


def _message():
    from src.notifications.providers.base import OutboundMessage

    return OutboundMessage(
        to=("a@b.test",), subject="s", html=None, text="hello",
        from_address="no-reply@pinacca.com",
    )


def _send(provider):
    import asyncio

    return asyncio.run(provider.send(_message()))


def test_upgrades_to_tls_when_the_server_advertises_it(monkeypatch):
    fake = _FakeSMTP(advertises_starttls=True)
    result = _send(_provider(monkeypatch, fake, username="u", password="p"))
    assert fake.starttls_called is True
    assert fake.login_called is True
    assert result.delivered is True


def test_sends_to_an_unauthenticated_sink_without_starttls(monkeypatch):
    """The dev-inbox case: no TLS offered, no credentials to leak."""
    fake = _FakeSMTP(advertises_starttls=False)
    result = _send(_provider(monkeypatch, fake))
    assert fake.starttls_called is False
    assert result.delivered is True
    assert fake.sent is not None


def test_refuses_to_send_credentials_over_cleartext(monkeypatch):
    """Security floor: never log in on a connection that can't be upgraded."""
    fake = _FakeSMTP(advertises_starttls=False)
    provider = _provider(monkeypatch, fake, username="u", password="p")
    with pytest.raises(DegradedMode) as err:
        _send(provider)
    assert "tls" in str(err.value).lower()
    assert fake.login_called is False
    assert fake.sent is None
