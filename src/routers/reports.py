"""Reports — Sales Leader Dashboard + Win/Loss + Account Health. Spec: §04.12.

Iron Rule 4 — opportunity reads route through `OpportunityService` so tenancy,
region, and restricted-partner scope apply uniformly (a sales_rep sees only
their region's pipeline; a restricted-partner only their allow-list). The
supporting lookups here (Region / Account / User / ServiceOffering /
BobSnapshot) are read directly and each filter `org_id` explicitly; extracting
a dedicated `ReportingService` to own that aggregation is tracked polish
(PP-H12) — no revenue math is re-derived (all totals go through the Formula
Library `rf.*`).
"""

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

# The unassigned-region sentinel lives with the query builder that has to
# understand it (SQL `IN` never matches NULL), so the filter and the
# breakdown label can never drift apart.
from src.services.opportunity_service import (
    UNASSIGNED_REGION_ID,
    UNASSIGNED_REGION_NAME,
    OpportunityService,
)

router = APIRouter(prefix="/api/v1/reports", tags=["reports"])

# Roles that may read management-level reports (leaderboard, sales-leader
# dashboard, BoB cockpit, etc.). sales_rep and restricted_partner are
# DELIBERATELY excluded — even though OpportunityService scopes the data,
# returning 200 with empty/scoped data confuses the security model. RBAC
# sweep (scripts/rbac_test_sweep.py) flagged this as gaps #3, #5, #6.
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
    """Helper — drain OpportunityService.list() page by page so we get the
    FULL visible population (no silent row cap — a capped drain understates
    every figure computed from it). Iron Rule 4 is enforced inside list().

    `closed=True` filters to closed only; `closed=False` filters to open;
    `closed=None` returns both.

    `**filters` are passed STRAIGHT THROUGH to `OpportunityService.list`,
    and are deliberately OPT-IN. Six of this helper's seven callers are
    un-windowed ON PURPOSE -- `win_loss` and `multi_currency_rollup` are
    all-time by design, `aging` is open-deals-only (a close_outcome_at
    window would empty it), `_goal_rollup_by_axis` is goal-scoped, and
    `sales_leader_dashboard` pins an all-time win rate. Narrowing the
    helper itself would silently change all of them; only `bob_cockpit`
    passes anything.
    """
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
    """The org's fiscal-year start month (rule 5 — all period math respects
    the org fiscal calendar, never bare calendar years)."""
    from src.services.org_settings_service import OrgSettingsService

    s = await OrgSettingsService(session, actor).get_settings()
    return int(s.fiscal_year_start_month or 1)


