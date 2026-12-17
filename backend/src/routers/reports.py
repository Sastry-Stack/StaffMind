
from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import UTC, datetime, time
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Query

from src.core.config import get_settings
from src.core.deps import CurrentActor, DbSession
from src.core.exceptions import PermissionDenied
from src.models.opportunity import CloseOutcome
from src.services import revenue_formulas as rf
from src.services.booked_amount import booked_amount

from src.services.opportunity_service import (
    UNASSIGNED_REGION_ID,
    UNASSIGNED_REGION_NAME,
    OpportunityService,
)

router = APIRouter(prefix="/api/v1/reports", tags=["reports"])

_REPORT_VIEWER_ROLES: frozenset[str] = frozenset({
    "sales_manager", "sales_ops", "marketing_lead", "exec",
    "org_admin", "super_admin", "delivery_pmo_user",
})


def _gate_reports(actor: CurrentActor) -> None:
    if actor.role not in _REPORT_VIEWER_ROLES:
        raise PermissionDenied(
            "Management reports require a leadership, ops, or admin role.",
            details={"actor_role": actor.role, "required_any_of": sorted(_REPORT_VIEWER_ROLES)},
        )


async def _scoped_opportunities(
    svc: OpportunityService,
    *,
    closed: bool | None = None,
    **filters: Any,
) -> list:
    items: list = []
    offset = 0
    while True:
        batch, total = await svc.list(limit=1000, offset=offset, **filters)
        items.extend(batch)
        offset += len(batch)
        if not batch or offset >= total:
            break
    if closed is None:
        return items
    if closed is True:
        return [o for o in items if o.close_outcome is not None]
    return [o for o in items if o.close_outcome is None]


async def _fiscal_start_month(session, actor) -> int:
    from src.services.org_settings_service import OrgSettingsService

    s = await OrgSettingsService(session, actor).get_settings()
    return int(s.fiscal_year_start_month or 1)


@router.get("/fiscal-year-range")
async def fiscal_year_range(
    actor: CurrentActor,
    session: DbSession,
) -> dict:
    from src.services.target_forecast_service import ForecastService

    return await ForecastService(session, actor).fiscal_year_range()


@router.get("/leaderboard")
async def leaderboard(
    actor: CurrentActor,
    session: DbSession,
    fiscal_year: Annotated[
        int | None,
        Query(ge=2020, le=2100, description="Defaults to the current fiscal year if omitted."),
    ] = None,
) -> dict:
    _gate_reports(actor)
    from sqlalchemy import select as _select

    from src.models.user import User
    from src.services.revenue_guards import fiscal_year_and_period

    svc = OpportunityService(session, actor)
    opps = await _scoped_opportunities(svc)
    now = datetime.now(UTC)
    start_month = await _fiscal_start_month(session, actor)
    current_fy = fiscal_year or fiscal_year_and_period(now, start_month)[0]

    won_tcv: dict[str, Decimal] = defaultdict(lambda: Decimal("0"))
    provisional_tcv: dict[str, Decimal] = defaultdict(lambda: Decimal("0"))
    won_count: dict[str, int] = defaultdict(int)
    provisional_count: dict[str, int] = defaultdict(int)
    lost_count: dict[str, int] = defaultdict(int)
    seen_owners: set = set()
    for o in opps:
        if o.owner_user_id is None:
            continue
        seen_owners.add(o.owner_user_id)
        if (
            o.close_outcome_at
            and fiscal_year_and_period(o.close_outcome_at, start_month)[0]
            == current_fy
        ):
            tcv = booked_amount(o).amount or Decimal("0")
            owner_str = str(o.owner_user_id)
            if o.close_outcome == CloseOutcome.WON:
                won_tcv[owner_str] += tcv
                won_count[owner_str] += 1
            elif o.close_outcome == CloseOutcome.WON_PROVISIONAL:
                provisional_tcv[owner_str] += tcv
                provisional_count[owner_str] += 1
            elif o.close_outcome == CloseOutcome.LOST:
                lost_count[owner_str] += 1

    names: dict[str, str] = {}
    region_names: dict[str, str | None] = {}
    if seen_owners:
        rows = (
            await session.execute(
                _select(
                    User.id, User.first_name, User.last_name, User.region_id
                ).where(User.id.in_(seen_owners))
            )
        ).all()
        for r in rows:
            full = f"{r[1]} {r[2]}".strip() or str(r[0])
            names[str(r[0])] = full
            region_names[str(r[0])] = None
        region_ids = {r[3] for r in rows if r[3] is not None}
        if region_ids:
            from src.models.region import Region as RegionModel

            r_rows = (
                await session.execute(
                    _select(RegionModel.id, RegionModel.name).where(
                        RegionModel.id.in_(region_ids)
                    )
                )
            ).all()
            r_by_id = {rr[0]: rr[1] for rr in r_rows}
            for r in rows:
                if r[3] is not None:
                    region_names[str(r[0])] = r_by_id.get(r[3])

    from src.models.sales_pairing import SalesPairing

    pair_label_by_sales: dict[str, list[str]] = defaultdict(list)
    if seen_owners:
        pair_rows = (
            await session.execute(
                _select(
                    SalesPairing.sales_user_id,
                    User.first_name,
                    User.last_name,
                )
                .join(User, User.id == SalesPairing.pre_sales_user_id)
                .where(SalesPairing.org_id == actor.org_id)
                .where(SalesPairing.is_active.is_(True))
                .where(SalesPairing.sales_user_id.in_(seen_owners))
            )
        ).all()
        seen_names: dict[str, set] = defaultdict(set)
        for sid, fn, ln in pair_rows:
            nm = (f"{fn or ''} {ln or ''}".strip())
            sid_str = str(sid)
            if nm and nm not in seen_names[sid_str]:
                seen_names[sid_str].add(nm)
                pair_label_by_sales[sid_str].append(nm)

    leaderboard_rows: list[dict] = []
    for owner_str in seen_owners:
        owner_key = str(owner_str)
        wins = won_count.get(owner_key, 0)
        losses = lost_count.get(owner_key, 0)
        total = wins + losses
        win_rate = round(100.0 * wins / total, 1) if total > 0 else 0.0
        pair_names = pair_label_by_sales.get(owner_key, [])
        leaderboard_rows.append({
            "id": owner_key,
            "name": names.get(owner_key, owner_key[:6]),
            "region": region_names.get(owner_key),
            "revenue": str(won_tcv.get(owner_key, Decimal("0"))),
            "provisional_revenue": str(provisional_tcv.get(owner_key, Decimal("0"))),
            "closed_won_count": wins,
            "closed_won_provisional_count": provisional_count.get(owner_key, 0),
            "closed_lost_count": losses,
            "win_rate": win_rate,
            "avatar": "".join(p[:1] for p in names.get(owner_key, "").split()[:2]).upper(),
            "pre_sales_credit": ", ".join(pair_names) if pair_names else None,
        })

    leaderboard_rows.sort(key=lambda r: float(r["revenue"]), reverse=True)
    return {
        "leaderboard": leaderboard_rows[:25],
        "fiscal_year": current_fy,
    }


