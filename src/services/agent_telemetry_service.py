"""Agent telemetry — aggregations from `agent_decisions` for AgentBuilder.

Spec: §06.18 AgentBuilder UI (telemetry tab), §06.20 acceptance gates.

For an org × agent × window: counts of invocations, acceptance %,
override %, average confidence, latency p50/p95, cost total. The
AgentBuilder UI calls this for each card; the auto-demote watchdog
(P3-WP-future) consumes it to demote GA → beta when thresholds slip.

Iron Rule 4: every query filters by self.org_id. agent_decisions rows
inherit tenancy; reads are scope-bound through the AgentDecisionService
listing pattern but the AGGREGATIONS are leadership-only (no row-level
filter beyond org).
"""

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
    # Sales rep can see their own usage but only via the per-user view
    # below — `org_summary` is leadership-only.
})


class AgentTelemetryService(TenantScopedService):
    #: RA4-M1 closure: hard cap on the telemetry window. Larger windows
    #: hit the perf trap (full table scan + in-memory percentile).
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
        # RA4-M1: bound window_days
        if window_days < 1:
            window_days = 1
        if window_days > self.MAX_WINDOW_DAYS:
            window_days = self.MAX_WINDOW_DAYS
        cutoff = datetime.now(UTC) - timedelta(days=window_days)

        # Counts. Match the agent's OWN id plus any dotted skill-run ids it
        # writes (embedded services log e.g. "deal_coach.assess") — without
        # this the specialists read a permanent false "0 runs" (registry keys
        # on AGT-codes; decisions key on the skill namespace).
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
        # Pending + NOT_REQUIRED excluded from acceptance/override denominators
        decided = n_approved + n_overridden + n_rejected
        # Only MEASURED latencies. Embedded-service decisions log latency_ms=0
        # (unmeasured); counting them would fake a 0 ms median now that their
        # rows are attributed here. None ⇒ "—" in the UI (honest absence).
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
        """Display names for the records a page of runs acted on.

        Batched: at most one small query per entity TYPE on the page, never one
        per row. Same shape as `_resolve_activity_names` in routers/activities.

        This exists because "lead c1528c1d" told the reader nothing — an id they
        cannot map to a name is no more useful than the JSON payload it replaced.
        The specific services (Deal Coach, the quote drafter) already write the
        name into their own summary; this does the same for every agent that
        goes through AgentBase and cannot.
        """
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

        # Org-scoped on every read: a decision row could in principle name a
        # record from elsewhere, and a name is still data.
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
        """Paginated feed of individual agent runs (AgentDecision rows).

        The Agent Ops "Activity" surface — pure observability over EXISTING
        rows, newest first, filterable by agent + HITL status over a rolling
        window. Leadership-only (org-wide activity is sensitive, same gate as
        `org_summary`). NEVER exposes `confidence` (H-3 / F-15: the score is
        3 uncalibrated constants and is not displayed anywhere).
        """
        if self.actor.role not in _VIEWER_ROLES:
            raise PermissionDenied(
                "Agent activity requires sales_manager or above.",
            )
        from src.agents.registry import get as _get_agent
        from src.agents.registry import resolve_agent_id as _resolve_agent_id

        def _display_name(raw_agent_id: str) -> str:
            # Resolve a dotted skill-run id ("deal_coach.assess") to its rostered
            # agent's friendly name; fall back to the raw id for unrostered ids.
            rid = _resolve_agent_id(raw_agent_id)
            spec = _get_agent(rid) if rid else None
            return spec.name if spec else raw_agent_id

        # Bound the window (RA4-M1) + pagination.
        if window_days < 1:
            window_days = 1
        if window_days > self.MAX_WINDOW_DAYS:
            window_days = self.MAX_WINDOW_DAYS
        limit = max(1, min(limit, 200))
        offset = max(0, offset)

        # An explicit range wins over the rolling window. Both bounds are
        # optional and independent: "everything since the 1st" and "everything
        # up to the 9th" are both legitimate asks, so neither implies the other.
        # `date_to` is INCLUSIVE of its whole day — a user picking the 9th means
        # up to the end of the 9th, not up to midnight at its start, which is
        # the classic off-by-a-day in a date-range filter.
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
            # One agent or several. A registry id also matches the dotted skill
            # runs it owns ("deal_coach" -> "deal_coach.assess"), the same
            # resolution the telemetry counts use — otherwise filtering to Deal
            # Coach would return nothing, because its rows are logged under the
            # skill namespace.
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
            # One status or several — "show me everything still needing review OR
            # already rejected" is a real question, and a single-value filter
            # could not ask it.
            raw = [status] if isinstance(status, str) else list(status)
            wanted: list[HitlStatus] = []
            for one in raw:
                try:
                    wanted.append(HitlStatus(one))
                except ValueError:
                    # Tolerate an unknown status by returning an empty page
                    # rather than 500ing on a bad enum value.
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
                # Humanised on read, in ONE place, so the feed and the export
                # cannot disagree — and given the record's NAME where we resolved
                # one, because an id is not something a reader can use.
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
                # NO confidence — H-3 / F-15.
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
        """One row per agent (registry walk). Leadership-only.

        RA4-H3 closure: never silently swallow per-agent exceptions
        (IR-8 violation in the prior version). Each agent's row is
        emitted with an `error` field if its query failed, instead of
        being dropped silently."""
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
        """Runs and model cost over time, bucketed in SQL. Leadership-only.

        Why this exists: the other reads on this service return ONE aggregate
        per agent for the whole window, so there was no way to draw a trend.
        The alternative was to page the activity feed and bucket in the browser,
        which this project does not do — it caps silently and cannot be trusted
        once the feed exceeds a page.

        Bucket size is chosen from the window and RETURNED, so the caller
        labels the axis from the response instead of guessing: a one-day window
        bucketed by day is a single bar, which is not a chart.

        Buckets with no activity are emitted as zeros rather than omitted. A
        gap-free axis is the point of a trend — dropping empty days would draw
        a busy line over a quiet fortnight.
        """
        if self.actor.role not in _VIEWER_ROLES:
            raise PermissionDenied(
                "Agent telemetry requires sales_manager or above.",
            )
        window_days = max(1, min(int(window_days), self.MAX_WINDOW_DAYS))
        by_hour = window_days <= 2
        unit = "hour" if by_hour else "day"

        now = datetime.now(UTC)
        # Align the floor to the bucket so the first bucket is whole.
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
