"""Notification dispatcher — reads `notifications` table and delivers via
Teams (Graph 1:1 chat) → email (SMTP) fallback.

Spec: FR-N-01..06 (notification surfaces), Iron Rule 8 (every integration
has degraded-mode), §05.10 activities (channel-create events).

Idempotency: a notification row transitions PENDING → SENT exactly once.
Failures count against the circuit breaker — a partial outage of Teams
falls back to email automatically.

The dispatcher is invoked from two places:
  * Celery worker (`tasks.dispatch_pending_notifications`) for async sends
  * inline from services when an immediate send is appropriate (e.g. the
    Teams channel auto-create returns a synchronous response).
"""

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
    """Blank-line-separated paragraphs, blanks dropped."""
    return [p.strip() for p in (body or "").split(_PARAGRAPH_BREAK) if p.strip()]


class NotificationService(TenantScopedService):

    @staticmethod
    def _notification_action(n) -> tuple[str, str] | None:
        """(label, url) when the notification names somewhere to go.

        Honest absence: a notification with no target gets NO button rather
        than one pointing at the app root, which teaches people to ignore it.
        """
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
        """Persist a row. Dispatch happens via `dispatch_pending()` (Celery)
        or `dispatch_one()` (inline)."""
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

    # ------------------------------------------------------------------
    # MISSION-001 (F-04): the personal read surface behind the (real)
    # notification bell. Strictly self-scoped — the recipient filter is
    # the actor, always; no parameter can widen it.
    # ------------------------------------------------------------------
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
        """Idempotent — re-marking a read notification is a no-op."""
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
        """Remove one notification from the recipient's own feed.

        Scoped exactly like `mark_read` above: org AND recipient, so the only
        row anybody can clear is one addressed to them. A wrong id is a 404
        rather than a silent no-op, so a broken client is visible.

        A HARD delete, and that is deliberate even though the product is
        soft-delete-only (rule 13). That rule governs BUSINESS records —
        accounts, contacts, leads, opportunities — where a deletion would
        orphan Book-of-Business, forecast or audit history. A notification is
        none of those: it is a delivery receipt in one person's inbox. The
        thing that happened is recorded in `audit_logs` (the `notification.
        enqueued` row written at creation, plus the dismissal below), and that
        trail does not move when somebody tidies their bell.

        Keeping a `dismissed_at` column instead would mean every future reader
        of this table has to remember to exclude it — the exact shape of the
        `is_active`-doing-double-duty bug this codebase has now hit twice.
        """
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
        # Audited BEFORE the delete, following the recycle-bin purge precedent:
        # the row goes, the record that it went does not.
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
        """Find pending notifications (this tenant) and try to deliver each.
        Returns counts."""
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
                # A poison row (e.g. recipient deactivated after enqueue)
                # must not stall the whole org's delivery forever: the old
                # flow re-raised, the batch is created_at ASC, so the same
                # row crashed every subsequent run at position #1. Mark it
                # FAILED (audited) and keep delivering.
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
        """Deliver one notification. Teams first; fall back to email on
        DegradedMode (preserves FR-N-04). IN_APP is a no-op (UI polls)."""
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
                    # Through the ONE exit: same resolver, audit row and
                    # live-data redirect as every other outbound email.
                    # Same shell as every other message: a notification that
                    # arrives as a bare wall of text does not read as the same
                    # product that sent the proposal.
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
                # Delivered by frontend poll; mark sent here as the row's
                # visibility is the delivery.
                pass
            n.status = NotificationStatus.SENT
            n.sent_at = datetime.now(UTC)
            await self.session.flush()
        except DegradedMode:
            # Teams failed — try email fallback if this was a Teams send.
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
            # Both channels failed (or original channel was already email/in_app)
            n.status = NotificationStatus.FAILED
            await self.session.flush()
            raise

    async def public_shame_broadcast(
        self,
        opportunity_id: uuid.UUID,
        days_stale: int,
        channel: str = "team-channel",
    ) -> dict:
        """FR-N-06 — public-shame broadcast for stale opportunities.

        Per V&R §8.11 + V&R "Aging is everywhere": when an opportunity
        exceeds its per-stage SLA, the system broadcasts a visible
        message into a Teams CHANNEL (not a 1:1 DM) so stale work is
        socially accountable.

        Channel routing: reads `org_settings.team_channels_by_region`
        keyed by the opportunity's region_id; otherwise the `teams` connector's
        default team FOR THIS ORG. There is no deployment-wide fallback — see
        the comment at the resolution site (finding C-5). An org with neither
        returns `status="unconfigured"` with a reason, which is an absence a
        human can act on rather than a post into somebody else's Teams.

        Iron Rule 8: degraded-mode safe — on Teams failure we log + return
        a queued payload; we do NOT raise upward so the caller's job loop
        keeps running.
        """
        from src.models.opportunity import Opportunity
        from src.models.organization import Organization

        # Resolve the opportunity (to fetch region_id) + org settings.
        opp = (await self.session.execute(
            select(Opportunity)
            .where(Opportunity.org_id == self.org_id)
            .where(Opportunity.id == opportunity_id)
        )).scalar_one_or_none()
        org = (await self.session.execute(
            select(Organization).where(Organization.id == self.org_id)
        )).scalar_one_or_none()
        # Channel mapping lookup. Each entry is {"team_id": str, "channel_id": str}.
        team_channels = ((org.settings or {}).get("team_channels_by_region", {})
                         if org else {})
        region_key = str(opp.region_id) if opp is not None else None
        mapping = team_channels.get(region_key) if region_key else None

        if mapping and mapping.get("team_id") and mapping.get("channel_id"):
            team_id = mapping["team_id"]
            channel_id = mapping["channel_id"]
        else:
            # NO global fallback (finding C-5).
            #
            # This used to be `cfg.GRAPH_OPPORTUNITY_TEAM_ID or "default-team"`
            # — a single deployment-wide Team id. The comment called it the
            # "org-wide team", which was true with one org and became the bug
            # with two: onboard a second tenant, leave their channel map empty,
            # and THEIR stalled-deal names get broadcast into the FIRST
            # tenant's Teams. Nobody would have seen it coming from this line,
            # because it looks like a sensible default.
            #
            # The replacement resolves the `teams` connector for THIS org,
            # which refuses honestly when unconfigured rather than guessing.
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
                # An absence a human can see and act on, not silence — the
                # fallback's real sin was being invisible (006 §10).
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
