
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from email.message import EmailMessage
from email.utils import formataddr, make_msgid

from src.notifications.templates import BRAND_NAME

_SINK_HOSTS = frozenset({
    "mailpit", "mailhog", "localhost", "127.0.0.1", "::1",
    "host.docker.internal", "smtp4dev", "maildev", "papercut",
})


def is_dev_sink(host: str | None) -> bool:
    h = (host or "").strip().lower()
    if not h:
        return False
    if h in _SINK_HOSTS:
        return True
    return h.endswith(".local") or h.endswith(".localhost")


@dataclass(frozen=True, slots=True)
class EmailChannel:
    kind: str
    send_as: str | None
    host: str
    port: int
    from_address: str
    username: str | None
    password: str | None
    use_starttls: bool
    source: str
    is_sink: bool

    @property
    def configured(self) -> bool:
        if self.kind == "graph":
            return bool(self.send_as)
        return bool(self.host and self.from_address)


class EmailNotConfigured(Exception):
    pass


def resolve_channel(
    *,
    org_cfg: dict | None,
    env_host: str | None,
    env_port: int | None,
    env_from: str | None,
    env_username: str | None = None,
    env_password: str | None = None,
    decrypt: object = None,
    graph_enabled: bool = False,
    graph_configured: bool = False,
    send_as: str | None = None,
) -> EmailChannel:
    if graph_enabled and graph_configured and (send_as or "").strip():
        return EmailChannel(
            kind="graph", send_as=send_as.strip(), host="graph.microsoft.com",
            port=443, from_address=send_as.strip(), username=None,
            password=None, use_starttls=True, source="graph", is_sink=False,
        )

    cfg = org_cfg or {}
    org_from = (cfg.get("from_address") or "").strip()
    org_host = (cfg.get("smtp_host") or "").strip()

    if org_from:
        password = None
        enc = cfg.get("smtp_password_encrypted") or ""
        if enc and callable(decrypt):
            try:
                password = decrypt(enc)  # type: ignore[operator]
            except Exception:
                password = None
        return EmailChannel(
            kind="smtp",
            send_as=None,
            host=org_host,
            port=int(cfg.get("smtp_port") or 587),
            from_address=org_from,
            username=(cfg.get("smtp_username") or None),
            password=password,
            use_starttls=bool(cfg.get("smtp_use_starttls", True)),
            source="org",
            is_sink=is_dev_sink(org_host),
        )

    return EmailChannel(
        kind="smtp",
        send_as=None,
        host=(env_host or "").strip(),
        port=int(env_port or 587),
        from_address=(env_from or "").strip(),
        username=env_username or None,
        password=env_password or None,
        use_starttls=True,
        source="env",
        is_sink=is_dev_sink(env_host),
    )


@dataclass(frozen=True, slots=True)
class Attachment:
    filename: str
    content: bytes
    maintype: str = "application"
    subtype: str = "pdf"
    content_id: str | None = None


def build_message(
    *,
    channel: EmailChannel,
    to_address: str | list[str],
    subject: str,
    text_body: str,
    html_body: str | None = None,
    reply_to: str | None = None,
    reply_to_name: str | None = None,
    attachments: list[Attachment] | None = None,
    from_name: str | None = None,
) -> EmailMessage:
    msg = EmailMessage()
    msg["Message-ID"] = make_msgid()
    msg["Subject"] = subject
    msg["From"] = (
        formataddr((from_name, channel.from_address)) if from_name
        else channel.from_address
    )
    msg["To"] = (
        ", ".join(to_address) if isinstance(to_address, list) else to_address
    )
    if reply_to:
        msg["Reply-To"] = (
            formataddr((reply_to_name, reply_to)) if reply_to_name else reply_to
        )
    msg.set_content(text_body)
    if html_body:
        msg.add_alternative(html_body, subtype="html")
    for att in attachments or []:
        extra = {"cid": f"<{att.content_id}>"} if att.content_id else {}
        msg.add_attachment(
            att.content,
            maintype=att.maintype,
            subtype=att.subtype,
            filename=att.filename,
            disposition="inline" if att.content_id else "attachment",
            **extra,
        )
    return msg


