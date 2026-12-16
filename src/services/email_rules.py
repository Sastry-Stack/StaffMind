"""Pure email rules — channel resolution, sink detection, message building.

No DB, no network, no config reads: every input is passed in. This is the
half of outbound email that must be provable by unit test, so the parts that
decide WHERE a message goes and WHAT it looks like live here, and only the
socket work lives in `email_service.py`.

Why this module exists at all: outbound email was implemented TWICE — a
global env-configured sender (`integrations/smtp_email.py`) used by proposals,
follow-ups, notifications and password reset, and a second, complete
implementation inside `digest_service` reading per-org settings. Two configs
meant two silent failure modes (a proposal "sent" into a local sink while a
digest returned "skipped_no_config"), which is exactly the parallel
implementation rule 12 forbids. One resolver, one message builder, one exit.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from email.message import EmailMessage
from email.utils import formataddr, make_msgid

from src.notifications.templates import BRAND_NAME

#: Hosts that ACCEPT mail and never deliver it. Mailpit/MailHog are dev
#: catch-alls: they take any recipient and show the message in a local web UI.
#: Sending there is a legitimate dev workflow — pretending it reached the
#: customer is not, which is the whole reason this set exists.
_SINK_HOSTS = frozenset({
    "mailpit", "mailhog", "localhost", "127.0.0.1", "::1",
    "host.docker.internal", "smtp4dev", "maildev", "papercut",
})


def is_dev_sink(host: str | None) -> bool:
    """True when `host` is a local mail catcher rather than a real relay."""
    h = (host or "").strip().lower()
    if not h:
        return False
    if h in _SINK_HOSTS:
        return True
    # docker-compose service names and *.local / *.localhost dev aliases.
    return h.endswith(".local") or h.endswith(".localhost")


@dataclass(frozen=True, slots=True)
class EmailChannel:
    """Everything needed to deliver one message, already resolved."""
    #: "smtp" (relay) or "graph" (send as the salesperson's own mailbox).
    kind: str
    #: For kind="graph": the mailbox UPN the message is sent AS.
    send_as: str | None
    host: str
    port: int
    from_address: str
    username: str | None
    password: str | None
    use_starttls: bool
    #: "org" (per-org email_integration) or "env" (deployment defaults).
    source: str
    #: Local catcher — accepted, never delivered.
    is_sink: bool

    @property
    def configured(self) -> bool:
        if self.kind == "graph":
            return bool(self.send_as)
        return bool(self.host and self.from_address)


class EmailNotConfigured(Exception):
    """No usable channel. Raised pure so callers choose the HTTP shape."""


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
    """Per-org config wins over deployment defaults.

    The org shape is the one `routers/email_integration.py` already writes
    (provider / from_address / smtp_host / smtp_port / smtp_username /
    smtp_password_encrypted / smtp_use_starttls) — the better long-term model,
    because email identity belongs to a tenant, not to a deployment. Env stays
    as the fallback so a single-tenant deployment needs no per-org setup.

    `decrypt` is injected (a callable) so this module stays free of the crypto
    import and remains unit-testable.
    """
    # Graph FIRST, and the order is correct — I briefly inverted it and was
    # wrong. Sending as the individual seller's own mailbox is the point of
    # the Graph path; demoting it below an org relay would mean a rep's
    # proposal arrives from a generic address, which is the feature, not a bug.
    #
    # Finding H-6 was never about this ORDER. It was that `graph_configured`
    # came from DEPLOYMENT-WIDE credentials, so a second tenant's mail would
    # leave through the first tenant's Graph application. The fix for that is
    # upstream, in `email_service._channel`, which now resolves the
    # `microsoft_graph` connector FOR THIS ORG before setting these flags — so
    # "Graph is available" means "available to this tenant", not "available to
    # the deployment".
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
                # A password we cannot decrypt must not silently become an
                # unauthenticated send — treat it as absent and let the
                # send fail loudly on the server's auth requirement.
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
    #: Set to embed this file in the HTML body as `cid:<content_id>`.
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
    """One canonical MIME builder.

    Reply-To matters more than it looks: system mail goes out as
    `no-reply@…`, so a customer who hit Reply on a proposal reached nobody.
    Customer-facing sends pass the deal owner, so a reply lands with the human
    who owns the relationship.

    `to_address` accepts a list because test mode delivers one message to
    several approved mailboxes.

    NO Cc / Bcc, ever — by construction, not by policy. The platform addresses
    exactly the people it means to, so there is no copy list to leak a customer
    address through and nothing for test mode to have to override. A test pins
    that no outgoing message carries either header.
    """
    msg = EmailMessage()
    # stdlib never sets Message-ID; without it prod sends logged "<unknown>"
    # and delivery could not be traced.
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
        # An attachment with a Content-ID is INLINE — the HTML references it as
        # cid:<id>, so it must not also appear as a download in the client.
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



#: Row pictograms for the proposal summary. Character glyphs, not images: ACS
#: has no inline cid: and a remote <img> is blocked by default in Outlook, so
#: an image icon arrives broken for exactly the readers who matter most.
#:
#: Emoji are permitted HERE and nowhere else in the product (granted
#: 2026-08-07) — the UI uses lucide glyphs and tone tokens instead. Keep that
#: boundary: an emoji in a React component is still a defect.
#:
#: No U+FE0E: these sit on white, where the coloured pictogram is the point.
#: The tiles in templates.py DO carry it, because a white monochrome glyph is
#: what a brand-blue tile needs.
_ICONS = {
    "Proposal": "&#128196;",       # page
    "Prepared for": "&#127970;",   # office building
    "Value": "&#128178;",          # heavy dollar
    "Valid until": "&#128197;",    # calendar
    "Attachment": "&#128206;",     # paperclip
}
_ICON_DEFAULT = "&#8226;"          # bullet, for a label added later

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
    """The customer-facing proposal email, text + HTML.

    The approved words (`body_markdown`) are reproduced verbatim — the
    reviewer approved those, so nothing here rewrites them. Everything else is
    a factual summary of the quote the customer is being asked to consider,
    which is what turns a bare paragraph into something worth receiving.
    """
    summary_rows = [
        ("Proposal", f"{quote_number} (v{quote_version})"),
        ("Prepared for", account_name),
        ("Value", _money(amount, currency)),
    ]
    if validity_until is not None:
        # The PDF's helper, so the email and the document it carries can never
        # print the same date two different ways.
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
        """"245 KB" — a recipient deciding whether to open an attachment on a
        phone connection wants the size, not just the filename."""
        if not size:
            return ""
        if size < 1024:
            return f"{size} B"
        if size < 1024 * 1024:
            return f"{round(size / 1024)} KB"
        return f"{size / (1024 * 1024):.1f} MB"

    # Label : value, with the colon in its own narrow column so every value
    # starts on the same x — a ragged left edge is what made the old two-column
    # table read as raw data. cellpadding/cellspacing as ATTRIBUTES because
    # Outlook applies its own row spacing otherwise.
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
    """Test mode is on but no approved recipient exists. Fail closed."""


@dataclass(frozen=True, slots=True)
class TestModeResult:
    """How one message was re-addressed for a test environment."""
    to_addresses: list[str]
    subject: str
    #: The original addressee — metadata for debugging, NEVER used for delivery.
    intended_to: str
    note: str
    active: bool


#: Prefix required on every test-environment subject so it is unmistakable.
LOCAL_TEST_PREFIX = "[LOCAL TEST]"


def apply_test_mode(
    *,
    to_address: str,
    subject: str,
    test_mode: bool,
    test_recipients: list[str] | None = None,
) -> TestModeResult:
    """Re-address a message to the approved test mailboxes.

    Why it exists: this deployment's records are REAL people at real companies,
    imported from Dynamics. Without this, the first correctly-configured relay
    would send proposals to actual customers from a development machine.

    The rules it enforces, all of them non-negotiable:

      * the addressee is overridden. There is no CC or BCC to override because
        the platform never sets either (see `build_message`) — no copy list
        exists that could leak a customer address;
      * delivery goes ONLY to the approved list. There is no code path in which
        test mode falls back to the real recipient — if the list is empty the
        send is REFUSED (`TestModeMisconfigured`), because a "safe mode" that
        silently mails customers when misconfigured is worse than no mode;
      * the intended addressees are preserved as METADATA only (returned here,
        then written to headers, the body banner, the audit row and the logs);
      * the subject carries the LOCAL_TEST_PREFIX so nobody mistakes a test
        message for real correspondence.
    """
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
    """(text, html) banner naming the real addressees, for the message body.

    The most useful place for a tester to see who this WOULD have gone to is
    the message itself — not a log they have to go find.
    """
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
    """What actually happened, in the words the ledger and UI will show."""
    delivered: bool
    channel_source: str
    message_id: str
    to_address: str
    note: str = ""
    audit_action: str = "email.sent"
    extra: dict = field(default_factory=dict)


def inject_banner_html(html: str, banner_html: str) -> str:
    """Put the test-mode banner INSIDE the document.

    Templates are full HTML documents. Prepending a banner produced markup
    before <!DOCTYPE>, which Outlook renders as stray text above a broken
    layout. Insert it right after <body> when there is one; fall back to
    prepending for the plain fragments some callers still send.
    """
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
