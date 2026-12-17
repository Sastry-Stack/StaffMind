
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable

BASE64_OVERHEAD = 4 / 3


@dataclass(frozen=True, slots=True)
class ProviderSendResult:
    message_id: str
    delivered: bool = True
    note: str = ""


@runtime_checkable
class EmailProvider(Protocol):

    name: str

    @property
    def configured(self) -> bool:
        pass

    @property
    def max_message_bytes(self) -> int:
        pass

    def is_permanent_error(self, exc: BaseException) -> bool:
        pass

    async def send(self, message: OutboundMessage) -> ProviderSendResult:
        pass


@dataclass(frozen=True, slots=True)
class OutboundAttachment:
    filename: str
    content_type: str
    content: bytes
    content_id: str | None = None

    @property
    def size_bytes(self) -> int:
        return len(self.content)


@dataclass(frozen=True, slots=True)
class OutboundMessage:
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
    headers: tuple[tuple[str, str], ...] = ()
    send_as: str | None = None

    @property
    def all_recipients(self) -> tuple[str, ...]:
        return (*self.to, *self.cc, *self.bcc)