@router.get("/sales-leader-dashboard")
async def sales_leader_dashboard(
    actor: CurrentActor,
    session: DbSession,
    fiscal_year: int | None = Query(default=None, ge=2000, le=2100),
    quarter: int | None = Query(default=None, ge=1, le=4),
) -> dict:
    _gate_reports(actor)
    svc = OpportunityService(session, actor)
    opps = await _scoped_opportunities(svc)

    pipeline_by_stage: dict[str, Decimal] = defaultdict(lambda: Decimal("0"))
    counts_by_stage: dict[str, int] = defaultdict(int)
    at_risk: list[dict] = []
    needs_attention: dict[str, dict] = {}
    stall_days = get_settings().STALE_STAGE_SLA_DAYS_DEVELOPING
    pipeline_total = Decimal("0")
    weighted_pipeline = Decimal("0")
    achieved_total = Decimal("0")
    provisional_total = Decimal("0")
    now = datetime.now(UTC)
    from src.services.revenue_guards import fiscal_year_and_period

    start_month = await _fiscal_start_month(session, actor)
    current_fy = fiscal_year or fiscal_year_and_period(now, start_month)[0]

    from src.services.target_forecast_service import TargetService
    tsvc = TargetService(session, actor)
    targets = await tsvc.list_targets(fiscal_year=current_fy)
    level_rows, _level = rf.select_target_level(targets)
    reporting_currency = level_rows[0].currency if level_rows else "USD"

    from src.services.fx_rate_service import FxRateService

    fx: FxRateService | None = None
    fx_indicative = False

    async def _to_reporting(amount: Decimal, ccy: str | None) -> Decimal:
        nonlocal fx, fx_indicative
        if amount == 0 or not ccy or ccy == reporting_currency:
            return amount
        if fx is None:
            fx = FxRateService(session, actor)
        converted, flag = await fx.convert(
            amount=amount, from_currency=ccy, to_currency=reporting_currency
        )
        fx_indicative = fx_indicative or flag
        return converted

    by_month_expected: dict[str, Decimal] = defaultdict(lambda: Decimal("0"))
    by_month_weighted: dict[str, Decimal] = defaultdict(lambda: Decimal("0"))

    for o in opps:
        tcv = await _to_reporting(o.tcv_amount or Decimal("0"), o.tcv_currency)
        if o.close_outcome is None:
            pipeline_by_stage[o.stage.value] += tcv
            counts_by_stage[o.stage.value] += 1
            pipeline_total += tcv
            weighted_pipeline += rf.weighted_pipeline([(tcv, o.probability_pct)])
            if o.expected_close_date is not None:
                bucket = o.expected_close_date.strftime("%Y-%m")
                by_month_expected[bucket] += tcv
                by_month_weighted[bucket] += rf.weighted_pipeline([(tcv, o.probability_pct)])
            is_strict_at_risk = o.heat.value in ("comatose", "cold") and o.has_promise
            if is_strict_at_risk:
                at_risk.append({
                    "id": str(o.id), "short_id": o.short_id, "name": o.name,
                    "stage": o.stage.value, "heat": o.heat.value,
                    "tcv": str(o.tcv_amount or Decimal("0")),
                    "currency": o.tcv_currency,
                })

            days_in_stage = (now - o.stage_changed_at).days if o.stage_changed_at else 0
            reason: str | None = None
            if is_strict_at_risk:
                reason = "at_risk"
            elif days_in_stage > stall_days:
                reason = "stalled"
            elif o.heat.value in ("comatose", "cold"):
                reason = "cold"
            if reason is not None:
                needs_attention[str(o.id)] = {
                    "id": str(o.id), "short_id": o.short_id, "name": o.name,
                    "stage": o.stage.value, "heat": o.heat.value,
                    "tcv": str(o.tcv_amount or Decimal("0")),
                    "currency": o.tcv_currency,
                    "days_in_stage": days_in_stage, "reason": reason,
                }
        elif o.close_outcome in (CloseOutcome.WON, CloseOutcome.WON_PROVISIONAL):
            if o.close_outcome_at is not None:
                closed_fy, closed_period = fiscal_year_and_period(
                    o.close_outcome_at, start_month
                )
                in_quarter = (
                    quarter is None or ((closed_period - 1) // 3 + 1) == quarter
                )
                if closed_fy == current_fy and in_quarter:
                    booked = booked_amount(o)
                    booked_tcv = await _to_reporting(
                        booked.amount or Decimal("0"), booked.currency
                    )
                    if o.close_outcome == CloseOutcome.WON:
                        achieved_total += booked_tcv
                    else:
                        provisional_total += booked_tcv

    closed_won_count = sum(1 for o in opps if o.close_outcome == CloseOutcome.WON)
    closed_won_provisional_count = sum(
        1 for o in opps if o.close_outcome == CloseOutcome.WON_PROVISIONAL
    )
    closed_lost_count = sum(1 for o in opps if o.close_outcome == CloseOutcome.LOST)
    closed_total = closed_won_count + closed_lost_count
    win_rate = round(100.0 * closed_won_count / closed_total, 1) if closed_total > 0 else 0.0

    target_total = sum(
        (t.target_amount for t in level_rows if t.target_amount is not None),
        Decimal("0"),
    )
    if quarter is not None:
        target_total = (target_total / Decimal(4)).quantize(Decimal("1"))

    pipeline_by_month: list[dict] = []
    for month in range(1, 13):
        key = f"{current_fy:04d}-{month:02d}"
        pipeline_by_month.append({
            "month": key,
            "expected": str(by_month_expected.get(key, Decimal("0"))),
            "weighted": str(by_month_weighted.get(key, Decimal("0"))),
        })

    stage_distribution = [
        {
            "stage": stage,
            "count": counts_by_stage.get(stage, 0),
            "tcv": str(pipeline_by_stage.get(stage, Decimal("0"))),
        }
        for stage in pipeline_by_stage.keys()
    ]

    teams_capture_stats = await _compute_lead_capture_stats(session, actor)

    return {
        "pipeline_by_stage": {k: str(v) for k, v in pipeline_by_stage.items()},
        "counts_by_stage": dict(counts_by_stage),
        "at_risk": at_risk[:20],
        "needs_attention": sorted(
            needs_attention.values(),
            key=lambda r: (
                {"at_risk": 0, "stalled": 1, "cold": 2}.get(r["reason"], 9),
                -float(r["tcv"] or 0),
            ),
        )[:20],
        "closed_won_count": closed_won_count,
        "closed_won_provisional_count": closed_won_provisional_count,
        "closed_lost_count": closed_lost_count,
        "total_open_opportunities": sum(counts_by_stage.values()),
        "currency": reporting_currency,
        "pipeline_total": str(pipeline_total),
        "target_total": str(target_total),
        "achieved_total": str(achieved_total),
        "provisional_total": str(provisional_total),
        "weighted_pipeline": str(weighted_pipeline),
        "win_rate": win_rate,
        "pipeline_by_month": pipeline_by_month,
        "stage_distribution": stage_distribution,
        "fiscal_year": current_fy,
        "quarter": quarter,
        "is_indicative": fx_indicative,
        "lead_capture_p50_ms": teams_capture_stats["p50"],
        "lead_capture_p95_ms": teams_capture_stats["p95"],
        "lead_capture_sample_count": teams_capture_stats["count"],
        "target_p95_ms": 30_000,
    }


async def _compute_lead_capture_stats(session, actor) -> dict:
    from datetime import timedelta

    from sqlalchemy import select as _select

    from src.models.lead import Lead

    since = datetime.now(UTC) - timedelta(days=30)
    stmt = (
        _select(Lead.capture_duration_ms)
        .where(Lead.org_id == actor.org_id)
        .where(Lead.is_deleted.is_(False))
        .where(Lead.capture_duration_ms.is_not(None))
        .where(Lead.created_at >= since)
    )
    from src.services.base import TenantScopedService
    _scope = TenantScopedService(session, actor)
    if _scope.is_region_scoped:
        stmt = stmt.where(_scope.region_predicate(Lead.region_id))

    rows = (await session.execute(stmt)).scalars().all()
    samples = sorted(int(r) for r in rows if r is not None)
    n = len(samples)
    if n == 0:
        return {"p50": None, "p95": None, "count": 0}

    def _percentile(p: float) -> int:
        idx = max(0, min(n - 1, int(round((p / 100.0) * (n - 1)))))
        return samples[idx]

    return {"p50": _percentile(50), "p95": _percentile(95), "count": n}


@router.get("/win-loss")
async def win_loss(actor: CurrentActor, session: DbSession) -> dict:
    from src.services.target_forecast_service import ForecastService

    svc = OpportunityService(session, actor)
    opps = await _scoped_opportunities(svc, closed=True)

    by_loss_reason: dict[str, int] = defaultdict(int)
    by_win_reason: dict[str, int] = defaultdict(int)
    by_competitor: dict[str, int] = defaultdict(int)
    won_count = 0
    won_provisional_count = 0
    lost_count = 0
    won_pairs: list = []
    prov_pairs: list = []
    lost_pairs: list = []
    for o in opps:
        booked = booked_amount(o)
        tcv = booked.amount or Decimal("0")
        if o.close_outcome == CloseOutcome.WON:
            won_count += 1
            won_pairs.append((tcv, booked.currency))
            for wr in (o.closed_won_reasons or []):
                by_win_reason[wr] += 1
        elif o.close_outcome == CloseOutcome.WON_PROVISIONAL:
            won_provisional_count += 1
            prov_pairs.append((tcv, booked.currency))
        else:
            lost_count += 1
            lost_pairs.append((tcv, booked.currency))
            if o.closed_lost_reason:
                by_loss_reason[o.closed_lost_reason.value] += 1
            if o.closed_lost_competitor:
                by_competitor[o.closed_lost_competitor] += 1

    fc = ForecastService(session, actor)
    won_tcv, f1 = await fc.sum_converted(won_pairs, "USD")
    won_provisional_tcv, f2 = await fc.sum_converted(prov_pairs, "USD")
    lost_tcv, f3 = await fc.sum_converted(lost_pairs, "USD")

    return {
        "won_count": won_count,
        "won_provisional_count": won_provisional_count,
        "lost_count": lost_count,
        "won_tcv_total": str(won_tcv),
        "won_provisional_tcv_total": str(won_provisional_tcv),
        "lost_tcv_total": str(lost_tcv),
        "currency": "USD",
        "fx_indicative": f1 or f2 or f3,
        "by_reason": dict(by_loss_reason),
        "by_loss_reason": dict(by_loss_reason),
        "by_win_reason": dict(by_win_reason),
        "win_reason_basis": "citations_not_deals",
        "by_competitor": dict(by_competitor),
    }


@router.get("/aging")
async def aging(actor: CurrentActor, session: DbSession) -> dict:
    svc = OpportunityService(session, actor)
    opps = await _scoped_opportunities(svc, closed=False)
    now = datetime.now(UTC)
    rows = []
    for o in opps:
        days = (now - o.stage_changed_at).days
        rows.append({
            "id": str(o.id), "short_id": o.short_id, "name": o.name,
            "stage": o.stage.value, "days_in_stage": days,
            "heat": o.heat.value, "owner_user_id": str(o.owner_user_id),
        })
    rows.sort(key=lambda r: r["days_in_stage"], reverse=True)
    return {"rows": rows}


@router.get("/goal-rollup")
async def goal_rollup(
    actor: CurrentActor,
    session: DbSession,
    dimension: str | None = Query(
        default=None,
        pattern="^(region|service_offering|account)$",
        description="When set, returns goal totals grouped by region, "
        "service_offering, or account instead of the per-goal rows.",
    ),
) -> dict:
    from src.services.goal_service import GoalService
    svc = GoalService(session, actor)
    goals, _ = await svc.list(limit=500)
    rows = []
    for g in goals:
        rollup = await svc.rollup(g.id)
        target = rollup.get("target", 0)
        att = rf.attainment(
            Decimal(str(rollup.get("won_to_date", 0) or 0)),
            Decimal(str(target or 0)),
        )
        pct = round(float(att) * 100, 1) if att is not None else None
        rows.append({
            "id": str(g.id),
            "name": g.name,
            "fiscal_year": g.fiscal_year,
            "status": g.status.value,
            "target_currency": g.target_currency,
            "target_tcv": str(g.target_tcv) if g.target_tcv else None,
            "won_to_date": str(rollup.get("won_to_date", 0)),
            "provisional_won": str(rollup.get("provisional_won", 0)),
            "in_pipeline": str(rollup.get("in_pipeline", 0)),
            "gap": str(rollup.get("gap", 0)),
            "attainment_pct": pct,
            "tagged_opportunities": rollup.get("tagged_opportunities", 0),
            "_goal_account_id": str(g.account_id) if g.account_id else None,
        })

    if dimension is None:
        for r in rows:
            r.pop("_goal_account_id", None)
        return {"goals": rows, "count": len(rows)}

    goal_by_id = {str(g.id): g for g in goals}

    if dimension == "account":
        return await _goal_rollup_by_account(session, actor, goal_by_id, rows)
    if dimension == "region":
        return await _goal_rollup_by_axis(
            session, actor, goal_by_id, rows, axis="region",
        )
    return await _goal_rollup_by_axis(
        session, actor, goal_by_id, rows, axis="service_offering",
    )


async def _goal_rollup_by_account(
    session, actor, goal_by_id: dict, goal_rows: list[dict]
) -> dict:
    from sqlalchemy import select as _select

    from src.models.account import Account

    by_acct: dict[str, dict] = {}
    for r in goal_rows:
        acct_id = r.get("_goal_account_id")
        if not acct_id:
            continue
        bucket = by_acct.setdefault(acct_id, {
            "account_id": acct_id,
            "account_name": None,
            "target_total": Decimal("0"),
            "achieved_total": Decimal("0"),
            "won_total": Decimal("0"),
            "in_pipeline": Decimal("0"),
            "gap": Decimal("0"),
            "goals_count": 0,
        })
        if r["target_tcv"]:
            bucket["target_total"] += Decimal(r["target_tcv"])
        bucket["achieved_total"] += Decimal(r["won_to_date"]) + Decimal(r["provisional_won"])
        bucket["won_total"] += Decimal(r["won_to_date"])
        bucket["in_pipeline"] += Decimal(r["in_pipeline"])
        bucket["gap"] += Decimal(r["gap"])
        bucket["goals_count"] += 1

    if by_acct:
        from uuid import UUID as _UUID
        ids = [_UUID(k) for k in by_acct.keys()]
        rows = (
            await session.execute(
                _select(Account.id, Account.name).where(Account.id.in_(ids))
            )
        ).all()
        names = {str(rid): rname for rid, rname in rows}
        for acct_id, bucket in by_acct.items():
            bucket["account_name"] = names.get(acct_id)

    out: list[dict] = []
    for bucket in by_acct.values():
        target = bucket["target_total"]
        achieved = bucket["achieved_total"]
        att = rf.attainment(bucket["won_total"], target)
        pct = round(float(att) * 100, 1) if att is not None else None
        out.append({
            "account_id": bucket["account_id"],
            "account_name": bucket["account_name"],
            "target_total": str(target),
            "achieved_total": str(achieved),
            "in_pipeline": str(bucket["in_pipeline"]),
            "gap": str(bucket["gap"]),
            "attainment_pct": pct,
            "goals_count": bucket["goals_count"],
        })
    out.sort(key=lambda r: float(r["in_pipeline"]), reverse=True)
    return {"dimension": "account", "rows": out, "count": len(out)}


async def _goal_rollup_by_axis(
    session, actor, goal_by_id: dict, goal_rows: list[dict], *, axis: str
) -> dict:
    from sqlalchemy import select as _select

    from src.models.goal import OpportunityGoalTag
    from src.models.opportunity import CloseOutcome

    svc = OpportunityService(session, actor)
    visible_opps = await _scoped_opportunities(svc)
    opp_by_id = {o.id: o for o in visible_opps}

    visible_goal_uuids = [g.id for g in goal_by_id.values()]
    if not visible_goal_uuids or not opp_by_id:
        return {"dimension": axis, "rows": [], "count": 0}

    tag_rows = (
        await session.execute(
            _select(OpportunityGoalTag.goal_id, OpportunityGoalTag.opportunity_id)
            .where(OpportunityGoalTag.goal_id.in_(visible_goal_uuids))
        )
    ).all()

    by_axis: dict[str, dict] = {}
    per_goal_axis_keys: dict[str, set] = defaultdict(set)
    per_goal_axis_opps: dict[tuple[str, str], list] = defaultdict(list)
    for goal_id, opp_id in tag_rows:
        opp = opp_by_id.get(opp_id)
        if opp is None:
            continue
        if axis == "region":
            key = str(opp.region_id) if opp.region_id else UNASSIGNED_REGION_ID
        else:
            key = str(opp.service_offering_id) if opp.service_offering_id else None
        if key is None:
            continue
        per_goal_axis_keys[str(goal_id)].add(key)
        per_goal_axis_opps[(str(goal_id), key)].append(opp)

    for (gid, key), opps in per_goal_axis_opps.items():
        bucket = by_axis.setdefault(key, {
            "target_total": Decimal("0"),
            "achieved_total": Decimal("0"),
            "in_pipeline": Decimal("0"),
            "goals_count": set(),
            "opportunities_count": 0,
        })
        bucket["goals_count"].add(gid)
        goal = goal_by_id.get(gid)
        if goal is not None and goal.target_tcv is not None:
            n_axis = max(1, len(per_goal_axis_keys.get(gid, {key})))
            bucket["target_total"] += goal.target_tcv / Decimal(n_axis)
        for o in opps:
            bucket["opportunities_count"] += 1
            if o.close_outcome == CloseOutcome.WON:
                booked_amt = booked_amount(o).amount
                if booked_amt is not None:
                    bucket["achieved_total"] += booked_amt
            elif o.close_outcome is None and o.has_promise:
                if o.tcv_amount is not None:
                    bucket["in_pipeline"] += rf.weighted_pipeline([(o.tcv_amount, o.probability_pct)])

    name_map: dict[str, str] = {}
    if by_axis:
        from uuid import UUID as _UUID
        ids = [_UUID(k) for k in by_axis if k != UNASSIGNED_REGION_ID]
        if axis == "region":
            from src.models.region import Region
            rows = (
                await session.execute(
                    _select(Region.id, Region.name).where(Region.id.in_(ids))
                )
            ).all()
        else:
            from src.models.service_offering import ServiceOffering
            rows = (
                await session.execute(
                    _select(ServiceOffering.id, ServiceOffering.name).where(
                        ServiceOffering.id.in_(ids)
                    )
                )
            ).all()
        name_map = {str(rid): rname for rid, rname in rows}

    out: list[dict] = []
    for key, bucket in by_axis.items():
        target = bucket["target_total"]
        achieved = bucket["achieved_total"]
        in_pipe = bucket["in_pipeline"]
        gap = rf.gap(target, achieved)
        att = rf.attainment(achieved, target)
        pct = round(float(att) * 100, 1) if att is not None else None
        if axis == "region":
            row = {
                "region_id": key,
                "region_name": (
                    UNASSIGNED_REGION_NAME
                    if key == UNASSIGNED_REGION_ID
                    else name_map.get(key)
                ),
            }
        else:
            row = {
                "service_offering_id": key,
                "name": name_map.get(key),
            }
        row.update({
            "target_total": str(target),
            "achieved_total": str(achieved),
            "in_pipeline": str(in_pipe),
            "gap": str(gap),
            "attainment_pct": pct,
            "goals_count": len(bucket["goals_count"]),
            "opportunities_count": bucket["opportunities_count"],
        })
        out.append(row)
    out.sort(key=lambda r: float(r["in_pipeline"]), reverse=True)
    return {"dimension": axis, "rows": out, "count": len(out)}


@router.get("/multi-currency-rollup")
async def multi_currency_rollup(
    actor: CurrentActor, session: DbSession,
    base_currency: str = Query(
        default="USD",
        min_length=3, max_length=3, pattern="^[A-Z]{3}$",
    ),
) -> dict:
    from src.core.exceptions import DegradedMode
    from src.services.fx_rate_service import FxRateService
    svc = OpportunityService(session, actor)
    opps = await _scoped_opportunities(svc)
    fx = FxRateService(session, actor)
    try:
        snap = await fx.current()
    except DegradedMode as exc:
        return {
            "base_currency": base_currency.upper(),
            "error": str(exc.message),
            "cumulative": "0",
            "by_currency": {},
        }
    cumulative = Decimal("0")
    by_currency: dict[str, Decimal] = {}
    is_indicative = snap.is_stale or snap.is_mock
    for o in opps:
        if o.tcv_amount is None:
            continue
        converted, _ = await fx.convert(
            amount=o.tcv_amount,
            from_currency=o.tcv_currency,
            to_currency=base_currency,
        )
        cumulative += converted
        by_currency[o.tcv_currency] = (
            by_currency.get(o.tcv_currency, Decimal("0")) + o.tcv_amount
        )
    return {
        "base_currency": base_currency.upper(),
        "cumulative": str(cumulative),
        "by_currency": {k: str(v) for k, v in by_currency.items()},
        "fx_snapshot_date": snap.on.isoformat(),
        "is_indicative": is_indicative,
        "is_mock_rates": snap.is_mock,
    }


@router.get("/sister-companies")
async def sister_company_dashboard(actor: CurrentActor, session: DbSession) -> dict:
    from src.services.sister_company_service import SisterCompanyService
    svc = SisterCompanyService(session, actor)
    rows = await svc.dashboard_rows()
    return {"rows": rows, "count": len(rows)}


@router.get("/bob-cockpit")
async def bob_cockpit(
    actor: CurrentActor,
    session: DbSession,
    fiscal_year: int | None = Query(
        default=None,
        ge=2020,
        le=2100,
        description="Defaults to the current calendar year if omitted.",
    ),
    region_id: Annotated[
        str | None,
        Query(
            description=(
                'Narrow the WHOLE page to one region. Pass "unassigned" '
                "for the deals that carry no region -- on the production "
                "book that is the majority of them, not an edge case."
            ),
        ),
    ] = None,
    service_offering_id: Annotated[
        uuid.UUID | None,
        Query(description="Narrow the WHOLE page to one service offering."),
    ] = None,
) -> dict:
    _gate_reports(actor)
    from sqlalchemy import or_
    from sqlalchemy import select as _select
    from sqlalchemy.orm import aliased

    from src.models.region import Region as RegionModel
    from src.models.service_offering import ServiceOffering
    from src.models.target_bob_forecast import BobSnapshot
    from src.models.user import User
    from src.services.revenue_guards import fiscal_year_and_period, fiscal_year_bounds
    from src.services.target_forecast_service import ForecastService, TargetService

    now = datetime.now(UTC)
    start_month = await _fiscal_start_month(session, actor)
    fy = fiscal_year or fiscal_year_and_period(now, start_month)[0]

    fc_svc = ForecastService(session, actor)
    cum = await fc_svc.cumulative_forecast(
        fiscal_year=fy, region_id=region_id,
        service_offering_id=service_offering_id,
    )
    target_total: Decimal = cum["target"]
    forecast_total: Decimal = cum["in_pipeline_weighted"]
    won_total: Decimal = cum["won_to_date"]

    runrate = await fc_svc.booked_revenue_runrate(
        fiscal_year=fy, region_id=region_id,
        service_offering_id=service_offering_id,
    )
    monthly_runrate = [
        {"month": k, "won": str(v)}
        for k, v in sorted(runrate["by_month"].items())
    ]

    fy_start, fy_end = fiscal_year_bounds(fy, start_month)
    bob_stmt = (
        _select(BobSnapshot)
        .where(BobSnapshot.org_id == actor.org_id)
        .where(BobSnapshot.period_start >= fy_start)
        .where(BobSnapshot.period_end <= fy_end)
    )
    from src.services.base import TenantScopedService
    _bob_scope = TenantScopedService(session, actor)
    if _bob_scope.is_region_scoped:
        sp_alias = aliased(User)
        bob_stmt = bob_stmt.outerjoin(
            sp_alias,
            (sp_alias.id == BobSnapshot.salesperson_user_id)
            & (sp_alias.org_id == actor.org_id),
        ).where(
            or_(
                BobSnapshot.salesperson_user_id.is_(None),
                _bob_scope.region_predicate(sp_alias.region_id),
            )
        )
    bob_rows = list((await session.execute(bob_stmt)).scalars().all())

    currency = cum["reporting_currency"]
    fx_flags: list[bool] = [bool(cum["fx_indicative"])]

    bob_total, _fxb = await fc_svc.sum_converted(
        [(b.bob_amount, b.currency) for b in bob_rows], currency
    )
    fx_flags.append(_fxb)
    bob_snapshot_at = (
        max((b.snapshot_at for b in bob_rows), default=None)
        if bob_rows else None
    )
    is_indicative = len(bob_rows) == 0

    target_absent = target_total <= 0
    gap = rf.gap(target_total, won_total)
    attainment = rf.attainment(won_total, target_total)
    attainment_pct = float(attainment * 100) if attainment is not None else None
    coverage_x = cum["coverage"]
    target_scope_note = None
    if target_absent and _bob_scope.is_region_scoped:
        target_scope_note = (
            "No target is set for the regions you can access, so attainment, "
            "gap and coverage are not shown. A company-wide plan cannot be "
            "divided by region, and showing it next to your regions' bookings "
            "would read as underachievement."
        )
    won_provisional_total: Decimal = cum["won_provisional"]

    tgt_svc = TargetService(session, actor)
    targets = await tgt_svc.list_targets(fiscal_year=fy)
    salesperson_ids: set = {
        t.salesperson_user_id for t in targets if t.salesperson_user_id is not None
    }
    for b in bob_rows:
        if b.salesperson_user_id is not None:
            salesperson_ids.add(b.salesperson_user_id)

    user_names = await tgt_svc.resolve_user_names(salesperson_ids)

    from src.models.sales_pairing import SalesPairing

    pair_label_by_sales: dict = defaultdict(list)
    if salesperson_ids:
        pair_rows = (
            await session.execute(
                _select(
                    SalesPairing.sales_user_id,
                    User.first_name,
                    User.last_name,
                )
                .join(User, User.id == SalesPairing.pre_sales_user_id)
                .where(SalesPairing.org_id == actor.org_id)
                .where(SalesPairing.is_active.is_(True))
                .where(SalesPairing.sales_user_id.in_(salesperson_ids))
            )
        ).all()
        seen: dict = defaultdict(set)
        for sid, fn, ln in pair_rows:
            name = (f"{fn or ''} {ln or ''}".strip())
            if name and name not in seen[sid]:
                seen[sid].add(name)
                pair_label_by_sales[sid].append(name)

    by_salesperson: list = []
    for sp_id in salesperson_ids:
        sp_cum = await fc_svc.cumulative_forecast(
            fiscal_year=fy, salesperson_user_id=sp_id, region_id=region_id,
            service_offering_id=service_offering_id,
        )
        sp_bob, _fxsp = await fc_svc.sum_converted(
            [
                (b.bob_amount, b.currency)
                for b in bob_rows
                if b.salesperson_user_id == sp_id
            ],
            sp_cum["reporting_currency"],
        )
        fx_flags.append(_fxsp)
        sp_target = sp_cum["target"]
        sp_won = sp_cum["won_to_date"]
        sp_forecast = sp_cum["in_pipeline_weighted"]
        sp_gap = rf.gap(sp_target, sp_won)
        fx_flags.append(bool(sp_cum["fx_indicative"]))
        pair_names = pair_label_by_sales.get(sp_id, [])
        by_salesperson.append({
            "salesperson_user_id": str(sp_id),
            "name": user_names.get(str(sp_id), str(sp_id)),
            "target": str(sp_target),
            "bob": str(sp_bob),
            "forecast": str(sp_forecast),
            "won": str(sp_won),
            "won_provisional": str(sp_cum["won_provisional"]),
            "gap": str(sp_gap),
            "currency": sp_cum["reporting_currency"],
            "pre_sales_pair_name": ", ".join(pair_names) if pair_names else None,
        })
    by_salesperson.sort(key=lambda r: float(r["target"]), reverse=True)

    opp_svc = OpportunityService(session, actor)
    fy_from = datetime.combine(fy_start, time.min, tzinfo=UTC)
    fy_to = datetime.combine(fy_end, time.min, tzinfo=UTC)
    visible_opps = [
        *await _scoped_opportunities(
            opp_svc, outcome_from=fy_from, outcome_to=fy_to, region_id=region_id,
            service_offering_id=service_offering_id,
        ),
        *await _scoped_opportunities(
            opp_svc, open_only=True, close_from=fy_start, close_to=fy_end,
            region_id=region_id, service_offering_id=service_offering_id,
        ),
    ]

    if region_id is not None:
        level_targets = [
            t for t in targets
            if getattr(t, "region_id", None) is not None
            and str(t.region_id) == str(region_id)
        ]
        target_level = "region"
    else:
        level_targets, target_level = rf.select_target_level(targets)
    if service_offering_id is not None:
        level_targets = [
            t for t in level_targets
            if str(getattr(t, "service_offering_id", None)) == str(service_offering_id)
        ]
    target_by_offering: dict = defaultdict(list)
    for t in level_targets:
        if t.service_offering_id is not None:
            target_by_offering[t.service_offering_id].append(
                (t.target_amount, t.currency)
            )
    bob_by_offering: dict = defaultdict(list)
    for b in bob_rows:
        if b.service_offering_id is not None:
            bob_by_offering[b.service_offering_id].append(
                (b.bob_amount, b.currency)
            )
    won_by_offering: dict = defaultdict(list)
    prov_by_offering: dict = defaultdict(list)
    fc_by_offering: dict = defaultdict(list)
    for o in visible_opps:
        if o.service_offering_id is None:
            continue
        booked = booked_amount(o)
        if o.close_outcome == CloseOutcome.WON:
            won_by_offering[o.service_offering_id].append((booked.amount or Decimal("0"), booked.currency))
        elif o.close_outcome == CloseOutcome.WON_PROVISIONAL:
            prov_by_offering[o.service_offering_id].append((booked.amount or Decimal("0"), booked.currency))
        elif o.close_outcome is None and o.has_promise:
            tcv = o.tcv_amount or Decimal("0")
            fc_by_offering[o.service_offering_id].append(
                (rf.weighted_pipeline([(tcv, o.probability_pct)]), o.tcv_currency)
            )

    offering_ids = (
        set(target_by_offering) | set(bob_by_offering)
        | set(won_by_offering) | set(prov_by_offering) | set(fc_by_offering)
    )
    offering_names: dict = {}
    if offering_ids:
        orows = (
            await session.execute(
                _select(ServiceOffering.id, ServiceOffering.name).where(
                    ServiceOffering.id.in_(offering_ids)
                )
            )
        ).all()
        offering_names = {oid: oname for oid, oname in orows}

    by_service_offering: list = []
    for oid in offering_ids:
        o_target, f1 = await fc_svc.sum_converted(target_by_offering[oid], currency)
        o_bob, f2 = await fc_svc.sum_converted(bob_by_offering[oid], currency)
        o_fc, f3 = await fc_svc.sum_converted(fc_by_offering[oid], currency)
        o_won, f4 = await fc_svc.sum_converted(won_by_offering[oid], currency)
        o_prov, f5 = await fc_svc.sum_converted(prov_by_offering[oid], currency)
        fx_flags.extend([f1, f2, f3, f4, f5])
        o_gap = rf.gap(o_target, o_won)
        by_service_offering.append({
            "service_offering_id": str(oid),
            "name": offering_names.get(oid) or str(oid),
            "target": str(o_target),
            "bob": str(o_bob),
            "forecast": str(o_fc),
            "won": str(o_won),
            "won_provisional": str(o_prov),
            "gap": str(o_gap),
        })
    by_service_offering.sort(key=lambda r: float(r["target"]), reverse=True)

    region_by_user: dict = {}
    if salesperson_ids:
        rrows = (
            await session.execute(
                _select(User.id, User.region_id).where(User.id.in_(salesperson_ids))
            )
        ).all()
        region_by_user = {uid: rid for uid, rid in rrows}

    target_by_region: dict = defaultdict(list)
    for t in level_targets:
        if target_level == "region" and getattr(t, "region_id", None) is not None:
            target_by_region[t.region_id].append((t.target_amount, t.currency))
        elif target_level == "salesperson" and t.salesperson_user_id is not None:
            rid = region_by_user.get(t.salesperson_user_id)
            if rid is not None:
                target_by_region[rid].append((t.target_amount, t.currency))
    bob_by_region: dict = defaultdict(list)
    for b in bob_rows:
        if b.salesperson_user_id is None:
            continue
        rid = region_by_user.get(b.salesperson_user_id)
        if rid is None:
            continue
        bob_by_region[rid].append((b.bob_amount, b.currency))
    won_by_region: dict = defaultdict(list)
    prov_by_region: dict = defaultdict(list)
    fc_by_region: dict = defaultdict(list)
    for o in visible_opps:
        rid_key = o.region_id if o.region_id is not None else UNASSIGNED_REGION_ID
        booked = booked_amount(o)
        if o.close_outcome == CloseOutcome.WON:
            won_by_region[rid_key].append((booked.amount or Decimal("0"), booked.currency))
        elif o.close_outcome == CloseOutcome.WON_PROVISIONAL:
            prov_by_region[rid_key].append((booked.amount or Decimal("0"), booked.currency))
        elif o.close_outcome is None and o.has_promise:
            tcv = o.tcv_amount or Decimal("0")
            fc_by_region[rid_key].append(
                (rf.weighted_pipeline([(tcv, o.probability_pct)]), o.tcv_currency)
            )

    region_ids = (
        set(target_by_region) | set(bob_by_region)
        | set(won_by_region) | set(prov_by_region) | set(fc_by_region)
    )
    region_names: dict = {}
    real_region_ids = {r for r in region_ids if r != UNASSIGNED_REGION_ID}
    if real_region_ids:
        rgrows = (
            await session.execute(
                _select(RegionModel.id, RegionModel.name).where(
                    RegionModel.id.in_(real_region_ids)
                )
            )
        ).all()
        region_names = {rid: rname for rid, rname in rgrows}

    by_region: list = []
    for rid in region_ids:
        r_target, g1 = await fc_svc.sum_converted(target_by_region[rid], currency)
        r_bob, g2 = await fc_svc.sum_converted(bob_by_region[rid], currency)
        r_fc, g3 = await fc_svc.sum_converted(fc_by_region[rid], currency)
        r_won, g4 = await fc_svc.sum_converted(won_by_region[rid], currency)
        r_prov, g5 = await fc_svc.sum_converted(prov_by_region[rid], currency)
        fx_flags.extend([g1, g2, g3, g4, g5])
        r_gap = rf.gap(r_target, r_won)
        by_region.append({
            "region_id": str(rid),
            "name": (
                UNASSIGNED_REGION_NAME
                if rid == UNASSIGNED_REGION_ID
                else region_names.get(rid) or str(rid)
            ),
            "target": str(r_target),
            "bob": str(r_bob),
            "forecast": str(r_fc),
            "won": str(r_won),
            "won_provisional": str(r_prov),
            "gap": str(r_gap),
        })
    by_region.sort(key=lambda r: float(r["target"]), reverse=True)

    from src.services.revenue_actuals_service import RevenueActualsService

    actuals_total, actuals_indicative = await RevenueActualsService(
        session, actor
    ).total_for_fiscal_year(fy, to_currency=currency)
    actuals_variance = rf.actuals_vs_plan_variance(target_total, actuals_total)
    actuals_attainment = rf.attainment_actual(actuals_total, target_total)
    actuals_attainment_pct = (
        float(actuals_attainment * 100) if actuals_attainment is not None else None
    )

    return {
        "fiscal_year": fy,
        "currency": currency,
        "target_total": str(target_total),
        "target_scope_note": target_scope_note,
        "bob_total": str(bob_total),
        "forecast_total": str(forecast_total),
        "won_to_date_total": str(won_total),
        "actuals_total": str(actuals_total),
        "actuals_variance": str(actuals_variance),
        "actuals_attainment_pct": (
            round(actuals_attainment_pct, 1)
            if actuals_attainment_pct is not None else None
        ),
        "actuals_is_indicative": actuals_indicative,
        "actuals_source_note": (
            "Actuals are realized revenue from Delivery/PMO (feed + operator "
            "entries), keyed by opportunity x fiscal period. Separate ledger "
            "(RD §H); variance vs plan via the Formula Library."
        ),
        "gap": str(gap),
        "attainment_pct": (
            round(attainment_pct, 1) if attainment_pct is not None else None
        ),
        "coverage_x": str(coverage_x) if coverage_x is not None else None,
        "won_provisional_total": str(won_provisional_total),
        "forecast_basis": "rep_weighted_pipeline",
        "fx_indicative": any(fx_flags),
        "is_indicative": is_indicative,
        "bob_snapshot_at": (
            bob_snapshot_at.isoformat() if bob_snapshot_at else None
        ),
        "bob_source_note": (
            "BoB is sourced from Delivery PMO snapshots; StaffMind is read-only "
            "on this table per Iron Rule 3."
        ),
        "monthly_runrate": monthly_runrate,
        "period_start": cum["period_start"].isoformat(),
        "period_end": cum["period_end"].isoformat(),
        "by_salesperson": by_salesperson,
        "by_service_offering": by_service_offering,
        "by_region": by_region,
    }


