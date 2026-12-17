
from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import select

from src.core.exceptions import NotFound
from src.core.logging import get_logger
from src.models.activity_transcript import ActionItem, ActionItemStatus
from src.models.agent_decision import NotificationChannel
from src.services.base import TenantScopedService
from src.services.notification_service import NotificationService

log = get_logger(__name__)

_REMINDER_OFFSETS = (2, 1, 0, -1)


def _due_day_offset(
    due_date: date, owner_tz: str, *, now: datetime | None = None
) -> int:
    from src.services.timezone import today_in_tz

    return (due_date - today_in_tz(owner_tz, now=now)).days

_MEMORY_DEDUP: set[str] = set()


def _redis_client():
    try:
        from src.core.config import get_settings
        from src.core.redis_client import sync_redis

        cfg = get_settings()
        url = getattr(cfg, "REDIS_URL", None)
        if not url:
            return None
        return sync_redis(url)
    except Exception:
        return None


class ActionItemService(TenantScopedService):

    DEDUP_TTL_SECONDS = 24 * 60 * 60

    async def scan_and_remind(self) -> int:
        today = datetime.now(UTC).date()
        window_start = today - timedelta(days=2)
        window_end = today + timedelta(days=3)

        stmt = (
            select(ActionItem)
            .where(ActionItem.org_id == self.org_id)
            .where(ActionItem.status == ActionItemStatus.OPEN)
            .where(ActionItem.due_date.is_not(None))
            .where(ActionItem.due_date >= window_start)
            .where(ActionItem.due_date <= window_end)
        )
        items = (await self.session.execute(stmt)).scalars().all()

        nsvc = NotificationService(self.session, self.actor)
        redis = _redis_client()
        tz_cache: dict[uuid.UUID, str] = {}
        sent = 0
        for ai in items:
            if ai.due_date is None or ai.owner_user_id is None:
                continue
            owner_tz = tz_cache.get(ai.owner_user_id)
            if owner_tz is None:
                owner_tz = await self.resolve_user_tz(ai.owner_user_id)
                tz_cache[ai.owner_user_id] = owner_tz
            day_offset = _due_day_offset(ai.due_date, owner_tz)
            if day_offset not in _REMINDER_OFFSETS:
                continue
            dedup_key = (
                f"action_item_reminder:{self.org_id}:{ai.id}:offset_{day_offset}"
            )
            if not self._claim_dedup(redis, dedup_key):
                continue
            title, body = self._format_message(ai, day_offset)
            try:
                await nsvc.enqueue(
                    recipient_user_id=ai.owner_user_id,
                    channel=NotificationChannel.TEAMS,
                    title=title,
                    body=body,
                    linked_entity_type="action_items",
                    linked_entity_id=ai.id,
                )
                sent += 1
            except Exception as exc:
                log.warning(
                    "action_item_reminder.enqueue_failed",
                    action_item_id=str(ai.id),
                    reason=str(exc),
                )
        log.info(
            "action_item_reminder.scan_complete",
            org_id=str(self.org_id),
            sent=sent,
            scanned=len(items),
        )
        return sent

    async def mark_completed(
        self,
        action_item_id: uuid.UUID,
        completion_note: str | None = None,
    ) -> ActionItem:
        stmt = (
            select(ActionItem)
            .where(ActionItem.org_id == self.org_id)
            .where(ActionItem.id == action_item_id)
        )
        ai = (await self.session.execute(stmt)).scalar_one_or_none()
        if ai is None:
            raise NotFound(f"ActionItem {action_item_id} not found in scope.")

        if ai.status == ActionItemStatus.COMPLETED:
            return ai

        ai.status = ActionItemStatus.COMPLETED
        ai.completed_at = datetime.now(UTC)
        if completion_note:
            ts = datetime.now(UTC).isoformat()
            suffix = f"\n\n[completed {ts}] {completion_note}"
            ai.description = (ai.description or "") + suffix

        await self.session.flush()
        await self.write_audit(
            action="action_item.completed",
            entity_type="action_items",
            entity_id=ai.id,
            context={"note_present": completion_note is not None},
        )
        return ai

    def _claim_dedup(self, redis, key: str) -> bool:
        if redis is not None:
            try:
                ok = redis.set(key, "1", nx=True, ex=self.DEDUP_TTL_SECONDS)
                return bool(ok)
            except Exception as exc:
                log.warning(
                    "action_item_reminder.redis_unavailable",
                    reason=str(exc),
                )
        if key in _MEMORY_DEDUP:
            return False
        _MEMORY_DEDUP.add(key)
        return True

    @staticmethod
    def _format_message(
        ai: ActionItem, day_offset: int
    ) -> tuple[str, str]:
        desc = (ai.description or "(no description)")[:240]
        if day_offset == 2:
            title = "Reminder: action item due in 2 days"
            body = (
                f"Your action item is due {ai.due_date.isoformat()} (in 2 days).\n"
                f"\n{desc}"
            )
        elif day_offset == 1:
            title = "Reminder: action item due tomorrow"
            body = (
                f"Your action item is due tomorrow ({ai.due_date.isoformat()}).\n"
                f"\n{desc}"
            )
        elif day_offset == 0:
            title = "Reminder: action item due today"
            body = (
                f"Your action item is due TODAY ({ai.due_date.isoformat()}).\n"
                f"\n{desc}"
            )
        else:
            title = "OVERDUE: action item was due yesterday"
            body = (
                f"Your action item was due {ai.due_date.isoformat()} (yesterday).\n"
                f"It is now OVERDUE — please close it out or update the due date.\n"
                f"\n{desc}"
            )
        return title, body