@router.get("/fiscal-year-range")
async def fiscal_year_range(
    actor: CurrentActor,
    session: DbSession,
) -> dict:
    """Which fiscal years this org has revenue data for.

    Feeds the ONE `FiscalPeriodPicker` (rule 12) on Forecast, Book of
    Business, Quota Attainment and Regional Performance. Those years were a
    hardcoded 2019 anchor in the frontend, measured once against one
    migration: it offered seven empty years to a book starting in 2022, and
    offered 2019 to an API that rejects anything under 2020 with a 422 --
    a choice that could only ever land on an error page.

    NOT role-gated beyond the usual actor resolution. The payload is four
    integers about the shape of the org's own data, it leaks no amounts, and
    gating it would leave the picker with nothing to fall back on for the
    very roles most likely to be narrowed. Region and ownership scope are
    still applied to the pipeline half, so a confined actor is not offered a
    year that exists only outside what they can read.
    """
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
    """Pass-2 FIX (FM-034 / B1): top N salespeople by closed-won TCV + win
    rate for the given fiscal year (defaults to current). Used by
    Reports → TeamLeaderboardPanel and Regional Performance (§E — shares the
    same FiscalPeriodPicker as the BoB cockpit it's joined against)."""
    _gate_reports(actor)
    from sqlalchemy import select as _select

    from src.models.user import User
    from src.services.revenue_guards import fiscal_year_and_period

    svc = OpportunityService(session, actor)
    opps = await _scoped_opportunities(svc)
    now = datetime.now(UTC)
    start_month = await _fiscal_start_month(session, actor)
    current_fy = fiscal_year or fiscal_year_and_period(now, start_month)[0]

    # Aggregate by owner_user_id over current FISCAL-year closes (rule 5 —
    # never a bare calendar year).
    # H-8 (CTO-REVIEW-V1): booked revenue AND win counts are FIRM wins only.
    # A rep's ungoverned "verbal win" must never inflate the leaderboard or
    # its win rate — provisional TCV/count are carried separately, labeled.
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
            # Every branch below is CLOSED, so the resolver is right for all
            # three: a win reports what it booked, a loss has no captured
            # amount and reports its estimate.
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

    # Resolve owner display names via batch user lookup.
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
        # Region names — one extra query.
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

    # V&R Closure #2 (FR-T-03) — shadow credit. Build a sales→[pre_sales names]
    # map so each leaderboard row can show the paired pre-sales person. The
    # underlying target/credit stays against the salesperson; this is a
    # read-only attribution line item.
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
            # H-8 — a rep's verbal (provisional) win is shown apart,
            # never inside booked revenue.
            "provisional_revenue": str(provisional_tcv.get(owner_key, Decimal("0"))),
            "closed_won_count": wins,
            "closed_won_provisional_count": provisional_count.get(owner_key, 0),
            "closed_lost_count": losses,
            "win_rate": win_rate,
            # Avatar — first letters from name; UI may compute its own.
            "avatar": "".join(p[:1] for p in names.get(owner_key, "").split()[:2]).upper(),
            # FR-T-03 — read-only shadow credit (V&R Closure #2). The
            # underlying revenue/win count stays against the salesperson.
            "pre_sales_credit": ", ".join(pair_names) if pair_names else None,
        })

    # Sort by revenue desc; cap to top 25.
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
    """Pipeline by stage + heat-map + at-risk + close-this-quarter.

    FIX-4 (FM-001..FM-010): also expose the headline KPIs the UI reads —
    pipeline_total, target_total, achieved_total, weighted_pipeline,
    win_rate, pipeline_by_month, stage_distribution. All computed from the
    same scoped opportunity set (Iron Rule 4).
    """
    _gate_reports(actor)
    svc = OpportunityService(session, actor)
    opps = await _scoped_opportunities(svc)

    pipeline_by_stage: dict[str, Decimal] = defaultdict(lambda: Decimal("0"))
    counts_by_stage: dict[str, int] = defaultdict(int)
    at_risk: list[dict] = []
    # Broader "needs attention" set used by the dashboard surface — captures
    # deals worth a review even when the strict at-risk gate (cold + promised)
    # finds none. Each row carries a `reason` so the UI can label honestly
    # ("at_risk" = agent-flagged, "stalled" = >21d in stage, "cold" = heat).
    needs_attention: dict[str, dict] = {}
    # Reuse the configured stale-stage SLA (no duplicated magic number).
    stall_days = get_settings().STALE_STAGE_SLA_DAYS_DEVELOPING
    pipeline_total = Decimal("0")
    weighted_pipeline = Decimal("0")
    achieved_total = Decimal("0")
    provisional_total = Decimal("0")
    now = datetime.now(UTC)
    # Period filter — fiscal_year scopes the FY-based figures (target,
    # monthly buckets, achieved window); quarter further narrows the
    # "achieved" KPI to wins closed in that FISCAL quarter. Both default
    # to the current period so unparameterised calls behave as before.
    # Rule 5: period math respects the org fiscal calendar, never a bare
    # calendar year.
    from src.services.revenue_guards import fiscal_year_and_period

    start_month = await _fiscal_start_month(session, actor)
    current_fy = fiscal_year or fiscal_year_and_period(now, start_month)[0]

    # Targets are read up-front so the level-selected rows pin the
    # REPORTING CURRENCY for every aggregate below (rule 5 — cross-currency
    # sums go through FxRateService, never raw addition).
    # M-14 (CTO-REVIEW-V1): this block used to catch Exception and render
    # target=0 — the display layer failing OPEN to zero while the write
    # layer fails closed. A broken target read now surfaces as an error.
    # §F.2: levels reconcile, never sum — the Formula Library selects.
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

    # Per-month aggregation buckets keyed by ISO YYYY-MM.
    by_month_expected: dict[str, Decimal] = defaultdict(lambda: Decimal("0"))
    by_month_weighted: dict[str, Decimal] = defaultdict(lambda: Decimal("0"))

    for o in opps:
        # Aggregates use the FX-converted amount; per-deal display rows
        # (at_risk / needs_attention) keep the deal's own currency.
        # `tcv` is the OPEN-pipeline number and stays on the estimate: an open
        # deal has no outcome to book. The won branch below resolves its own
        # amount, because the two must not share one variable — that is how a
        # captured figure silently becomes an estimate.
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
            # Strict at-risk: cold/comatose AND promised — preserved for
            # consumers that depend on this narrow semantic.
            is_strict_at_risk = o.heat.value in ("comatose", "cold") and o.has_promise
            if is_strict_at_risk:
                at_risk.append({
                    "id": str(o.id), "short_id": o.short_id, "name": o.name,
                    "stage": o.stage.value, "heat": o.heat.value,
                    # Per-deal display row — the deal's OWN amount/currency.
                    "tcv": str(o.tcv_amount or Decimal("0")),
                    "currency": o.tcv_currency,
                })

            # Broader needs-attention signals. Highest-priority reason wins
            # when an opp matches multiple (at_risk > stalled > cold).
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
                    # Per-deal display row — the deal's OWN amount/currency.
                    "tcv": str(o.tcv_amount or Decimal("0")),
                    "currency": o.tcv_currency,
                    "days_in_stage": days_in_stage, "reason": reason,
                }
        elif o.close_outcome in (CloseOutcome.WON, CloseOutcome.WON_PROVISIONAL):
            # Achieved revenue — FIRM wins only in the selected FISCAL
            # year/quarter (H-8: provisional is tracked apart, never inside
            # "achieved").
            if o.close_outcome_at is not None:
                closed_fy, closed_period = fiscal_year_and_period(
                    o.close_outcome_at, start_month
                )
                in_quarter = (
                    quarter is None or ((closed_period - 1) // 3 + 1) == quarter
                )
                if closed_fy == current_fy and in_quarter:
                    # Won-scoped ⇒ the resolver, converted from ITS OWN
                    # currency (a deal can contract in a currency it was not
                    # pursued in).
                    booked = booked_amount(o)
                    booked_tcv = await _to_reporting(
                        booked.amount or Decimal("0"), booked.currency
                    )
                    if o.close_outcome == CloseOutcome.WON:
                        achieved_total += booked_tcv
                    else:
                        provisional_total += booked_tcv

    # Win rate is FIRM wins only (H-8) — a verbal, unbacked win never
    # inflates the rate. Provisional deals are counted apart.
    closed_won_count = sum(1 for o in opps if o.close_outcome == CloseOutcome.WON)
    closed_won_provisional_count = sum(
        1 for o in opps if o.close_outcome == CloseOutcome.WON_PROVISIONAL
    )
    closed_lost_count = sum(1 for o in opps if o.close_outcome == CloseOutcome.LOST)
    closed_total = closed_won_count + closed_lost_count
    win_rate = round(100.0 * closed_won_count / closed_total, 1) if closed_total > 0 else 0.0

    # Target — level-selected GtmTargets (read up-front, above the loop).
    # Slicing: divide annual by 4 for a quarter view. If no `quarter` is
    # passed, return the full-year sum unchanged.
    target_total = sum(
        (t.target_amount for t in level_rows if t.target_amount is not None),
        Decimal("0"),
    )
    if quarter is not None:
        target_total = (target_total / Decimal(4)).quantize(Decimal("1"))

    # pipeline_by_month — 12 entries covering the current FY, in order.
    pipeline_by_month: list[dict] = []
    for month in range(1, 13):
        key = f"{current_fy:04d}-{month:02d}"
        pipeline_by_month.append({
            "month": key,
            "expected": str(by_month_expected.get(key, Decimal("0"))),
            "weighted": str(by_month_weighted.get(key, Decimal("0"))),
        })

    # stage_distribution — flat array combining counts + tcv per stage.
    stage_distribution = [
        {
            "stage": stage,
            "count": counts_by_stage.get(stage, 0),
            "tcv": str(pipeline_by_stage.get(stage, Decimal("0"))),
        }
        for stage in pipeline_by_stage.keys()
    ]

    # V&R §3.2 SC #3 — Teams-first lead capture SLA telemetry. p50/p95
    # over the last 30 days of leads.capture_duration_ms (non-NULL rows
    # only — those captured via /api/v1/leads/from-teams). The dashboard
    # widget colours green/amber/red against the 30,000 ms target.
    teams_capture_stats = await _compute_lead_capture_stats(session, actor)

    return {
        "pipeline_by_stage": {k: str(v) for k, v in pipeline_by_stage.items()},
        "counts_by_stage": dict(counts_by_stage),
        "at_risk": at_risk[:20],  # top-20
        # Broader attention signals — at-risk + stalled + cold-heat, ranked
        # by reason priority then deal value.
        "needs_attention": sorted(
            needs_attention.values(),
            key=lambda r: (
                {"at_risk": 0, "stalled": 1, "cold": 2}.get(r["reason"], 9),
                -float(r["tcv"] or 0),
            ),
        )[:20],
        "closed_won_count": closed_won_count,
        # H-8 — provisional wins counted apart, never inside the win rate.
        "closed_won_provisional_count": closed_won_provisional_count,
        "closed_lost_count": closed_lost_count,
        "total_open_opportunities": sum(counts_by_stage.values()),
        # FIX-4 — headline KPIs (FM-001..FM-005, FM-006..FM-007). All money
        # aggregates are FX-converted into `currency` (never raw-added).
        "currency": reporting_currency,
        "pipeline_total": str(pipeline_total),
        "target_total": str(target_total),
        "achieved_total": str(achieved_total),
        # H-8 — provisional wins, labeled and separate from achieved.
        "provisional_total": str(provisional_total),
        "weighted_pipeline": str(weighted_pipeline),
        "win_rate": win_rate,
        "pipeline_by_month": pipeline_by_month,
        "stage_distribution": stage_distribution,
        "fiscal_year": current_fy,
        "quarter": quarter,
        # True when any FX conversion used stale or mock rates.
        "is_indicative": fx_indicative,
        # V&R SC #3 — Teams-first capture SLA (ms; null when no samples).
        "lead_capture_p50_ms": teams_capture_stats["p50"],
        "lead_capture_p95_ms": teams_capture_stats["p95"],
        "lead_capture_sample_count": teams_capture_stats["count"],
        "target_p95_ms": 30_000,
    }


async def _compute_lead_capture_stats(session, actor) -> dict:
    """V&R §3.2 SC #3 helper — p50/p95 of leads.capture_duration_ms over
    the last 30 days, scoped by Iron Rule 4 (tenancy + region overlay).

    Returns {"p50": int|None, "p95": int|None, "count": int}. Null p50/p95
    when no samples exist in the window. Uses Python statistics rather
    than Postgres percentile_cont to keep the dialect portable.
    """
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
    # Region overlay. Through the shared property, NOT a local reading of
    # `REGION_SCOPED_ROLES`: that set answers "is this ROLE scoped", and since
    # per-user access was added it is only half the question — an administrator
    # may have narrowed this individual whatever their role. A route that
    # consults the role set directly silently exempts itself from that.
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
        # Nearest-rank percentile (deterministic, no interpolation needed
        # at this scale; ms granularity is plenty).
        idx = max(0, min(n - 1, int(round((p / 100.0) * (n - 1)))))
        return samples[idx]

    return {"p50": _percentile(50), "p95": _percentile(95), "count": n}


@router.get("/win-loss")
async def win_loss(actor: CurrentActor, session: DbSession) -> dict:
    """Win/Loss analysis: by reason, by competitor."""
    from src.services.target_forecast_service import ForecastService

    svc = OpportunityService(session, actor)
    opps = await _scoped_opportunities(svc, closed=True)

    by_loss_reason: dict[str, int] = defaultdict(int)
    by_win_reason: dict[str, int] = defaultdict(int)
    by_competitor: dict[str, int] = defaultdict(int)
    won_count = 0
    won_provisional_count = 0
    lost_count = 0
    # C-2 — sums accumulate (amount, currency) pairs and CONVERT; the old
    # raw += added EUR onto USD (live payload showed 165,000 where the
    # FX-true number was 171,002.27).
    won_pairs: list = []
    prov_pairs: list = []
    lost_pairs: list = []
    for o in opps:
        # Closed-only loop ⇒ the resolver, and its currency with it (C-2: the
        # pairs are FX-converted downstream, so pairing a captured amount with
        # the estimate's currency would reintroduce the very bug the pairs
        # exist to fix).
        booked = booked_amount(o)
        tcv = booked.amount or Decimal("0")
        if o.close_outcome == CloseOutcome.WON:
            won_count += 1
            won_pairs.append((tcv, booked.currency))
            # Win reasons were NEVER aggregated — the "Win/Loss Reason
            # Analysis" was loss-only and rendered "no data" beside real wins.
            #
            # MULTI-VALUED since 2026-08-13: every reason a win cited gets a
            # count, so ONE deal can contribute to several rows and the column
            # deliberately sums to MORE than `won_count`. That is the honest
            # reading of "which factors won us deals" — but it means the total
            # is not a deal count and must not be presented as one, which is
            # why `win_reason_basis` below says so on the payload rather than
            # leaving the caller to assume.
            for wr in (o.closed_won_reasons or []):
                by_win_reason[wr] += 1
        elif o.close_outcome == CloseOutcome.WON_PROVISIONAL:
            # H-8 — a verbal (provisional) win never inflates the firm total.
            won_provisional_count += 1
            # `booked.currency`, not `o.tcv_currency`: a PROVISIONAL win can
            # capture an amount too, and pairing that amount with the
            # estimate's currency is the C-2 bug in miniature.
            prov_pairs.append((tcv, booked.currency))
        else:
            lost_count += 1
            # Identical to `o.tcv_currency` for a loss (nothing was captured),
            # but written through the resolver so all three pairs read the same
            # way and none can drift.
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
        # Back-compat alias: by_reason has always meant LOSS reasons.
        "by_reason": dict(by_loss_reason),
        "by_loss_reason": dict(by_loss_reason),
        "by_win_reason": dict(by_win_reason),
        # A win may cite several reasons (2026-08-13), so by_win_reason sums to
        # MORE than won_count and is a count of CITATIONS, not of deals. Stated
        # on the payload so a chart cannot quietly render it as "deals won" —
        # the same honesty rule the revenue surfaces follow for indicative FX.
        "win_reason_basis": "citations_not_deals",
        "by_competitor": dict(by_competitor),
    }