@dataclass(frozen=True, slots=True)
class ProposalBodies:
    text: str
    html: str


def _money(amount: Decimal | float | int | None, currency: str) -> str:
    if amount is None:
        return "—"
    return f"{currency} {Decimal(str(amount)):,.2f}"


_ICONS = {
    "Proposal": "&#128196;",
    "Prepared for": "&#127970;",
    "Value": "&#128178;",
    "Valid until": "&#128197;",
    "Attachment": "&#128206;",
}
_ICON_DEFAULT = "&#8226;"

def proposal_bodies(
    *,
    body_markdown: str,
    account_name: str,
    quote_number: str,
    quote_version: int,
    amount: Decimal | float | int | None,
    currency: str,
    validity_until: date | None,
    sender_name: str | None,
    attachment_name: str | None,
    attachment_bytes: int | None = None,
) -> ProposalBodies:
    summary_rows = [
        ("Proposal", f"{quote_number} (v{quote_version})"),
        ("Prepared for", account_name),
        ("Value", _money(amount, currency)),
    ]
    if validity_until is not None:
        from src.services.quote_pdf import fmt_date

        summary_rows.append(("Valid until", fmt_date(validity_until)))

    text_lines = [body_markdown.strip(), "", "---"]
    text_lines += [f"{label}: {value}" for label, value in summary_rows]
    if attachment_name:
        text_lines += ["", f"Attachment: {attachment_name}"]
    if sender_name:
        text_lines += ["", sender_name]

    def esc(s: str) -> str:
        return (
            s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        )

    paragraphs = "".join(
        f"<p style=\"margin:0 0 12px\">{esc(p)}</p>"
        for p in body_markdown.strip().split("\n\n") if p.strip()
    )
    def _kb(size: int | None) -> str:
        if not size:
            return ""
        if size < 1024:
            return f"{size} B"
        if size < 1024 * 1024:
            return f"{round(size / 1024)} KB"
        return f"{size / (1024 * 1024):.1f} MB"

    _lbl = ("padding:5px 10px 5px 0;color:#4B5563;line-height:20px;"
            "mso-line-height-rule:exactly;white-space:nowrap;vertical-align:top")
    _sep = ("padding:5px 10px 5px 0;color:#9CA3AF;line-height:20px;"
            "mso-line-height-rule:exactly;vertical-align:top")
    _val = ("padding:5px 0;color:#111827;font-weight:600;line-height:20px;"
            "mso-line-height-rule:exactly;vertical-align:top")
    _rule = ('<table role="presentation" width="100%" cellpadding="0" '
             'cellspacing="0" border="0"><tr><td style="border-top:1px solid '
             '#E5E7EB;font-size:0;line-height:0">&nbsp;</td></tr></table>')

    rows = "".join(
        f'<tr><td style="{_lbl}">{_ICONS.get(label, _ICON_DEFAULT)}&nbsp;&nbsp;'
        f"{esc(label)}</td>"
        f'<td style="{_sep}">:</td>'
        f'<td style="{_val}">{esc(str(value))}</td></tr>'
        for label, value in summary_rows
    )

    attachment_html = ""
    if attachment_name:
        size = _kb(attachment_bytes)
        attachment_html = (
            f"{_rule}"
            '<table role="presentation" cellpadding="0" cellspacing="0" '
            'border="0" style="margin:14px 0"><tr>'
            f'<td style="{_lbl}">{_ICONS["Attachment"]}&nbsp;&nbsp;Attachment</td>'
            '<td style="padding:5px 0">'
            '<table role="presentation" cellpadding="0" cellspacing="0" '
            'border="0" style="border:1px solid #E5E7EB;border-radius:6px;'
            'background:#F9FAFB"><tr>'
            '<td style="padding:8px 12px;font-size:13px;color:#111827">'
            f"{esc(attachment_name)}"
            + (f'<span style="color:#6B7280">&nbsp;&nbsp;({size})</span>'
               if size else "")
            + "</td></tr></table></td></tr></table>"
        )

    html = (
        '<div style="font-family:Segoe UI,Helvetica,Arial,sans-serif;'
        'font-size:14px;line-height:1.55;color:#1F2937;max-width:640px">'
        f"{paragraphs}"
        f"{_rule}"
        '<table role="presentation" cellpadding="0" cellspacing="0" border="0"'
        ' style="border-collapse:collapse;margin:14px 0;font-size:14px">'
        f"{rows}</table>"
        f"{attachment_html}"
        f"{_rule}"
        '<p style="margin:16px 0 0">Please review the attached proposal. '
        "We look forward to your feedback.</p>"
        + (
            '<p style="margin:18px 0 0">Best regards,<br>'
            f'<strong>{esc(sender_name)}</strong><br>'
            '<span style="color:#6B7280">' + BRAND_NAME + ' Team</span></p>'
            if sender_name else
            '<p style="margin:18px 0 0;color:#6B7280">' + BRAND_NAME + ' Team</p>'
        )
        + "</div>"
    )

    return ProposalBodies(text="\n".join(text_lines), html=html)


