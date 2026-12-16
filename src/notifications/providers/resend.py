"""Resend — stub.

Deliberately unimplemented: it exists so that switching to Resend is one file
plus one registry entry, and so nobody has to guess the shape of that file.

To implement: add the `resend` SDK (or call its REST API with the shared
httpx client), fill in `send`, and declare Resend's own limits here — a 40 MB
message cap and 429-style rate limiting are ITS quirks and must not leak into
the port. Then add `"resend": _build_resend` to the registry in email.py.
"""

from __future__ import annotations

from .base import OutboundMessage, ProviderSendResult

MAX_MESSAGE_BYTES = 30 * 1024 * 1024


class ResendEmailProvider:
    name = "resend"

    def __init__(self, *, api_key: str = "", sender: str = "") -> None:
        self._api_key = api_key
        self._sender = sender

    @property
    def configured(self) -> bool:
        return False

    @property
    def max_message_bytes(self) -> int:
        return MAX_MESSAGE_BYTES

    def is_permanent_error(self, exc: BaseException) -> bool:  # pragma: no cover
        raise NotImplementedError(
            "The Resend adapter is a stub — implement is_permanent_error() "
            "with Resend's own status codes before enabling EMAIL_PROVIDER=resend."
        )

    async def send(self, message: OutboundMessage) -> ProviderSendResult:
        raise NotImplementedError(
            "EMAIL_PROVIDER=resend is not implemented. Implement "
            "src/notifications/providers/resend.py (send + is_permanent_error "
            "+ max_message_bytes) and register it in email.py; no calling code "
            "changes."
        )
