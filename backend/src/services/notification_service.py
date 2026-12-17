
from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import select

from src.core.exceptions import DegradedMode, NotFound
from src.core.logging import get_logger
from src.integrations import circuit_breaker
from src.integrations import graph as graph_integ
from src.models.agent_decision import (
    Notification,
    NotificationChannel,
    NotificationStatus,
)
from src.models.user import User
from src.services.base import TenantScopedService

log = get_logger(__name__)


_PARAGRAPH_BREAK = "\n\n"


def _paragraphs(body: str | None) -> list[str]:
    return [p.strip() for p in (body or "").split(_PARAGRAPH_BREAK) if p.strip()]


class NotificationService(TenantScopedService):

    @staticmethod
    def _notification_action(n) -> tuple[str, str] | None:
        from src.core.config import get_settings

        link = getattr(n, "link", None) or getattr(n, "action_url", None)
        if not link:
            return None
        link = str(link)
        if link.startswith("http"):
            return ("Open in StaffMind", link)
        base = (get_settings().FRONTEND_BASE_URL or "").rstrip("/")
        return ("Open in StaffMind", f"{base}{link}") if base else None
    async def enqueue(
        self,
        *,
        recipient_user_id: uuid.UUID,
        channel: NotificationChannel,
        title: str,
        body: str,
        linked_entity_type: str | None = None,
        linked_entity_id: uuid.UUID | None = None,
    ) -> Notification:
        n = Notification(
            org_id=self.org_id,
            recipient_user_id=recipient_user_id,
            channel=channel,
            title=title,
            body=body,
            linked_entity_type=linked_entity_type,
            linked_entity_id=linked_entity_id,
            status=NotificationStatus.PENDING,
        )
        self.session.add(n)
        await self.session.flush()
        await self.write_audit(
            action="notification.enqueued",
            entity_type="notifications",
            entity_id=n.id,
            context={"channel": channel.value, "title": title[:80]},
        )
        return n

    async def list_mine(
        self, *, limit: int = 20, unread_only: bool = False
    ) -> list[Notification]:
        limit = max(1, min(int(limit), 100))
        stmt = (
            select(Notification)
            .where(
                Notification.org_id == self.org_id,
                Notification.recipient_user_id == self.actor.user_id,
            )
            .order_by(Notification.created_at.desc())
            .limit(limit)
        )
        if unread_only:
            stmt = stmt.where(Notification.status != NotificationStatus.READ)
        return list((await self.session.execute(stmt)).scalars().all())

    async def mark_read(self, notification_id: uuid.UUID) -> Notification:
        n = (
            await self.session.execute(
                select(Notification).where(
                    Notification.id == notification_id,
                    Notification.org_id == self.org_id,
                    Notification.recipient_user_id == self.actor.user_id,
                )
            )
        ).scalar_one_or_none()
        if n is None:
            raise NotFound("Notification not found.")
        if n.status != NotificationStatus.READ:
            n.status = NotificationStatus.READ
            n.read_at = datetime.now(UTC)
            await self.session.flush()
        return n

    async def dismiss(self, notification_id: uuid.UUID) -> None:
        n = (
            await self.session.execute(
                select(Notification).where(
                    Notification.id == notification_id,
                    Notification.org_id == self.org_id,
                    Notification.recipient_user_id == self.actor.user_id,
                )
            )
        ).scalar_one_or_none()
        if n is None:
            raise NotFound("Notification not found.")
        await self.write_audit(
            action="notification.dismissed",
            entity_type="notifications",
            entity_id=n.id,
            context={"title": (n.title or "")[:80], "channel": n.channel.value},
        )
        await self.session.delete(n)
        await self.session.flush()

    async def mark_all_read(self) -> int:
        rows = await self.list_mine(limit=100, unread_only=True)
        now = datetime.now(UTC)
        for n in rows:
            n.status = NotificationStatus.READ
            n.read_at = now
        await self.session.flush()
        return len(rows)

    async def dispatch_pending(self, *, max_batch: int = 50) -> dict[str, int]:
        stmt = (
            select(Notification)
            .where(Notification.org_id == self.org_id)
            .where(Notification.status == NotificationStatus.PENDING)
            .order_by(Notification.created_at.asc())
            .limit(max_batch)
        )
        rows = (await self.session.execute(stmt)).scalars().all()
        sent = failed = 0
        for n in rows:
            try:
                await self.dispatch_one(n)
                sent += 1
            except DegradedMode:
                failed += 1
            except Exception as exc:
                failed += 1
                n.status = NotificationStatus.FAILED
                await self.write_audit(
                    action="notification.dispatch_failed",
                    entity_type="notifications",
                    entity_id=n.id,
                    context={"error": str(exc)[:300], "channel": n.channel.value},
                )
        return {"sent": sent, "failed": failed, "scanned": len(rows)}

    async def dispatch_one(self, n: Notification) -> None:
        recipient = await self._load_recipient(n.recipient_user_id)
        try:
            if n.channel == NotificationChannel.TEAMS:
                async with circuit_breaker.guarded(
                    self.session, org_id=self.org_id, integration_name="microsoft_graph"
                ):
                    await graph_integ.post_chat_message(
                        user_principal_name=recipient.email,
                        title=n.title,
                        body=n.body,
                    )
            elif n.channel == NotificationChannel.EMAIL:
                async with circuit_breaker.guarded(
                    self.session, org_id=self.org_id, integration_name="smtp"
                ):
                    from src.notifications.templates import message
                    from src.services.email_service import EmailService

                    html_body, text_body = message(
                        title=n.title, heading=n.title,
                        paragraphs=_paragraphs(n.body),
                        action=self._notification_action(n),
                    )
                    await EmailService(self.session, self.actor).send(
                        to_address=recipient.email,
                        subject=n.title,
                        text_body=text_body,
                        html_body=html_body,
                        purpose="notification",
                        entity_type="notifications",
                        entity_id=n.id,
                    )
            elif n.channel == NotificationChannel.IN_APP:
                pass
            n.status = NotificationStatus.SENT
            n.sent_at = datetime.now(UTC)
            await self.session.flush()
        except DegradedMode:
            if n.channel == NotificationChannel.TEAMS:
                try:
                    async with circuit_breaker.guarded(
                        self.session, org_id=self.org_id, integration_name="smtp"
                    ):
                        from src.notifications.templates import message
                        from src.services.email_service import EmailService

                        fb_html, fb_text = message(
                            title=n.title, heading=n.title,
                            paragraphs=_paragraphs(n.body),
                            action=self._notification_action(n),
                            footnote="Sent by email because Teams delivery failed.",
                        )
                        await EmailService(self.session, self.actor).send(
                            to_address=recipient.email,
                            subject=f"[Teams fallback] {n.title}",
                            text_body=fb_text,
                            html_body=fb_html,
                            purpose="notification_teams_fallback",
                            entity_type="notifications",
                            entity_id=n.id,
                        )
                    n.status = NotificationStatus.SENT
                    n.sent_at = datetime.now(UTC)
                    await self.session.flush()
                    return
                except DegradedMode:
                    pass
            n.status = NotificationStatus.FAILED
            await self.session.flush()
            raise

    async def public_shame_broadcast(
        self,
        opportunity_id: uuid.UUID,
        days_stale: int,
        channel: str = "team-channel",
    ) -> dict:
        from src.models.opportunity import Opportunity
        from src.models.organization import Organization

        opp = (await self.session.execute(
            select(Opportunity)
            .where(Opportunity.org_id == self.org_id)
            .where(Opportunity.id == opportunity_id)
        )).scalar_one_or_none()
        org = (await self.session.execute(
            select(Organization).where(Organization.id == self.org_id)
        )).scalar_one_or_none()
        team_channels = ((org.settings or {}).get("team_channels_by_region", {})
                         if org else {})
        region_key = str(opp.region_id) if opp is not None else None
        mapping = team_channels.get(region_key) if region_key else None

        if mapping and mapping.get("team_id") and mapping.get("channel_id"):
            team_id = mapping["team_id"]
            channel_id = mapping["channel_id"]
        else:
            from src.services.integration_config_service import (
                IntegrationConfigService,
                IntegrationNotConfigured,
            )

            try:
                conn = await IntegrationConfigService(
                    self.session, self.actor
                ).resolve("teams")
                team_id = conn.config.get("default_team_id") or ""
            except IntegrationNotConfigured as exc:
                log.warning(
                    "notification.teams_unconfigured",
                    org_id=str(self.org_id),
                    opportunity_id=str(opportunity_id),
                    detail=exc.detail,
                )
                return {"status": "unconfigured", "reason": exc.detail}
            if not team_id:
                log.warning(
                    "notification.teams_no_default_team", org_id=str(self.org_id)
                )
                return {"status": "unconfigured",
                        "reason": "No default Microsoft Teams team is configured "
                                  "for your organization."}
            channel_id = channel or "general"

        payload = {
            "opportunity_id": str(opportunity_id),
            "days_stale": days_stale,
            "team_id": team_id,
            "channel_id": channel_id,
            "kind": "public_shame_broadcast",
            "at": datetime.now(UTC).isoformat(),
        }
        title = f"Stale opportunity — {days_stale} days in stage"
        body = (
            f"This deal has been stale for {days_stale} days. "
            f"Aging is everywhere — move it forward or close it."
        )
        try:
            async with circuit_breaker.guarded(
                self.session,
                org_id=self.org_id,
                integration_name="microsoft_graph",
            ):
                await graph_integ.post_channel_message(
                    team_id=team_id,
                    channel_id=channel_id,
                    content=f"<strong>{title}</strong><br/>{body}",
                )
            payload["status"] = "delivered"
        except DegradedMode as exc:
            log.warning(
                "public_shame_broadcast.degraded",
                opportunity_id=str(opportunity_id),
                reason=str(exc.message),
            )
            payload["status"] = "queued"
            payload["reason"] = str(exc.message)
        return payload

    async def _load_recipient(self, user_id: uuid.UUID) -> User:
        u = (
            await self.session.execute(
                select(User)
                .where(User.org_id == self.org_id)
                .where(User.id == user_id)
                .where(User.is_active.is_(True))
            )
        ).scalar_one_or_none()
        if u is None:
            raise NotFound("Notification recipient not found.")
        return u