class TestModeMisconfigured(Exception):
    pass


@dataclass(frozen=True, slots=True)
class TestModeResult:
    to_addresses: list[str]
    subject: str
    intended_to: str
    note: str
    active: bool


LOCAL_TEST_PREFIX = "[LOCAL TEST]"


def apply_test_mode(
    *,
    to_address: str,
    subject: str,
    test_mode: bool,
    test_recipients: list[str] | None = None,
) -> TestModeResult:
    if not test_mode:
        return TestModeResult(
            to_addresses=[to_address], subject=subject,
            intended_to=to_address, note="", active=False,
        )

    approved = [a.strip() for a in (test_recipients or []) if a and a.strip()]
    if not approved:
        raise TestModeMisconfigured(
            "EMAIL_TEST_MODE is on but EMAIL_TEST_RECIPIENTS is empty — "
            "refusing to send. Test mode never falls back to the real "
            "recipient; set the approved test mailboxes or turn test mode off."
        )

    return TestModeResult(
        to_addresses=approved,
        subject=f"{LOCAL_TEST_PREFIX} {subject}",
        intended_to=to_address,
        note=(
            f"EMAIL_TEST_MODE is on: delivered only to {', '.join(approved)}. "
            f"The intended recipient ({to_address}) was NOT emailed."
        ),
        active=True,
    )


def test_mode_banner(result: TestModeResult) -> tuple[str, str]:
    if not result.active:
        return "", ""
    detail = result.intended_to
    text = (
        "*** LOCAL TEST ENVIRONMENT — this message was NOT sent to the real "
        "recipients ***\n"
        f"Intended for: {detail}\n"
        + ("-" * 68) + "\n\n"
    )
    html = (
        '<div style="background:#FFF4E5;border:1px solid #F0B37E;'
        'border-radius:6px;padding:10px 12px;margin:0 0 16px;'
        'font:13px/1.45 Segoe UI,Helvetica,Arial,sans-serif;color:#7a4b00">'
        "<strong>LOCAL TEST ENVIRONMENT</strong> — this message was not sent to "
        f"the real recipients.<br>Intended for: {detail}"
        "</div>"
    )
    return text, html


@dataclass(frozen=True, slots=True)
class SendOutcome:
    delivered: bool
    channel_source: str
    message_id: str
    to_address: str
    note: str = ""
    audit_action: str = "email.sent"
    extra: dict = field(default_factory=dict)


def inject_banner_html(html: str, banner_html: str) -> str:
    if not banner_html:
        return html
    if not html:
        return banner_html
    low = html.lower()
    idx = low.find("<body")
    if idx == -1:
        return banner_html + html
    close = low.find(">", idx)
    if close == -1:
        return banner_html + html
    return html[: close + 1] + banner_html + html[close + 1 :]
