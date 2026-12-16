"""EmailProvider — the contract every transport adapter implements.

The port (`src/notifications/email.py`) knows only this interface. Everything a
provider does differently lives behind it:

  * `max_message_bytes` — the provider's own ceiling for the WHOLE message
    (headers + body + every attachment, base64-encoded). ACS is 10 MB; SMTP
    relays vary; Graph's simple sendMail is ~4 MB. The port enforces the number
    the adapter declares; it never hard-codes one.
  * `is_permanent_error` — only the adapter can tell "the mailbox does not
    exist" (never retry) from "the service is busy" (retry). Retrying a
    permanent failure burns quota and, on some providers, reputation.
  * `configured` — whether this provider has what it needs to send. Missing
    configuration must degrade and report unhealthy, never crash at import.

No provider SDK may be imported outside this package (tests/test_email_architecture.py
fails the build if one is).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable

#: base64 inflates payloads by ~4/3. A provider's byte ceiling therefore buys
#: only ~3/4 of itself in raw attachment bytes, and headers/body take a slice
#: of that. Adapters declare the RAW budget they will accept.
BASE64_OVERHEAD = 4 / 3


@dataclass(frozen=True, slots=True)
class ProviderSendResult:
    """What a transport can honestly report back."""
    #: Provider-assigned id when it gives one, else our own Message-ID.
    message_id: str
    #: False when the message was accepted by something that will not deliver
    #: it (a local catcher, a mocked provider). The port never calls this
    #: "sent" — see SendOutcome in email_rules for the platform-wide vocabulary.
    delivered: bool = True
    #: Set when the adapter knows delivery did not really happen.
    note: str = ""


@runtime_checkable
class EmailProvider(Protocol):
    """One transport. Constructed per send — adapters must stay cheap."""

    #: Config key that selects this adapter (EMAIL_PROVIDER=<name>).
    name: str

    @property
    def configured(self) -> bool:
        """True when this provider has the credentials/settings it needs."""

    @property
    def max_message_bytes(self) -> int:
        """Total on-the-wire ceiling for one message, in bytes."""

    def is_permanent_error(self, exc: BaseException) -> bool:
        """True when retrying `exc` cannot possibly help."""

    async def send(self, message: OutboundMessage) -> ProviderSendResult:
        """Deliver one already-rendered message."""


@dataclass(frozen=True, slots=True)
class OutboundAttachment:
    """Provider-neutral attachment. `content` is raw bytes — adapters encode."""
    filename: str
    content_type: str
    content: bytes
    #: When set, the file is embedded in the body as `cid:<content_id>` rather
    #: than attached as a download.
    content_id: str | None = None

    @property
    def size_bytes(self) -> int:
        return len(self.content)


@dataclass(frozen=True, slots=True)
class OutboundMessage:
    """A rendered message, ready for any transport.

    Deliberately not an `email.message.EmailMessage`: that is an SMTP shape,
    and an SMTP shape in the port would make every other adapter unpack it.
    """
    to: tuple[str, ...]
    subject: str
    html: str | None
    text: str
    from_address: str
    from_name: str | None = None
    cc: tuple[str, ...] = ()
    bcc: tuple[str, ...] = ()
    reply_to: str | None = None
    reply_to_name: str | None = None
    attachments: tuple[OutboundAttachment, ...] = ()
    #: Extra headers (X-Original-To under the test-mode guard, etc.).
    headers: tuple[tuple[str, str], ...] = ()
    #: Mailbox to send AS, for providers that can (Graph). Ignored elsewhere.
    send_as: str | None = None

    @property
    def all_recipients(self) -> tuple[str, ...]:
        return (*self.to, *self.cc, *self.bcc)
