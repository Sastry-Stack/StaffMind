"""SMTP — for on-prem or customer-mandated relays only.

NOT the default, and on a clock. Microsoft is retiring Basic authentication for
Exchange Online SMTP AUTH client submission: unchanged through December 2026,
disabled by default for existing tenants at the end of December 2026, with
final removal to be announced in H2 2027. Username/password against
smtp.office365.com:587 therefore has a hard expiry — if this adapter outlives
that date against Exchange Online it MUST be moved to OAuth, not Basic auth.

Unlike the Resend stub this adapter is fully implemented, because it is live
today: dev runs against a local Mailpit catcher, and orgs may configure their
own relay (host/user/password, encrypted at rest) in Settings → Email
Integration. That per-org credential path is the one documented deviation from
"secrets live only in the environment" — it predates this port and removing it
would break every org already using its own relay.
"""

from __future__ import annotations

from dataclasses import dataclass
from email.message import EmailMessage

from src.core.logging import get_logger

from .base import OutboundMessage, ProviderSendResult

log = get_logger(__name__)

#: Most relays cap around 25 MB encoded; 18 MB of raw bytes is a safe budget
#: and still well above anything this product attaches.
MAX_MESSAGE_BYTES = 18 * 1024 * 1024

#: SMTP status codes in the 5xx range are permanent by definition (RFC 5321);
#: 4xx are explicitly "try again later".
_PERMANENT_SMTP_PREFIX = "5"


@dataclass(frozen=True, slots=True)
class SmtpTransport:
    """Where this message goes. Resolved by the caller (per-org or env)."""
    host: str
    port: int
    from_address: str
    username: str | None = None
    password: str | None = None
    use_starttls: bool = True


class SmtpEmailProvider:
    name = "smtp"

    def __init__(self, *, transport: SmtpTransport) -> None:
        self._t = transport

    @property
    def configured(self) -> bool:
        return bool(self._t.host and self._t.from_address)

    @property
    def max_message_bytes(self) -> int:
        return MAX_MESSAGE_BYTES

    def is_permanent_error(self, exc: BaseException) -> bool:
        import smtplib

        if isinstance(exc, smtplib.SMTPRecipientsRefused | smtplib.SMTPSenderRefused):
            return True
        code = getattr(exc, "smtp_code", None)
        if isinstance(code, int):
            return str(code).startswith(_PERMANENT_SMTP_PREFIX)
        if isinstance(exc, smtplib.SMTPAuthenticationError):
            # Bad credentials will not fix themselves inside a retry window.
            return True
        return False

    async def send(self, message: OutboundMessage) -> ProviderSendResult:
        import asyncio

        msg = self.build_mime(message, self._t)
        await asyncio.to_thread(self._send_sync, msg)
        return ProviderSendResult(message_id=str(msg["Message-ID"]), delivered=True)

    # ── internals ───────────────────────────────────────────────────────
    @staticmethod
    def build_mime(m: OutboundMessage, t: SmtpTransport) -> EmailMessage:
        """Delegates to the platform's ONE MIME builder.

        `email_rules.build_message` already owns From/Reply-To/multipart and is
        unit-tested; a second builder here would be exactly the parallel
        implementation this port exists to prevent.
        """
        from src.services.email_rules import Attachment, EmailChannel, build_message, is_dev_sink

        channel = EmailChannel(
            kind="smtp", send_as=None, host=t.host, port=t.port,
            from_address=t.from_address or m.from_address,
            username=t.username, password=t.password,
            use_starttls=t.use_starttls, source="port",
            is_sink=is_dev_sink(t.host),
        )
        msg = build_message(
            channel=channel,
            to_address=list(m.to),
            subject=m.subject,
            text_body=m.text,
            html_body=m.html,
            reply_to=m.reply_to,
            reply_to_name=m.reply_to_name,
            attachments=[
                Attachment(
                    filename=a.filename,
                    content=a.content,
                    maintype=(a.content_type.partition("/")[0] or "application"),
                    subtype=(a.content_type.partition("/")[2] or "octet-stream"),
                    content_id=a.content_id,
                )
                for a in m.attachments
            ],
            from_name=m.from_name,
        )
        for k, v in m.headers:
            if k not in msg:
                msg[k] = v
        return msg

    def _send_sync(self, msg: EmailMessage) -> None:
        import smtplib

        from src.core.exceptions import DegradedMode

        t = self._t
        with smtplib.SMTP(t.host, t.port, timeout=15) as s:
            s.ehlo()
            if t.use_starttls and s.has_extn("starttls"):
                s.starttls()
                s.ehlo()
            elif t.username or t.password:
                # Credentials must never cross a cleartext connection.
                raise DegradedMode(
                    "Refusing to send: the mail server does not offer TLS and "
                    "credentials are configured.",
                    details={"host": t.host, "port": t.port},
                )
            if t.username and t.password:
                s.login(t.username, t.password)
            per_recipient = s.send_message(msg)
            if per_recipient:
                raise DegradedMode(
                    "SMTP partial failure.",
                    details={"per_recipient": str(per_recipient)},
                )
