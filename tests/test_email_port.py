"""The email port — transport-neutral behaviour, with the SDK mocked.

Nothing here touches a network. Every test drives a fake adapter, because the
point of the port is that its guarantees hold for ANY provider: the disabled
switch, the size budget, retry classification and redaction are inherited by
every adapter rather than reimplemented in each.
"""

from __future__ import annotations

import pytest

from src.notifications.email import (
    EmailAttachment,
    SendEmailParams,
    _fit_attachments,
    provider_status,
    send_email,
)
from src.notifications.providers.base import OutboundMessage, ProviderSendResult


class FakeProvider:
    """Stands in for any adapter. Records what the port handed down."""

    name = "fake"

    def __init__(self, *, limit=10_000, fail_times=0, permanent=False):
        self.limit = limit
        self.fail_times = fail_times
        self.permanent = permanent
        self.calls: list[OutboundMessage] = []

    @property
    def configured(self) -> bool:
        return True

    @property
    def max_message_bytes(self) -> int:
        return self.limit

    def is_permanent_error(self, exc: BaseException) -> bool:
        return self.permanent

    async def send(self, message: OutboundMessage) -> ProviderSendResult:
        self.calls.append(message)
        if self.fail_times > 0:
            self.fail_times -= 1
            raise RuntimeError("boom")
        return ProviderSendResult(message_id="fake-1")


def _params(**kw):
    base = dict(to=["rep@example.com"], subject="Subject", text="Body")
    base.update(kw)
    return SendEmailParams(**base)


@pytest.mark.asyncio
async def test_port_routes_to_the_selected_adapter():
    fake = FakeProvider()
    result = await send_email(_params(), provider="ignored", provider_name="fake") if False else \
        await send_email(_params(), provider_name="fake", provider=fake)
    assert result.id == "fake-1"
    assert fake.calls[0].to == ("rep@example.com",)


@pytest.mark.asyncio
async def test_disabled_email_sends_nothing_and_does_not_raise(monkeypatch):
    """A config flag must silence email, not explode inside a business flow."""
    from src.core import config as config_mod

    cfg = config_mod.get_settings()
    monkeypatch.setattr(cfg, "EMAIL_ENABLED", False, raising=False)
    fake = FakeProvider()
    result = await send_email(_params(), provider_name="fake", provider=fake)
    assert result.delivered is False
    assert "disabled" in result.note.lower()
    assert fake.calls == []


@pytest.mark.asyncio
async def test_transient_failure_is_retried_then_succeeds(monkeypatch):
    monkeypatch.setattr("asyncio.sleep", _no_sleep)
    fake = FakeProvider(fail_times=2, permanent=False)
    result = await send_email(_params(), provider_name="fake", provider=fake)
    assert result.id == "fake-1"
    assert len(fake.calls) == 3  # two failures + the success


@pytest.mark.asyncio
async def test_permanent_failure_is_never_retried(monkeypatch):
    """A rejected address cannot become valid inside a backoff window."""
    monkeypatch.setattr("asyncio.sleep", _no_sleep)
    fake = FakeProvider(fail_times=5, permanent=True)
    with pytest.raises(RuntimeError):
        await send_email(_params(), provider_name="fake", provider=fake)
    assert len(fake.calls) == 1


@pytest.mark.asyncio
async def test_oversized_attachments_are_dropped_and_named_in_the_body():
    """Never silently: a recipient must not get a mail referencing a file that
    is not there."""
    fake = FakeProvider(limit=1_000)
    params = _params(
        html="<p>hi</p>",
        attachments=[
            EmailAttachment("small.pdf", "application/pdf", b"x" * 100),
            EmailAttachment("huge.pdf", "application/pdf", b"x" * 5_000),
        ],
    )
    result = await send_email(params, provider_name="fake", provider=fake)

    assert result.dropped_attachments == ("huge.pdf",)
    sent = fake.calls[0]
    assert [a.filename for a in sent.attachments] == ["small.pdf"]
    assert "huge.pdf" in sent.text
    assert "huge.pdf" in (sent.html or "")


def test_budget_is_on_the_whole_message_not_per_file():
    """Providers cap the encoded message, so the body counts against it."""
    kept, dropped = _fit_attachments(
        [EmailAttachment("a", "application/pdf", b"x" * 60)],
        budget=100,
        body_bytes=50,
    )
    assert kept == [] and dropped == ["a"]


def test_provider_status_reports_configuration_never_the_secret():
    status = provider_status()
    blob = repr(status)
    assert set(status["configured"]) == {"acs", "graph", "smtp", "resend"}
    assert "accesskey" not in blob.lower()
    assert "endpoint=" not in blob.lower()


def test_resend_is_an_honest_stub():
    from src.notifications.providers.resend import ResendEmailProvider

    p = ResendEmailProvider()
    assert p.configured is False
    with pytest.raises(NotImplementedError):
        p.is_permanent_error(RuntimeError())


def test_acs_classifies_permanent_vs_transient():
    from src.notifications.providers.acs import AcsEmailProvider

    p = AcsEmailProvider(connection_string="endpoint=x;accesskey=y", sender="a@b.com")

    class AcsError(Exception):
        def __init__(self, status):
            self.status_code = status

    assert p.is_permanent_error(AcsError(400)) is True    # bad request
    assert p.is_permanent_error(AcsError(413)) is True    # payload too large
    assert p.is_permanent_error(AcsError(429)) is False   # throttled — retry
    assert p.is_permanent_error(AcsError(503)) is False   # service busy — retry
    assert p.is_permanent_error(Exception("SenderNotVerified")) is True


def test_acs_declares_a_budget_under_its_own_10mb_ceiling():
    """base64 inflates ~33%, so the raw budget must be ~7MB, not 10."""
    from src.notifications.providers.acs import MAX_MESSAGE_BYTES

    assert MAX_MESSAGE_BYTES == 7 * 1024 * 1024
    assert MAX_MESSAGE_BYTES * 4 / 3 < 10 * 1024 * 1024


async def _no_sleep(_seconds):
    return None