@router.get("/aging")
async def aging(actor: CurrentActor, session: DbSession) -> dict:
    """Time-in-stage per opportunity."""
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


# ---------- Phase 4 reports ----------

@router.get("/goal-rollup")
async def goal_rollup(
    actor: CurrentActor,
    session: DbSession,
    dimension: str | None = Query(
        default=None,
        # Pass-3 #4: optional dimension switch backing the BookOfBusiness inner
        # tabs (region / service-line / account). Default (None) preserves the
        # per-goal payload every existing caller already consumes.
        pattern="^(region|service_offering|account)$",
        description="When set, returns goal totals grouped by region, "
        "service_offering, or account instead of the per-goal rows.",
    ),
) -> dict:
    """FR-G-03 — every active goal rolled-up: target / won / provisional /
    in_pipeline / gap / attainment_pct.

    Iron Rule 4: reads route through GoalService.list (scope-aware) +
    GoalService.rollup (which is scope-aware too). When `dimension` is set,
    the per-goal rows are aggregated by the requested axis using only goals
    the actor can see — region scoping and restricted-partner allow-lists
    still apply because they're enforced inside GoalService.
    """
    from src.services.goal_service import GoalService
    svc = GoalService(session, actor)
    goals, _ = await svc.list(limit=500)
    rows = []
    for g in goals:
        rollup = await svc.rollup(g.id)
        target = rollup.get("target", 0)
        # RD §I + H-8: attainment = FIRM wins over target, computed by the
        # Formula Library. provisional_won stays a separate labeled column —
        # it never inflates the numerator. round/float only for payload shape.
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
            # internal axis keys — only used to bucket below, never returned
            # to the client.
            "_goal_account_id": str(g.account_id) if g.account_id else None,
        })

    if dimension is None:
        # Strip internal axis fields before returning.
        for r in rows:
            r.pop("_goal_account_id", None)
        return {"goals": rows, "count": len(rows)}

    # ─── Aggregated views (Pass-3 #4) ────────────────────────────────────
    # Build the goal-id → goal map once for lookups below.
    goal_by_id = {str(g.id): g for g in goals}

    if dimension == "account":
        return await _goal_rollup_by_account(session, actor, goal_by_id, rows)
    if dimension == "region":
        return await _goal_rollup_by_axis(
            session, actor, goal_by_id, rows, axis="region",
        )
    # service_offering
    return await _goal_rollup_by_axis(
        session, actor, goal_by_id, rows, axis="service_offering",
    )


