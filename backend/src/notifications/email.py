
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field, replace

from src.core.config import get_settings
from src.core.logging import get_logger

from .providers.base import OutboundAttachment, OutboundMessage, ProviderSendResult

log = get_logger(__name__)

_KNOWN_PROVIDERS = ("acs", "graph", "smtp", "resend")


@dataclass(frozen=True, slots=True)
class EmailAttachment:
    filename: str
    content_type: str
    content: bytes
    content_id: str | None = None


@dataclass(frozen=True, slots=True)
class SendEmailParams:
    to: list[str]
    subject: str
    html: str | None = None
    text: str = ""
    cc: list[str] = field(default_factory=list)
    bcc: list[str] = field(default_factory=list)
    attachments: list[EmailAttachment] = field(default_factory=list)
    reply_to: str | None = None
    reply_to_name: str | None = None
    from_name: str | None = None
    from_address: str | None = None
    headers: dict[str, str] = field(default_factory=dict)
    send_as: str | None = None


@dataclass(frozen=True, slots=True)
class SendResult:
    id: str
    provider: str
    delivered: bool = True
    note: str = ""
    dropped_attachments: tuple[str, ...] = ()


def _build_provider(name: str, params: SendEmailParams):
    cfg = get_settings()
    sender = params.from_address or getattr(cfg, "EMAIL_SENDER", "") or getattr(
        cfg, "SMTP_FROM_ADDRESS", ""
    )

    if name == "acs":
        from .providers.acs import AcsEmailProvider

        return AcsEmailProvider(
            connection_string=getattr(cfg, "AZURE_COMMUNICATION_CONNECTION_STRING", ""),
            sender=getattr(cfg, "EMAIL_SENDER", "") or sender,
        )
    if name == "graph":
        from .providers.graph import GraphEmailProvider

        return GraphEmailProvider(
            send_as=params.send_as or "",
            mock=bool(getattr(cfg, "GRAPH_DEV_MOCK", True)),
            configured=all((
                getattr(cfg, "GRAPH_TENANT_ID", ""),
                getattr(cfg, "GRAPH_CLIENT_ID", ""),
                getattr(cfg, "GRAPH_CLIENT_SECRET", ""),
            )),
        )
    if name == "smtp":
        from .providers.smtp import SmtpEmailProvider, SmtpTransport

        return SmtpEmailProvider(transport=SmtpTransport(
            host=getattr(cfg, "SMTP_HOST", ""),
            port=int(getattr(cfg, "SMTP_PORT", 587)),
            from_address=sender,
            username=getattr(cfg, "SMTP_USERNAME", "") or None,
            password=getattr(cfg, "SMTP_PASSWORD", "") or None,
        ))
    if name == "resend":
        from .providers.resend import ResendEmailProvider

        return ResendEmailProvider(
            api_key=getattr(cfg, "RESEND_API_KEY", ""), sender=sender,
        )
    raise ValueError(
        f"EMAIL_PROVIDER={name!r} is not a known provider. "
        f"Known: {', '.join(_KNOWN_PROVIDERS)}."
    )


def active_provider_name() -> str:
    return (getattr(get_settings(), "EMAIL_PROVIDER", "") or "smtp").strip().lower()


def _fit_attachments(
    attachments: list[EmailAttachment], budget: int, body_bytes: int,
) -> tuple[list[EmailAttachment], list[str]]:
    kept: list[EmailAttachment] = []
    dropped: list[str] = []
    used = body_bytes
    for a in attachments:
        if used + len(a.content) <= budget:
            kept.append(a)
            used += len(a.content)
        else:
            dropped.append(a.filename)
    return kept, dropped


def _dropped_notice(names: list[str]) -> tuple[str, str]:
    listed = ", ".join(names)
    text = (
        "\n\n---\nSome attachments could not be included because the message "
        f"exceeded the mail provider's size limit: {listed}. "
        "Ask the sender to share them another way."
    )
    html = (
        '<hr><p style="color:#666;font-size:13px">Some attachments could not be '
        "included because the message exceeded the mail provider's size limit: "
        f"<strong>{listed}</strong>. Ask the sender to share them another way.</p>"
    )
    return text, html


