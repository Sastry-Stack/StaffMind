
from __future__ import annotations

import re

from src.core.logging import get_logger

from .base import OutboundMessage, ProviderSendResult

log = get_logger(__name__)

MAX_MESSAGE_BYTES = 7 * 1024 * 1024

_PERMANENT_STATUS = frozenset({400, 401, 403, 404, 413, 422})

_PERMANENT_PATTERNS = (
    "invalidrecipient", "invalid recipient",
    "senderNotVerified".lower(), "sender not verified",
    "domainnotverified", "domain not verified",
    "messagesizelimit", "message size",
    "invalidemailaddress", "invalid email address",
)


class AcsEmailProvider:

    name = "acs"

    def __init__(self, *, connection_string: str, sender: str, poll: bool = False) -> None:
        self._connection_string = (connection_string or "").strip()
        self._sender = (sender or "").strip()
        self._poll = poll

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
        return await asyncio.to_thread(self._send_sync, payload)

    def _to_acs_payload(self, m: OutboundMessage) -> dict:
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
                    **({"contentId": a.content_id} if a.content_id else {}),
                }
                for a in m.attachments
            ]
        if m.headers:
            payload["headers"] = {k: v for k, v in m.headers}
        return payload

    def _send_sync(self, payload: dict) -> ProviderSendResult:
        import uuid

        from azure.communication.email import EmailClient

        operation_id = str(uuid.uuid4())
        client = EmailClient.from_connection_string(self._connection_string)
        poller = client.begin_send(payload, operation_id=operation_id)
        if not self._poll:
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
    m = re.match(r"^([^@])[^@]*(@.+)$", address or "")
    return f"{m.group(1)}***{m.group(2)}" if m else "***"
