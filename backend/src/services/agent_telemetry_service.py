
from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, or_, select

from src.core.exceptions import PermissionDenied
from src.models.agent_decision import AgentDecision, HitlStatus
from src.services.base import TenantScopedService
from src.services.export_rules import run_summary_label

_VIEWER_ROLES = frozenset({
    "sales_manager", "exec", "org_admin", "super_admin",
})


class AgentTelemetryService(TenantScopedService):
    MAX_WINDOW_DAYS = 365

    async def summary_for_agent(
        self,
        agent_id: str,
        *,
        window_days: int = 30,
    ) -> dict[str, Any]:
        if self.actor.role not in _VIEWER_ROLES:
            raise PermissionDenied(
                "Agent telemetry requires sales_manager or above.",
            )
        if window_days < 1:
            window_days = 1
        if window_days > self.MAX_WINDOW_DAYS:
            window_days = self.MAX_WINDOW_DAYS
        cutoff = datetime.now(UTC) - timedelta(days=window_days)

        from sqlalchemy import or_

        from src.agents.registry import decision_id_match_set
        exact_ids, like_prefixes = decision_id_match_set(agent_id)
        id_match = [AgentDecision.agent_id.in_(exact_ids)]
        for p in like_prefixes:
            id_match.append(AgentDecision.agent_id.like(f"{p}.%"))
        base = (
            select(AgentDecision)
            .where(AgentDecision.org_id == self.org_id)
            .where(or_(*id_match))
            .where(AgentDecision.created_at >= cutoff)
        )
        rows = (await self.session.execute(base)).scalars().all()
        total = len(rows)
        if total == 0:
            return {
                "agent_id": agent_id,
                "window_days": window_days,
                "invocations": 0,
                "acceptance_rate": None,
                "override_rate": None,
                "reject_rate": None,
                "avg_confidence": None,
                "p50_latency_ms": None,
                "p95_latency_ms": None,
                "total_cost_usd": "0.00",
                "by_provider": {},
            }
        n_approved = sum(1 for r in rows if r.hitl_status == HitlStatus.APPROVED)
        n_overridden = sum(1 for r in rows if r.hitl_status == HitlStatus.OVERRIDDEN)
        n_rejected = sum(1 for r in rows if r.hitl_status == HitlStatus.REJECTED)
        decided = n_approved + n_overridden + n_rejected
        latencies = sorted(r.latency_ms for r in rows if r.latency_ms and r.latency_ms > 0)
        def _pctile(p: int) -> int | None:
            if not latencies:
                return None
            idx = max(0, min(len(latencies) - 1, int(len(latencies) * p / 100)))
            return latencies[idx]
        total_cost = sum(
            (r.llm_cost_usd or Decimal("0")) for r in rows
        )
        avg_conf = sum(float(r.confidence) for r in rows) / total
        by_provider: dict[str, int] = {}
        for r in rows:
            by_provider[r.llm_provider] = by_provider.get(r.llm_provider, 0) + 1
        return {
            "agent_id": agent_id,
            "window_days": window_days,
            "invocations": total,
            "acceptance_rate": (n_approved / decided) if decided else None,
            "override_rate":   (n_overridden / decided) if decided else None,
            "reject_rate":     (n_rejected / decided) if decided else None,
            "avg_confidence": round(avg_conf, 3),
            "p50_latency_ms": _pctile(50),
            "p95_latency_ms": _pctile(95),
            "total_cost_usd": str(total_cost),
            "by_provider": by_provider,
        }

    async def _resolve_entity_names(
        self, rows: list[AgentDecision]
    ) -> dict[tuple[str, Any], str]:
        by_type: dict[str, set[Any]] = {}
        for r in rows:
            if r.linked_entity_type and r.linked_entity_id:
                by_type.setdefault(r.linked_entity_type, set()).add(r.linked_entity_id)
        if not by_type:
            return {}

        from src.models.account import Account
        from src.models.contact import Contact
        from src.models.lead import Lead
        from src.models.opportunity import Opportunity

        out: dict[tuple[str, Any], str] = {}

        async def gather(entity: str, model: Any, *cols: Any) -> None:
            ids = by_type.get(entity)
            if not ids:
                return
            res = (await self.session.execute(
                select(model.id, *cols)
                .where(model.id.in_(ids))
                .where(model.org_id == self.org_id)
            )).all()
            for row in res:
                parts = [str(v) for v in row[1:] if v]
                if parts:
                    out[(entity, row[0])] = " ".join(parts).strip()

        await gather("leads", Lead, Lead.subject)
        await gather("opportunities", Opportunity, Opportunity.name)
        await gather("accounts", Account, Account.name)
        await gather("contacts", Contact, Contact.first_name, Contact.last_name)
        return out

    async def list_activity(
        self,
        *,
        window_days: int = 30,
        date_from: date | None = None,
        date_to: date | None = None,
        agent_id: str | Sequence[str] | None = None,
        status: str | Sequence[str] | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        if self.actor.role not in _VIEWER_ROLES:
            raise PermissionDenied(
                "Agent activity requires sales_manager or above.",
            )
        from src.agents.registry import get as _get_agent
        from src.agents.registry import resolve_agent_id as _resolve_agent_id

        def _display_name(raw_agent_id: str) -> str:
            rid = _resolve_agent_id(raw_agent_id)
            spec = _get_agent(rid) if rid else None
            return spec.name if spec else raw_agent_id

        if window_days < 1:
            window_days = 1
        if window_days > self.MAX_WINDOW_DAYS:
            window_days = self.MAX_WINDOW_DAYS
        limit = max(1, min(limit, 200))
        offset = max(0, offset)

        conds = [AgentDecision.org_id == self.org_id]
        if date_from or date_to:
            if date_from:
                conds.append(
                    AgentDecision.created_at
                    >= datetime.combine(date_from, time.min, tzinfo=UTC)
                )
            if date_to:
                conds.append(
                    AgentDecision.created_at
                    < datetime.combine(date_to, time.min, tzinfo=UTC)
                    + timedelta(days=1)
                )
        else:
            conds.append(
                AgentDecision.created_at
                >= datetime.now(UTC) - timedelta(days=window_days)
            )
        if agent_id:
            from src.agents.registry import decision_id_match_set
            wanted = [agent_id] if isinstance(agent_id, str) else list(agent_id)
            exact: list[str] = []
            prefixes: list[str] = []
            for one in wanted:
                e, p = decision_id_match_set(one)
                exact.extend(e)
                prefixes.extend(p)
            clauses = [AgentDecision.agent_id.in_(exact)] if exact else []
            clauses += [AgentDecision.agent_id.like(f"{p}.%") for p in prefixes]
            if clauses:
                conds.append(or_(*clauses) if len(clauses) > 1 else clauses[0])
        if status:
            raw = [status] if isinstance(status, str) else list(status)
            wanted: list[HitlStatus] = []
            for one in raw:
                try:
                    wanted.append(HitlStatus(one))
                except ValueError:
                    return {
                        "items": [], "total": 0,
                        "window_days": window_days, "limit": limit,
                        "offset": offset,
                    }
            if wanted:
                conds.append(AgentDecision.hitl_status.in_(wanted))

        total = int(
            (await self.session.execute(
                select(func.count(AgentDecision.id)).where(*conds)
            )).scalar_one() or 0
        )
        rows = (await self.session.execute(
            select(AgentDecision)
            .where(*conds)
            .order_by(AgentDecision.created_at.desc())
            .limit(limit)
            .offset(offset)
        )).scalars().all()

        names = await self._resolve_entity_names(list(rows))
        items = [
            {
                "id": str(r.id),
                "agent_id": r.agent_id,
                "agent_name": _display_name(r.agent_id),
                "triggered_by": r.triggered_by,
                "input_summary": run_summary_label(
                    r.input_summary,
                    entity_type=r.linked_entity_type,
                    entity_name=names.get(
                        (r.linked_entity_type or "", r.linked_entity_id)
                    ),
                ),
                "hitl_status": r.hitl_status.value,
                "latency_ms": r.latency_ms,
                "llm_provider": r.llm_provider,
                "llm_cost_usd": str(r.llm_cost_usd) if r.llm_cost_usd is not None else None,
                "model_name": r.model_name,
                "linked_entity_type": r.linked_entity_type,
                "linked_entity_id": str(r.linked_entity_id) if r.linked_entity_id else None,
                "created_at": r.created_at.isoformat(),
            }
            for r in rows
        ]
        return {
            "items": items,
            "total": total,
            "window_days": window_days,
            "limit": limit,
            "offset": offset,
        }

    async def org_summary(self, *, window_days: int = 30) -> list[dict[str, Any]]:
        from src.agents.registry import all_agent_ids
        from src.core.logging import get_logger
        log = get_logger(__name__)
        out: list[dict[str, Any]] = []
        for a in all_agent_ids():
            try:
                out.append(await self.summary_for_agent(a, window_days=window_days))
            except PermissionDenied:
                raise
            except Exception as exc:
                log.warning(
                    "agent_telemetry.row_failed",
                    agent_id=a, error=str(exc),
                )
                out.append({
                    "agent_id": a,
                    "window_days": window_days,
                    "error": f"telemetry query failed: {exc!s}"[:300],
                    "invocations": None,
                    "acceptance_rate": None,
                    "override_rate": None,
                    "reject_rate": None,
                    "avg_confidence": None,
                    "p50_latency_ms": None,
                    "p95_latency_ms": None,
                    "total_cost_usd": "0.00",
                    "by_provider": {},
                })
        return out

    async def usage_series(self, *, window_days: int = 30) -> dict[str, Any]:
        if self.actor.role not in _VIEWER_ROLES:
            raise PermissionDenied(
                "Agent telemetry requires sales_manager or above.",
            )
        window_days = max(1, min(int(window_days), self.MAX_WINDOW_DAYS))
        by_hour = window_days <= 2
        unit = "hour" if by_hour else "day"

        now = datetime.now(UTC)
        start = now - timedelta(days=window_days)
        start = start.replace(minute=0, second=0, microsecond=0)
        if not by_hour:
            start = start.replace(hour=0)

        bucket = func.date_trunc(unit, AgentDecision.created_at).label("bucket")
        rows = (
            await self.session.execute(
                select(
                    bucket,
                    func.count(AgentDecision.id).label("runs"),
                    func.coalesce(func.sum(AgentDecision.llm_cost_usd), 0).label("cost"),
                )
                .where(AgentDecision.org_id == self.org_id)
                .where(AgentDecision.created_at >= start)
                .group_by(bucket)
                .order_by(bucket)
            )
        ).all()
        found = {r.bucket: r for r in rows}

        step = timedelta(hours=1) if by_hour else timedelta(days=1)
        points: list[dict[str, Any]] = []
        t = start
        while t <= now:
            hit = found.get(t)
            points.append({
                "ts": t.isoformat(),
                "runs": int(hit.runs) if hit else 0,
                "cost_usd": str(Decimal(hit.cost)) if hit else "0",
            })
            t += step

        return {
            "window_days": window_days,
            "bucket": unit,
            "points": points,
            "total_runs": sum(p["runs"] for p in points),
            "total_cost_usd": str(sum((Decimal(p["cost_usd"]) for p in points), Decimal("0"))),
        }