async def send_email(
    params: SendEmailParams,
    *,
    provider_name: str | None = None,
    provider=None,
) -> SendResult:
    cfg = get_settings()
    name = (provider_name or active_provider_name()).strip().lower()

    if not bool(getattr(cfg, "EMAIL_ENABLED", True)):
        log.info(
            "email.disabled_skip", provider=name, recipients=len(params.to),
            subject_len=len(params.subject),
        )
        return SendResult(
            id="disabled", provider=name, delivered=False,
            note="Email sending is disabled (EMAIL_ENABLED=false) — nothing was sent.",
        )

    adapter = provider or _build_provider(name, params)

    body_bytes = len((params.text or "").encode()) + len((params.html or "").encode())
    kept, dropped = _fit_attachments(
        list(params.attachments), adapter.max_message_bytes, body_bytes,
    )
    text, html = params.text, params.html
    if dropped:
        note_text, note_html = _dropped_notice(dropped)
        text = (text or "") + note_text
        html = (html + note_html) if html else html
        log.warning(
            "email.attachments_dropped", provider=name, dropped=len(dropped),
            kept=len(kept), limit_bytes=adapter.max_message_bytes,
        )

    message = OutboundMessage(
        to=tuple(params.to),
        cc=tuple(params.cc),
        bcc=tuple(params.bcc),
        subject=params.subject,
        html=html,
        text=text or "",
        from_address=params.from_address or getattr(cfg, "EMAIL_SENDER", "") or "",
        from_name=params.from_name,
        reply_to=params.reply_to,
        reply_to_name=params.reply_to_name,
        attachments=tuple(
            OutboundAttachment(a.filename, a.content_type, a.content, a.content_id)
            for a in kept
        ),
        headers=tuple((params.headers or {}).items()),
        send_as=params.send_as,
    )

    result = await _send_with_retries(adapter, message, name)
    log.info(
        "email.dispatched", provider=name, message_id=result.message_id,
        recipients=len(message.all_recipients), attachments=len(kept),
        attachment_bytes=sum(len(a.content) for a in kept),
        dropped=len(dropped), delivered=result.delivered,
    )
    return SendResult(
        id=result.message_id, provider=name, delivered=result.delivered,
        note=result.note, dropped_attachments=tuple(dropped),
    )


async def _send_with_retries(adapter, message: OutboundMessage, name: str) -> ProviderSendResult:
    cfg = get_settings()
    attempts = max(1, int(getattr(cfg, "EMAIL_MAX_RETRIES", 2)) + 1)
    delay = 0.5
    last: BaseException | None = None
    for attempt in range(1, attempts + 1):
        try:
            return await adapter.send(message)
        except Exception as exc:
            last = exc
            permanent = True
            try:
                permanent = bool(adapter.is_permanent_error(exc))
            except NotImplementedError:
                permanent = True
            if permanent or attempt == attempts:
                log.warning(
                    "email.send_failed", provider=name, attempt=attempt,
                    permanent=permanent, error=type(exc).__name__,
                )
                raise
            log.info(
                "email.send_retry", provider=name, attempt=attempt,
                next_delay_s=delay, error=type(exc).__name__,
            )
            await asyncio.sleep(delay)
            delay *= 2
    assert last is not None  # pragma: no cover - loop always raises or returns
    raise last


def provider_status(name: str | None = None) -> dict:
    cfg = get_settings()
    active = (name or active_provider_name()).strip().lower()
    empty = SendEmailParams(to=[], subject="")
    out: dict = {
        "provider": active,
        "enabled": bool(getattr(cfg, "EMAIL_ENABLED", True)),
        "sender": getattr(cfg, "EMAIL_SENDER", "") or getattr(cfg, "SMTP_FROM_ADDRESS", ""),
        "known_providers": list(_KNOWN_PROVIDERS),
    }
    configured: dict[str, bool] = {}
    for p in _KNOWN_PROVIDERS:
        try:
            probe = replace(empty, send_as="probe@example.com")
            configured[p] = bool(_build_provider(p, probe).configured)
        except Exception:
            configured[p] = False
    out["configured"] = configured
    out["active_configured"] = configured.get(active, False)
    return out
