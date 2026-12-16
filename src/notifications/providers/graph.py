"""Microsoft Graph — send AS the salesperson's own mailbox.

Kept as a first-class adapter rather than retired with the move to ACS,
because it does something ACS structurally cannot: ACS sends from a verified
DOMAIN sender, while Graph sends from a real user mailbox, so the message
lands in the seller's Sent Items and the customer's reply goes to the seller.
That is a product behaviour (a proposal arrives from the person selling), not
a transport detail.

Requires Mail.Send application consent in the tenant; until that lands
GRAPH_DEV_MOCK keeps it in mock mode, and this adapter reports the message as
NOT delivered rather than pretending.
"""

from __future__ import annotations

from src.core.logging import get_logger

from .base import OutboundMessage, ProviderSendResult

log = get_logger(__name__)

#: Graph's simple sendMail carries attachments inline in the JSON request and
#: rejects requests over ~4 MB; anything larger needs an upload session, which
#: this adapter does not implement. 3 MB of raw bytes is the honest budget.
MAX_MESSAGE_BYTES = 3 * 1024 * 1024

_PERMANENT_STATUS = frozenset({400, 401, 403, 404, 413, 422})


class GraphEmailProvider:
    name = "graph"

    def __init__(self, *, send_as: str, mock: bool = True, configured: bool = False) -> None:
        self._send_as = (send_as or "").strip()
        self._mock = mock
        self._credentials_present = configured

    @property
    def configured(self) -> bool:
        return bool(self._credentials_present and self._send_as)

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
        blob = str(exc).lower()
        return "invalid recipient" in blob or "mailbox not found" in blob

    async def send(self, message: OutboundMessage) -> ProviderSendResult:
        from src.integrations import graph as graph_integ

        await graph_integ.send_mail(
            send_as=message.send_as or self._send_as,
            to_addresses=list(message.to),
            subject=message.subject,
            text_body=message.text,
            html_body=message.html,
            reply_to=message.reply_to,
            attachments=[
                graph_integ.GraphAttachment(
                    filename=a.filename,
                    content=a.content,
                    content_type=a.content_type,
                )
                for a in message.attachments
            ],
            headers={k: v for k, v in message.headers} or None,
        )
        if self._mock:
            return ProviderSendResult(
                message_id="graph-mock",
                delivered=False,
                note=(
                    "Graph is in mock mode (GRAPH_DEV_MOCK=true) — the message "
                    "was NOT sent. Set it false once Mail.Send consent is in place."
                ),
            )
        return ProviderSendResult(message_id="graph-accepted", delivered=True)
