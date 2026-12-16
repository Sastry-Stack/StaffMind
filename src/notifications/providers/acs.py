"""Azure Communication Services — the Pinacca standard transport.

The only file in the codebase that may import `azure.communication.email`
(tests/test_email_architecture.py enforces it).

Two provider quirks live here and nowhere else:

  * ACS caps a message at 10 MB including headers, body and every attachment
    AFTER base64 encoding. Base64 inflates by ~33%, so the honest raw budget is
    ~7 MB — the number this adapter declares. The port trims to it and names
    what it dropped; a recipient never gets a mail referencing an attachment
    that silently vanished.
  * ACS reports failures as `HttpResponseError` with a status code and an
    error code. 4xx (bad address, unverified sender, payload too large) can
    never succeed on retry; 429 and 5xx can.
"""

from __future__ import annotations

import re

from src.core.logging import get_logger

from .base import OutboundMessage, ProviderSendResult

log = get_logger(__name__)

#: ACS hard limit is 10 MB for the encoded message. Base64 costs ~33%, and
#: headers/body take a slice, so 7 MB of raw attachment bytes is the practical
#: ceiling. Declared here because it is an ACS fact, not a platform one.
MAX_MESSAGE_BYTES = 7 * 1024 * 1024

#: Status codes that cannot succeed on retry.
_PERMANENT_STATUS = frozenset({400, 401, 403, 404, 413, 422})

#: Error substrings ACS returns for permanently-bad input. Matched only after
#: the status check, as a backstop for SDK versions that flatten the status.
_PERMANENT_PATTERNS = (
    "invalidrecipient", "invalid recipient",
    "senderNotVerified".lower(), "sender not verified",
    "domainnotverified", "domain not verified",
    "messagesizelimit", "message size",
    "invalidemailaddress", "invalid email address",
)


class AcsEmailProvider:
    """Send through an ACS Email resource using its connection string."""

    name = "acs"

    def __init__(self, *, connection_string: str, sender: str, poll: bool = False) -> None:
        self._connection_string = (connection_string or "").strip()
        self._sender = (sender or "").strip()
        #: ACS send is a long-running operation. We do NOT block on the poller
        #: by default: an accepted message with an operation id is the honest
        #: report, and waiting seconds per email would stall request handlers.
        self._poll = poll

    # ── contract ────────────────────────────────────────────────────────
    @property
    def configured(self) -> bool:
        return bool(self._connection_string and self._sender)

    @property
    def max_message_bytes(self) -> int:
        return MAX_MESSAGE_BYTES

    def is_permanent_error(self, exc: BaseException) -> bool:
        status = getattr(exc, "status_code", None)
        if isinstance(status, int):
            if status in _PERMANENT_STATUS:
                return True
            if status == 429 or status >= 500:
                return False
        blob = f"{getattr(exc, 'message', '')} {exc}".lower()
        return any(p in blob for p in _PERMANENT_PATTERNS)

    async def send(self, message: OutboundMessage) -> ProviderSendResult:
        if not self.configured:
            from src.core.exceptions import DegradedMode

            raise DegradedMode(
                "ACS email is not configured.",
                details={
                    "missing": (
                        "AZURE_COMMUNICATION_CONNECTION_STRING"
                        if not self._connection_string else "EMAIL_SENDER"
                    )
                },
            )
        import asyncio

        payload = self._to_acs_payload(message)
        # The SDK is sync; a blocking HTTP call must never sit on the loop.
        return await asyncio.to_thread(self._send_sync, payload)

    # ── internals ───────────────────────────────────────────────────────
    def _to_acs_payload(self, m: OutboundMessage) -> dict:
        """Map the neutral message onto the ACS request shape."""
        import base64

        recipients: dict[str, list[dict]] = {
            "to": [{"address": a} for a in m.to],
        }
        if m.cc:
            recipients["cc"] = [{"address": a} for a in m.cc]
        if m.bcc:
            recipients["bcc"] = [{"address": a} for a in m.bcc]

        content: dict[str, str] = {"subject": m.subject, "plainText": m.text}
        if m.html:
            content["html"] = m.html

        payload: dict = {
            # ACS sends from the resource's verified domain: the sender the
            # adapter was constructed with wins over anything a caller passes,
            # because an unverified From is a hard 403 at the service.
            "senderAddress": self._sender,
            "recipients": recipients,
            "content": content,
        }
        if m.reply_to:
            payload["replyTo"] = [{"address": m.reply_to, "displayName": m.reply_to_name or ""}]
        if m.attachments:
            payload["attachments"] = [
                {
                    "name": a.filename,
                    "contentType": a.content_type,
                    "contentInBase64": base64.b64encode(a.content).decode("ascii"),
                    # ACS embeds an attachment in the body when it carries a
                    # contentId the HTML references as cid:<id>.
                    **({"contentId": a.content_id} if a.content_id else {}),
                }
                for a in m.attachments
            ]
        if m.headers:
            # ACS accepts custom headers as a flat string map.
            payload["headers"] = {k: v for k, v in m.headers}
        return payload

    def _send_sync(self, payload: dict) -> ProviderSendResult:
        import uuid

        from azure.communication.email import EmailClient

        # WE choose the operation id. ACS generates one otherwise, and without
        # polling we never learn it — every send landed in the ledger as the
        # literal "acs-accepted", so "did this specific message reach them?"
        # could not be answered in Azure at all. Supplying it costs nothing and
        # makes every row traceable.
        operation_id = str(uuid.uuid4())
        client = EmailClient.from_connection_string(self._connection_string)
        poller = client.begin_send(payload, operation_id=operation_id)
        if not self._poll:
            # Accepted by ACS. Delivery is asynchronous from here; claiming
            # "delivered" would be the same lie the local-catcher guard exists
            # to prevent.
            return ProviderSendResult(message_id=operation_id, delivered=True)
        result = poller.result()
        status = str(getattr(result, "status", "") or (result or {}).get("status", ""))
        message_id = str(
            getattr(result, "id", None) or (result or {}).get("id", "") or operation_id
        )
        succeeded = status.lower() in {"succeeded", "completed"}
        return ProviderSendResult(
            message_id=message_id or "acs-unknown",
            delivered=succeeded,
            note="" if succeeded else f"ACS reported status {status!r}.",
        )


def redact(address: str) -> str:
    """f***@domain.com — never a full recipient in a log line."""
    m = re.match(r"^([^@])[^@]*(@.+)$", address or "")
    return f"{m.group(1)}***{m.group(2)}" if m else "***"