async def _goal_rollup_by_account(
    session, actor, goal_by_id: dict, goal_rows: list[dict]
) -> dict:
    """Aggregate goal rows by their owning account.

    Returns one row per distinct account_id touched by the visible goals.
    """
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
        # achieved_total (won + provisional) stays a labeled display column;
        # won_total (FIRM only) feeds attainment — H-8: provisional never
        # inflates the numerator.
        bucket["achieved_total"] += Decimal(r["won_to_date"]) + Decimal(r["provisional_won"])
        bucket["won_total"] += Decimal(r["won_to_date"])
        bucket["in_pipeline"] += Decimal(r["in_pipeline"])
        bucket["gap"] += Decimal(r["gap"])
        bucket["goals_count"] += 1

    # Resolve account names in a single query.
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
        # RD §I + H-8: attainment through the Formula Library, FIRM wins only.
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
    # Sort highest in_pipeline first so the UI shows the biggest books.
    out.sort(key=lambda r: float(r["in_pipeline"]), reverse=True)
    return {"dimension": "account", "rows": out, "count": len(out)}


async def _goal_rollup_by_axis(
    session, actor, goal_by_id: dict, goal_rows: list[dict], *, axis: str
) -> dict:
    """Aggregate goal rows by an opportunity-side axis (region or
    service_offering). Each opportunity tagged to a visible goal contributes
    its TCV (or weighted TCV for in_pipeline) to the bucket keyed by that
    opportunity's region_id / service_offering_id.

    For target_total, we attribute the goal's full target_tcv to *every* axis
    bucket the goal's tagged opportunities touch, divided proportionally by
    the count of distinct buckets that goal hits — this avoids double-
    counting when a single goal spans multiple regions / service lines.
    """
    from sqlalchemy import select as _select

    from src.models.goal import OpportunityGoalTag
    from src.models.opportunity import CloseOutcome

    # 1) Load every (goal_id, opportunity) pair the actor can see. Reuse
    # OpportunityService.list (via the paged drain — no silent row cap) to
    # apply Iron Rule 4 scoping.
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

    # 2) Build per-goal → list of (axis_key, opportunity) and aggregate.
    by_axis: dict[str, dict] = {}
    # First, for each goal compute the set of distinct axis keys its tagged
    # opps touch — needed for proportional target attribution.
    per_goal_axis_keys: dict[str, set] = defaultdict(set)
    per_goal_axis_opps: dict[tuple[str, str], list] = defaultdict(list)
    for goal_id, opp_id in tag_rows:
        opp = opp_by_id.get(opp_id)
        if opp is None:
            continue
        if axis == "region":
            # Bucketed, not skipped -- the same rule the cockpit's by_region
            # axis now follows. `service_offering_id` is NOT NULL on the
            # model, so the offering branch keeps its guard as defence only.
            key = str(opp.region_id) if opp.region_id else UNASSIGNED_REGION_ID
        else:
            key = str(opp.service_offering_id) if opp.service_offering_id else None
        if key is None:
            continue
        per_goal_axis_keys[str(goal_id)].add(key)
        per_goal_axis_opps[(str(goal_id), key)].append(opp)

    # 3) Walk every (goal_id, axis_key) pair and fold values into buckets.
    for (gid, key), opps in per_goal_axis_opps.items():
        bucket = by_axis.setdefault(key, {
            "target_total": Decimal("0"),
            "achieved_total": Decimal("0"),
            "in_pipeline": Decimal("0"),
            "goals_count": set(),
            "opportunities_count": 0,
        })
        bucket["goals_count"].add(gid)
        # Proportional target attribution.
        goal = goal_by_id.get(gid)
        if goal is not None and goal.target_tcv is not None:
            n_axis = max(1, len(per_goal_axis_keys.get(gid, {key})))
            bucket["target_total"] += goal.target_tcv / Decimal(n_axis)
        for o in opps:
            bucket["opportunities_count"] += 1
            # H-8 — achieved is FIRM wins only; provisional never inflates it.
            if o.close_outcome == CloseOutcome.WON:
                # Won ⇒ resolver. The None-guard moved INSIDE each branch: the
                # old single guard tested `tcv_amount`, which would now skip a
                # win that captured a final amount on a deal whose estimate was
                # never filled in — dropping a real booking from attainment.
                booked_amt = booked_amount(o).amount
                if booked_amt is not None:
                    bucket["achieved_total"] += booked_amt
            elif o.close_outcome is None and o.has_promise:
                if o.tcv_amount is not None:
                    bucket["in_pipeline"] += rf.weighted_pipeline([(o.tcv_amount, o.probability_pct)])

    # 4) Resolve display names — Region.name or ServiceOffering.name.
    name_map: dict[str, str] = {}
    if by_axis:
        from uuid import UUID as _UUID
        # The unassigned sentinel is a plain string; feeding it to UUID()
        # would raise before any row was read.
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
        # RD §I: ONE gap formula — target minus FIRM bookings, floored at
        # zero. The old inline version also subtracted pipeline (a forbidden
        # legacy variant that could go negative). Pipeline is served in its
        # own labeled column; attainment flows through the Formula Library
        # (achieved here is already FIRM-only, H-8).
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
    # Sort by in_pipeline desc so the biggest books surface first.
    out.sort(key=lambda r: float(r["in_pipeline"]), reverse=True)
    return {"dimension": axis, "rows": out, "count": len(out)}


