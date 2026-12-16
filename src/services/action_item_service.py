"""Action-Item reminder service.

FR-AN-05 — V&R §8.10 — Action-Item Reminders: 2 days, 1 day, and on the
day for the action item's due date. The service walks every OPEN action
item whose due_date falls in {today-1, today, today+1, today+2} and
emits a Teams notification per item via NotificationService.

Idempotency: a Redis dedup key per (action_item_id, day_offset) prevents
re-firing within 24h. If Redis is unavailable, falls back to a process-
local in-memory set (degraded mode) — better one duplicate ping than no
reminder at all.

Iron Rule 4: every read is org-scoped via TenantScopedService. The Celery
beat job constructs a per-tenant ActorContext before calling
`scan_and_remind()`.

Spec: docs/05-spec/FR-AN-05.md, V&R §8.10.
"""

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

# FR-AN-05 — entry point for the reminder scan.
# Reminder windows relative to due_date (in days). Positive = before due,
# 0 = on the due date, negative = overdue grace.
_REMINDER_OFFSETS = (2, 1, 0, -1)


def _due_day_offset(
    due_date: date, owner_tz: str, *, now: datetime | None = None
) -> int:
    """Days from the OWNER's *today* to `due_date` — 0 = due today, -1 = due
    yesterday (overdue), +1 = due tomorrow. Evaluated in the owner's timezone
    so "due today / overdue" follows the owner's calendar, not the server's UTC
    day. `now` is injectable for deterministic tests."""
    from src.services.timezone import today_in_tz

    return (due_date - today_in_tz(owner_tz, now=now)).days

# Degraded-mode fallback when Redis is unreachable. Process-local set;
# loses idempotency on worker restart but never blocks a reminder.
_MEMORY_DEDUP: set[str] = set()


def _redis_client():
    """Return a Redis client if available, else None.

    Imported lazily so the service module imports cleanly even when the
    `redis` package isn't installed in a given environment.
    """
    try:
        # Both imports stay lazy — the factory imports `redis` itself, so this
        # module still loads cleanly in an environment without the package.
        from src.core.config import get_settings
        from src.core.redis_client import sync_redis

        cfg = get_settings()
        url = getattr(cfg, "REDIS_URL", None)
        if not url:
            return None
        # decode_responses=True so we can do simple string ops; timeouts come
        # from the shared factory so this sweep cannot wedge on a dead Redis.
        return sync_redis(url)
    except Exception:  # — degraded mode
        return None


class ActionItemService(TenantScopedService):
    """FR-AN-05 — scan + remind + mark-completed.

    IR-4: all reads scoped by `self.org_id`. Action items are linked to
    opportunities/leads, which already inherit region + restricted-partner
    scope; we additionally tenant-scope at the AI table directly.
    """

    DEDUP_TTL_SECONDS = 24 * 60 * 60  # 24h

    async def scan_and_remind(self) -> int:
        """Walk OPEN action items whose due_date is within {-1, 0, +1, +2}
        days of today and emit one reminder per (item, day_offset) pair.

        Returns: count of notifications dispatched.
        """
        # A COARSE pre-filter in UTC days, widened by a day each side so a
        # timezone shift can never drop an item that is "due today" in its
        # OWNER's zone. The exact day_offset is computed per owner below.
        # Anchor to UTC (not date.today(), which is the container's LOCAL day)
        # so the window can't drift ±1 from the UTC-derived per-owner offsets.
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
        # "Due today / overdue" is the OWNER's calendar day, not the server's:
        # an item due Jul 18 is due-today for an IST owner through 23:59 IST,
        # even when it is already Jul 19 in UTC. Resolve each owner's tz once.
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
            # Only fire on the canonical {2, 1, 0, -1} schedule
            # (-1 = the day AFTER due, an overdue ping).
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
            except Exception as exc:  # — per-item best-effort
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
        """Mark an open action item COMPLETED. IR-4 scoped get first.

        completion_note (if provided) is appended to the description with a
        timestamp marker.
        """
        stmt = (
            select(ActionItem)
            .where(ActionItem.org_id == self.org_id)
            .where(ActionItem.id == action_item_id)
        )
        ai = (await self.session.execute(stmt)).scalar_one_or_none()
        if ai is None:
            raise NotFound(f"ActionItem {action_item_id} not found in scope.")

        if ai.status == ActionItemStatus.COMPLETED:
            return ai  # idempotent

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

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    def _claim_dedup(self, redis, key: str) -> bool:
        """Return True iff this is the first time we've seen `key` in 24h.

        Uses Redis SET NX with TTL when available; falls back to a process-
        local set (degraded mode — survives only within the worker).
        """
        if redis is not None:
            try:
                # NX = only set if not exists; EX = TTL seconds.
                ok = redis.set(key, "1", nx=True, ex=self.DEDUP_TTL_SECONDS)
                return bool(ok)
            except Exception as exc:  # — degrade silently
                log.warning(
                    "action_item_reminder.redis_unavailable",
                    reason=str(exc),
                )
        # In-memory fallback.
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
        else:  # day_offset == -1 — overdue ping the day AFTER due
            title = "OVERDUE: action item was due yesterday"
            body = (
                f"Your action item was due {ai.due_date.isoformat()} (yesterday).\n"
                f"It is now OVERDUE — please close it out or update the due date.\n"
                f"\n{desc}"
            )
        return title, body
