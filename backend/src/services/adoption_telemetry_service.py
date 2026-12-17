
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.logging import get_logger
from src.core.redis_client import async_redis
from src.models.user import User
from src.services.base import ActorContext as Actor
from src.services.base import TenantScopedService

log = get_logger(__name__)

class AdoptionTelemetryService(TenantScopedService):

    REDIS_DAY_KEY = "pinacca:adoption:{org_id}:active:day:{date}"
    REDIS_MONTH_KEY = "pinacca:adoption:{org_id}:active:month:{ym}"

    def __init__(self, session: AsyncSession, actor: Actor) -> None:
        super().__init__(session, actor)

    async def record_activity(
        self,
        *,
        user_id: uuid.UUID,
        role: str,
        region_code: str | None,
    ) -> None:
        now = datetime.now(UTC)
        day_key = self.REDIS_DAY_KEY.format(
            org_id=str(self.actor.org_id),
            date=now.strftime("%Y-%m-%d"),
        )
        month_key = self.REDIS_MONTH_KEY.format(
            org_id=str(self.actor.org_id),
            ym=now.strftime("%Y-%m"),
        )
        try:
            r = async_redis()
            try:
                await r.sadd(day_key, str(user_id))
                await r.expire(day_key, 60 * 60 * 36)
                await r.sadd(month_key, str(user_id))
                await r.expire(month_key, 60 * 60 * 24 * 35)
            finally:
                await r.aclose()
        except Exception as exc:
            log.warning("adoption.redis_failed", error=str(exc))

    async def get_dau(self) -> int:
        try:
            r = async_redis()
            try:
                day_key = self.REDIS_DAY_KEY.format(
                    org_id=str(self.actor.org_id),
                    date=datetime.now(UTC).strftime("%Y-%m-%d"),
                )
                count = await r.scard(day_key)
                return int(count)
            finally:
                await r.aclose()
        except Exception as exc:
            log.warning("adoption.dau_failed", error=str(exc))
            return 0

    async def get_mau(self) -> int:
        try:
            r = async_redis()
            try:
                month_key = self.REDIS_MONTH_KEY.format(
                    org_id=str(self.actor.org_id),
                    ym=datetime.now(UTC).strftime("%Y-%m"),
                )
                count = await r.scard(month_key)
                return int(count)
            finally:
                await r.aclose()
        except Exception as exc:
            log.warning("adoption.mau_failed", error=str(exc))
            return 0

    async def summary(self) -> dict:
        dau = await self.daily_active_users(window_days=1)
        wau = await self.daily_active_users(window_days=7)
        mau = await self.daily_active_users(window_days=30)

        total_users = (await self.session.execute(
            select(func.count(User.id)).where(User.org_id == self.actor.org_id)
                                       .where(User.is_active.is_(True))
        )).scalar_one()
        return {
            "as_of": datetime.now(UTC).isoformat(),
            "dau": dau,
            "wau": wau,
            "mau": mau,
            "total_active_users": int(total_users),
            "dau_ratio": (dau / total_users) if total_users else 0.0,
            "wau_ratio": (wau / total_users) if total_users else 0.0,
            "mau_ratio": (mau / total_users) if total_users else 0.0,
        }


    async def record(
        self,
        *,
        user_id: uuid.UUID,
        event_type: str,
        metadata: dict | None = None,
        occurred_at: datetime | None = None,
    ) -> None:
        from src.models.adoption_event import AdoptionEvent

        if not event_type or len(event_type) > 100:
            log.warning("adoption.record.bad_event_type",
                        event_type=event_type and event_type[:50])
            return
        when = occurred_at or datetime.now(UTC)
        try:
            row = AdoptionEvent(
                org_id=self.actor.org_id,
                user_id=user_id,
                event_type=event_type,
                occurred_at=when,
                metadata_json=metadata or None,
            )
            self.session.add(row)
            await self.session.flush()
        except Exception as exc:
            log.warning("adoption.record_failed", error=str(exc))

    async def daily_active_users(self, *, window_days: int = 1) -> int:

        from src.models.adoption_event import AdoptionEvent

        if window_days <= 0:
            return 0
        since = datetime.now(UTC) - timedelta(days=window_days)
        try:
            count = (await self.session.execute(
                select(func.count(func.distinct(AdoptionEvent.user_id)))
                .where(AdoptionEvent.org_id == self.actor.org_id)
                .where(AdoptionEvent.occurred_at >= since)
            )).scalar_one()
            return int(count or 0)
        except Exception as exc:
            log.warning("adoption.dau_postgres_failed",
                        error=str(exc), window=window_days)
            return 0

    async def events_by_user(self, *, window_days: int = 30) -> list[dict]:

        from src.models.adoption_event import AdoptionEvent

        since = datetime.now(UTC) - timedelta(days=window_days)
        try:
            rows = (await self.session.execute(
                select(
                    AdoptionEvent.user_id,
                    func.count(AdoptionEvent.id).label("event_count"),
                    func.max(AdoptionEvent.occurred_at).label("last_seen"),
                )
                .where(AdoptionEvent.org_id == self.actor.org_id)
                .where(AdoptionEvent.occurred_at >= since)
                .group_by(AdoptionEvent.user_id)
                .order_by(func.count(AdoptionEvent.id).desc())
            )).all()
            return [
                {
                    "user_id": str(r.user_id),
                    "event_count": int(r.event_count),
                    "last_seen": r.last_seen.isoformat() if r.last_seen else None,
                }
                for r in rows
            ]
        except Exception as exc:
            log.warning("adoption.events_by_user_failed", error=str(exc))
            return []