@router.get("/multi-currency-rollup")
async def multi_currency_rollup(
    actor: CurrentActor, session: DbSession,
    base_currency: str = Query(
        default="USD",
        # RA5-M1 closure: 3-letter ISO 4217 codes only.
        min_length=3, max_length=3, pattern="^[A-Z]{3}$",
    ),
) -> dict:
    """FR-R-10 — sum every scoped opportunity TCV converted to a single
    base currency. Returns the cumulative + a per-currency breakdown.
    Marks `is_mock` if the FX snapshot is from the mock provider so
    downstream consumers can show "rates indicative" badge."""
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
    """FR-SC-03 — sister-company roll-up dashboard."""
    from src.services.sister_company_service import SisterCompanyService
    svc = SisterCompanyService(session, actor)
    rows = await svc.dashboard_rows()
    return {"rows": rows, "count": len(rows)}


# ---------- Book-of-Business Cockpit (FR-T-01..11) ----------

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
    """FR-T-01..11 — the Target / BoB / Forecast / Gap cockpit.

    Returns headline totals + per-salesperson, per-service-offering, and
    per-region breakdowns. All reads go through scope-aware services so
    Iron Rule 4 holds (tenancy + region + restricted-partner).

    Iron Rule 3: BoB is Delivery-owned; the StaffMind is read-only on
    `bob_snapshots`. When no snapshot rows exist for the FY the payload is
    flagged `is_indicative=true` so the UI can show an explanatory banner.
    """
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

    # ── 1) Headline totals via ForecastService (scope-aware). ─────────────
    fc_svc = ForecastService(session, actor)
    # The region filter narrows the HEADLINE as well as the tables. If it only
    # narrowed the tables the page would contradict itself a second way -- the
    # exact fault the fiscal-year window above was fixing.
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

    # ── 2) BoB snapshot rows for the FY (Iron Rule 4). ────────────────────
    # We read BobSnapshot directly here because there is no service-method
    # that returns the per-axis snapshot list; the read is still safely
    # scoped — org_id + region scope (mirror of quarterly_report). RP
    # actors are blocked above via ForecastService.cumulative_forecast →
    # TargetService.list_targets which already returns [] for RP.
    # Rule 5 — the FY window honors the org fiscal calendar.
    fy_start, fy_end = fiscal_year_bounds(fy, start_month)
    bob_stmt = (
        _select(BobSnapshot)
        .where(BobSnapshot.org_id == actor.org_id)
        .where(BobSnapshot.period_start >= fy_start)
        .where(BobSnapshot.period_end <= fy_end)
    )
    # Region scope — now ACTUALLY mirrors ForecastService.quarterly_report,
    # which it claimed to and did not.
    #
    # It hand-rolled `role == "sales_manager"`, a rule that has been wrong
    # since the 2026-08-12 amendment removed `sales_manager` from
    # `REGION_SCOPED_ROLES`. Two consequences, in rising order of seriousness:
    # a manager saw a region-filtered Book of Business on this one page while
    # every other surface showed them the organisation; and a `pre_sales` user
    # — genuinely region-scoped — was NOT filtered here at all, because the
    # rule named a different role. The second is a cross-region read.
    #
    # Replacing it with the shared property fixes both and makes per-user
    # region grants apply here like everywhere else. Deliberate consequence: a
    # sales_manager now sees org-wide BoB on this page, consistent with
    # FR-SEC-09 and with the rest of the product.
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

    # Presentation currency = the selected target level's currency (falls
    # back to USD). Chosen BEFORE any axis math so every sum on this page
    # converts into ONE currency (C-2 — raw cross-currency addition is
    # forbidden on the breakdown axes exactly as on the headline).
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

    # Headline numbers, honestly named (§I):
    #   * attainment_pct — firm bookings ÷ target (§I #11). Null when no
    #     target is set — never coerced to 0 (the Library's contract).
    #   * coverage_x — the REAL §I #8 coverage: weighted open pipeline ÷
    #     remaining gap. Served, not discarded.
    #   * gap — target − firm bookings, floored (§I #9).
    #   * won_provisional_total — the verbal book as a labeled headline
    #     (H-8: never inside "won", never hidden either).
    #
    # NO TARGET AT THIS SCOPE — SAID IN WORDS, NOT BY CHANGING THE SHAPE.
    #
    # `target_total` stays a string and `gap` stays a number, because that is
    # already what this endpoint returns when an EXPLICIT region filter finds
    # no region-level plan. An actor-scoped view is the same situation reached
    # from the other direction and must not answer in a different shape — one
    # contract, or every consumer needs two code paths.
    #
    # What carries the absence is `target_scope_note` plus `attainment_pct`
    # and `coverage_x`, which the Formula Library already returns as null at a
    # zero target. The note is what the pages render instead of a figure: a
    # bare 0 beside real bookings reads as "no plan, on plan", and the note is
    # the only thing that says otherwise.
    target_absent = target_total <= 0
    gap = rf.gap(target_total, won_total)
    attainment = rf.attainment(won_total, target_total)
    attainment_pct = float(attainment * 100) if attainment is not None else None
    coverage_x = cum["coverage"]  # Decimal | None — §I #8 pipeline ÷ gap
    target_scope_note = None
    if target_absent and _bob_scope.is_region_scoped:
        target_scope_note = (
            "No target is set for the regions you can access, so attainment, "
            "gap and coverage are not shown. A company-wide plan cannot be "
            "divided by region, and showing it next to your regions' bookings "
            "would read as underachievement."
        )
    won_provisional_total: Decimal = cum["won_provisional"]

    # ── 3) Per-salesperson breakdown. ─────────────────────────────────────
    tgt_svc = TargetService(session, actor)
    targets = await tgt_svc.list_targets(fiscal_year=fy)
    salesperson_ids: set = {
        t.salesperson_user_id for t in targets if t.salesperson_user_id is not None
    }
    # Also include any salesperson with BoB rows but no target row.
    for b in bob_rows:
        if b.salesperson_user_id is not None:
            salesperson_ids.add(b.salesperson_user_id)

    # Resolve user names for those salespeople. One resolver, shared with the
    # quarterly roll-up (`TenantScopedService.resolve_user_names`) so the two
    # reports cannot label the same person differently -- and so neither is
    # tempted to push the job onto the browser, where the directory call is
    # role-gated. It keys by `str(id)` and omits a user whose name is blank;
    # the id fallback below is this page's own wording for that absence.
    user_names = await tgt_svc.resolve_user_names(salesperson_ids)

    # V&R Closure #2 (FR-T-03) — pre-sales pair attribution. Lookup
    # every active pairing keyed by sales_user_id once, then attach a
    # comma-separated label of distinct pre-sales names per salesperson.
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
        # Library gap (§I #9) — floored, the SAME semantics as the offering
        # and region axes on this page (the old inline `target - won` went
        # negative for an overachieving rep while every other axis floored).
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
            # This rep's numbers are in the REP's selected-level currency —
            # carried per row so a multi-currency org is never mislabeled.
            "currency": sp_cum["reporting_currency"],
            # FR-T-03 — read-only shadow attribution.
            "pre_sales_pair_name": ", ".join(pair_names) if pair_names else None,
        })
    by_salesperson.sort(key=lambda r: float(r["target"]), reverse=True)

    # ── 4) Per-service-offering breakdown. ────────────────────────────────
    # Target rows tag service_offering_id directly. BoB rows ditto.
    # Forecast/won is allocated from scoped opportunities by their
    # service_offering_id (Iron Rule 4 via OpportunityService).
    opp_svc = OpportunityService(session, actor)
    # FISCAL-YEAR WINDOW on the axes (2026-09-21).
    #
    # These two breakdowns used to be built from every opportunity ever, while
    # the headline totals above them came from `cumulative_forecast(fy)`. Switch
    # the year and the axes did not move -- the page contradicted itself, and a
    # reader comparing a region row against the headline found two different
    # books. (`by_salesperson` was already right: it calls cumulative_forecast
    # per rep. The page defaults to that group-by, which is why this survived.)
    #
    # TWO drains, because "won this year" and "open, closing this year" are
    # windows on DIFFERENT columns -- close_outcome_at vs expected_close_date.
    # ANDing them in one query returns nothing: an open deal has no outcome
    # date, and a won deal's expected close may sit in another year. This is
    # the same split `cumulative_forecast` makes internally, which is precisely
    # why the numbers now agree.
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

    # §F.2 — levels reconcile, NEVER sum across levels: distribute only the
    # SELECTED level's rows onto the axes (a company row + a rep row tagging
    # the same offering must not add). Rows without an offering tag are not
    # attributable on this axis.
    if region_id is not None:
        # Same §F.2 ruling `cumulative_forecast` makes for the headline, so the
        # axes cannot print a company plan next to one region's bookings.
        level_targets = [
            t for t in targets
            if getattr(t, "region_id", None) is not None
            and str(t.region_id) == str(region_id)
        ]
        target_level = "region"
    else:
        level_targets, target_level = rf.select_target_level(targets)
    if service_offering_id is not None:
        # Composes with the selected level (see cumulative_forecast): every
        # target row is tagged by offering, so this attributes rather than
        # borrows.
        level_targets = [
            t for t in level_targets
            if str(getattr(t, "service_offering_id", None)) == str(service_offering_id)
        ]
    # Every axis bucket accumulates (amount, currency) PAIRS and converts
    # into the page currency at assembly (C-2 — the axes must never raw-add
    # what the headline carefully converts).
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
    # H-8 — firm wins and provisional (verbal) wins never share a bucket.
    won_by_offering: dict = defaultdict(list)
    prov_by_offering: dict = defaultdict(list)
    fc_by_offering: dict = defaultdict(list)
    for o in visible_opps:
        if o.service_offering_id is None:
            continue
        # Won branches resolve through `booked_amount` (amount AND currency);
        # the forecast branch keeps the estimate, because an open deal has no
        # outcome to book.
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
        # Library gap semantics: target - FIRM bookings, floored (the old
        # target - (bob + forecast + won) double-subtracted a booked deal
        # the moment its BoB row arrived — gap understated up to 2x).
        o_gap = rf.gap(o_target, o_won)
        by_service_offering.append({
            "service_offering_id": str(oid),
            "name": offering_names.get(oid) or str(oid),
            "target": str(o_target),
            "bob": str(o_bob),
            "forecast": str(o_fc),
            "won": str(o_won),
            # H-8 — verbal wins labeled apart, never inside "won".
            "won_provisional": str(o_prov),
            "gap": str(o_gap),
        })
    by_service_offering.sort(key=lambda r: float(r["target"]), reverse=True)

    # ── 5) Per-region breakdown. ──────────────────────────────────────────
    # §F.2 — the axis distributes ONLY the selected target level:
    #   * level == "region": explicit region rows attribute directly;
    #   * level == "salesperson": rows attribute to the rep's home region;
    #   * level == "company": the plan is not regionally attributable —
    #     the axis shows an honest absence of targets (never a re-sum of a
    #     lower level alongside the company plan).
    # BoB / forecast / won are attributed from opportunities by region_id.
    # Build salesperson_id → region_id map for visible salespeople.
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
    # H-8 — firm wins and provisional (verbal) wins never share a bucket.
    won_by_region: dict = defaultdict(list)
    prov_by_region: dict = defaultdict(list)
    fc_by_region: dict = defaultdict(list)
    for o in visible_opps:
        # A region-less deal is BUCKETED, never dropped. Skipping it here meant
        # 427 of 488 production deals — $93M of $103.8M — left this breakdown
        # with no indication at all, and a reader summing the rows believed
        # they had the whole book when they had a tenth of it.
        rid_key = o.region_id if o.region_id is not None else UNASSIGNED_REGION_ID
        # Won branches resolve through `booked_amount` (amount AND currency);
        # the forecast branch keeps the estimate, because an open deal has no
        # outcome to book.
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
    # The sentinel is a plain string, not a uuid — it must never reach the
    # regions lookup, which would raise on a non-uuid bind parameter.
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
        r_gap = rf.gap(r_target, r_won)  # same library semantics as above
        by_region.append({
            # Always a non-empty STRING: the frontend uses this as the row's
            # React key, so the unassigned bucket needs an id of its own.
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
            # H-8 — verbal wins labeled apart, never inside "won".
            "won_provisional": str(r_prov),
            "gap": str(r_gap),
        })
    by_region.sort(key=lambda r: float(r["target"]), reverse=True)

    # ── 7) Ledger 4 — Actuals (realized revenue) vs plan. ─────────────────
    # The fourth ledger: Target vs BoB vs Forecast vs Won vs ACTUALS vs Gap.
    # Kept separate — read here, FX-converted; variance/attainment via the
    # Formula Library (never re-derived). Honest absence when no actuals yet:
    # total 0, variance = -target, attainment None (rendered as "—").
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
        #: Why the plan figures are absent, in words. None when they are
        #: present. The page renders this instead of a percentage.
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
        # §I #11 — firm bookings ÷ target, NAMED as attainment. Null when no
        # target exists (never 0.0 — the Library's honest-absence contract).
        "attainment_pct": (
            round(attainment_pct, 1) if attainment_pct is not None else None
        ),
        # §I #8 — the REAL coverage: weighted open pipeline ÷ remaining gap
        # (e.g. "0.06" = 0.06x). Null when no target or target already met.
        "coverage_x": str(coverage_x) if coverage_x is not None else None,
        # H-8 — the verbal (provisional) book as its own labeled headline.
        "won_provisional_total": str(won_provisional_total),
        # §G.5 honesty — the weighted pipeline rides the rep-entered
        # probability slider, not a calibrated model (which doesn't exist
        # yet). Consumers must label it as rep judgment.
        "forecast_basis": "rep_weighted_pipeline",
        # True when ANY sum on this page used stale/mock FX rates.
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
        # Relayed from the canonical read, never recomputed here: the window
        # the headline was built over, so a drill-through can land on exactly
        # the deals behind it. `period_end` is EXCLUSIVE.
        "period_start": cum["period_start"].isoformat(),
        "period_end": cum["period_end"].isoformat(),
        "by_salesperson": by_salesperson,
        "by_service_offering": by_service_offering,
        "by_region": by_region,
    }


# (The /power-bi-parity-matrix endpoint was deleted — CTO-REVIEW-V1 H-13:
# a hardcoded migration checklist served as an API. Sunset tracking lives
# in docs/transformation/, not in a route.)
