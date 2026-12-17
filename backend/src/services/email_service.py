
from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select

from src.core.config import get_settings
from src.core.exceptions import Conflict, Validation
from src.core.logging import get_logger
from src.models.organization import Organization
from src.notifications.email import (
    EmailAttachment as PortAttachment,
)
from src.notifications.email import (
    SendEmailParams,
)
from src.notifications.email import (
    send_email as port_send,
)
from src.services.base import TenantScopedService
from src.services.email_rules import (
    Attachment,
    EmailChannel,
    SendOutcome,
    TestModeMisconfigured,
    apply_test_mode,
    build_message,
    inject_banner_html,
    resolve_channel,
    test_mode_banner,
)

log = get_logger(__name__)


class EmailService(TenantScopedService):

    async def _channel(self, send_as: str | None = None) -> EmailChannel:
        cfg = get_settings()
        org = (
            await self.session.execute(
                select(Organization).where(Organization.id == self.org_id)
            )
        ).scalar_one_or_none()
        org_cfg = ((org.settings or {}).get("email_integration") or {}) if org else {}

        decrypt = None
        try:
            from src.core.secret_box import decrypt_str

            decrypt = decrypt_str
        except Exception:  # pragma: no cover - crypto always present in-tree
            decrypt = None

        return resolve_channel(
            org_cfg=org_cfg,
            env_host=cfg.SMTP_HOST,
            env_port=cfg.SMTP_PORT,
            env_from=cfg.SMTP_FROM_ADDRESS,
            env_username=getattr(cfg, "SMTP_USERNAME", None),
            env_password=getattr(cfg, "SMTP_PASSWORD", None),
            decrypt=decrypt,
            graph_enabled=bool(getattr(cfg, "GRAPH_MAIL_ENABLED", False)),
            graph_configured=await self._graph_available_for_org(),
            send_as=send_as,
        )

    async def _graph_available_for_org(self) -> bool:
        from src.services.integration_config_service import (
            IntegrationConfigService,
            IntegrationNotConfigured,
        )

        try:
            conn = await IntegrationConfigService(self.session, self.actor).resolve(
                "microsoft_graph"
            )
        except IntegrationNotConfigured:
            return False
        return bool(
            conn.config.get("tenant_id")
            and conn.config.get("client_id")
            and conn.secret("client_secret")
        )

    async def send(
        self,
        *,
        to_address: str | None,
        subject: str,
        text_body: str,
        purpose: str,
        html_body: str | None = None,
        reply_to: str | None = None,
        reply_to_name: str | None = None,
        from_name: str | None = None,
        attachments: list[Attachment] | None = None,
        entity_type: str | None = None,
        entity_id: uuid.UUID | None = None,
        context: dict[str, Any] | None = None,
        send_as: str | None = None,
    ) -> SendOutcome:
        if not (to_address or "").strip():
            raise Validation(
                "No recipient address — nothing was sent.",
                details={"purpose": purpose, "reason": "blank_to_address"},
            )
        cfg = get_settings()
        channel = await self._channel(send_as)

        provider = self._provider_for(channel, cfg)
        if not self._provider_configured(provider, channel, cfg):
            await self._audit(
                "email.failed", purpose, to_address, channel, entity_type,
                entity_id, {"reason": "not_configured", "provider": provider,
                            **(context or {})},
            )
            raise Conflict(
                "Org email is not connected — nothing was sent. Configure it "
                "in Settings → Email Integration (or set SMTP_HOST / "
                "SMTP_FROM_ADDRESS for the deployment).",
            )

        if channel.is_sink and cfg.is_production:
            await self._audit(
                "email.failed", purpose, to_address, channel, entity_type,
                entity_id, {"reason": "dev_sink_in_production",
                            "host": channel.host, **(context or {})},
            )
            raise Conflict(
                f"Refusing to send: '{channel.host}' is a local mail catcher, "
                "not a real relay, and this is a production deployment. "
                "Point SMTP at a real provider.",
            )

        test_mode = bool(getattr(cfg, "EMAIL_TEST_MODE", False))
        if test_mode and cfg.is_production:
            await self._audit(
                "email.failed", purpose, to_address, channel, entity_type,
                entity_id, {"reason": "test_mode_on_in_production",
                            **(context or {})},
            )
            raise Conflict(
                "Refusing to send: EMAIL_TEST_MODE is on in a production "
                "deployment, which would divert customer mail to test "
                "mailboxes. Set EMAIL_TEST_MODE=false to restore normal "
                "delivery.",
            )
        try:
            tm = apply_test_mode(
                to_address=to_address,
                subject=subject,
                test_mode=test_mode,
                test_recipients=(
                    cfg.email_test_recipients_list
                    if hasattr(cfg, "email_test_recipients_list") else []
                ),
            )
        except TestModeMisconfigured as exc:
            await self._audit(
                "email.failed", purpose, to_address, channel, entity_type,
                entity_id, {"reason": "test_mode_no_recipients",
                            **(context or {})},
            )
            raise Conflict(str(exc)) from exc

        if tm.active:
            banner_text, banner_html = test_mode_banner(tm)
            text_body = banner_text + text_body
            html_body = inject_banner_html(html_body, banner_html) if html_body else None
            log.info(
                "email.test_mode_redirect", purpose=purpose,
                intended_to=tm.intended_to,
                delivered_to=",".join(tm.to_addresses),
            )

        msg = build_message(
            channel=channel,
            to_address=tm.to_addresses,
            subject=tm.subject,
            text_body=text_body,
            html_body=html_body,
            reply_to=reply_to,
            reply_to_name=reply_to_name,
            attachments=attachments,
            from_name=from_name,
        )
        if tm.active:
            msg["X-Original-To"] = tm.intended_to
            msg["X-Email-Test-Mode"] = "true"

        try:
            port_result = await port_send(
                SendEmailParams(
                    to=list(tm.to_addresses),
                    subject=tm.subject,
                    text=text_body,
                    html=html_body,
                    reply_to=reply_to,
                    reply_to_name=reply_to_name,
                    from_name=from_name,
                    from_address=channel.from_address,
                    attachments=[
                        PortAttachment(
                            filename=a.filename,
                            content_type=f"{a.maintype}/{a.subtype}",
                            content=a.content,
                        )
                        for a in (attachments or [])
                    ],
                    headers=(
                        {"X-Original-To": tm.intended_to, "X-Email-Test-Mode": "true"}
                        if tm.active else {}
                    ),
                    send_as=channel.send_as,
                ),
                provider_name=provider,
                provider=self._provider_override(channel),
            )
        except Exception as exc:
            await self._audit(
                "email.failed", purpose, to_address, channel, entity_type,
                entity_id, {"error": str(exc)[:300], **(context or {})},
            )
            raise

        message_id = port_result.id or str(msg["Message-ID"] or "<unknown>")
        redirect_note = f" {tm.note}" if tm.active else ""
        graph_mock = provider == "graph" and bool(
            getattr(cfg, "GRAPH_DEV_MOCK", True)
        )
        smtp_sink = provider == "smtp" and channel.is_sink
        if graph_mock:
            outcome = SendOutcome(
                delivered=False,
                channel_source="graph:mock",
                message_id=message_id,
                to_address=", ".join(tm.to_addresses),
                note=(
                    "Graph is in mock mode (GRAPH_DEV_MOCK=true) — the message "
                    "was NOT sent. Set it false once Mail.Send consent is in "
                    "place." + redirect_note
                ),
                audit_action="email.captured_locally",
                extra={"graph_mock": True},
            )
        elif smtp_sink:
            outcome = SendOutcome(
                delivered=False,
                channel_source=f"{channel.source}:dev_sink",
                message_id=message_id,
                to_address=", ".join(tm.to_addresses),
                note=(
                    f"Captured by the local mail catcher '{channel.host}' — "
                    "addressed correctly but NOT delivered to the recipient. "
                    "Point SMTP at a real relay to actually send." + redirect_note
                ),
                audit_action="email.captured_locally",
                extra={"host": channel.host},
            )
        else:
            outcome = SendOutcome(
                delivered=True,
                channel_source=f"{provider}:{channel.source}",
                message_id=message_id,
                to_address=", ".join(tm.to_addresses),
                note=tm.note,
                audit_action="email.sent",
                extra={"test_mode": True, "intended_to": tm.intended_to}
                if tm.active else {},
            )

        await self._audit(
            outcome.audit_action, purpose, ", ".join(tm.to_addresses), channel,
            entity_type, entity_id,
            {
                "message_id": message_id,
                **({"intended_to": tm.intended_to, "test_mode": True}
                   if tm.active else {}),
                "attachments": [a.filename for a in (attachments or [])],
                "reply_to": reply_to,
                **outcome.extra,
                **(context or {}),
            },
        )
        return outcome

    @staticmethod
    def _provider_configured(provider: str, channel: EmailChannel, cfg) -> bool:
        if provider == "acs":
            return bool(
                getattr(cfg, "AZURE_COMMUNICATION_CONNECTION_STRING", "")
                and (getattr(cfg, "EMAIL_SENDER", "") or channel.from_address)
            )
        if provider == "resend":
            return False
        return channel.configured

    @staticmethod
    def _provider_for(channel: EmailChannel, cfg) -> str:
        if channel.kind == "graph":
            return "graph"
        if channel.source == "org":
            return "smtp"
        return (getattr(cfg, "EMAIL_PROVIDER", "") or "smtp").strip().lower()

    @staticmethod
    def _provider_override(channel: EmailChannel):
        if channel.kind == "graph" or channel.source != "org":
            return None
        from src.notifications.providers.smtp import SmtpEmailProvider, SmtpTransport

        return SmtpEmailProvider(transport=SmtpTransport(
            host=channel.host,
            port=channel.port,
            from_address=channel.from_address,
            username=channel.username,
            password=channel.password,
            use_starttls=channel.use_starttls,
        ))

    async def _audit(
        self,
        action: str,
        purpose: str,
        to_address: str | None,
        channel: EmailChannel,
        entity_type: str | None,
        entity_id: uuid.UUID | None,
        context: dict[str, Any],
    ) -> None:
        await self.write_audit(
            action=action,
            entity_type=entity_type or "organizations",
            entity_id=entity_id or self.org_id,
            context={
                "purpose": purpose,
                "to": to_address,
                "channel": channel.source,
                "host": channel.host or None,
                "from": channel.from_address or None,
                **context,
            },
        )
