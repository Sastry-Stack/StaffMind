
from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from src.services import revenue_formulas as rf
from src.services.base import TenantScopedService

_LEADERSHIP_KPI = frozenset(
    {"sales_manager", "exec", "org_admin", "super_admin", "sales_ops"}
)
_REP_KPI = frozenset({"sales_rep", "pre_sales", "restricted_partner"})
_PERIODS = ("week", "month", "quarter", "year")


def _add_months(d: date, months: int) -> date:
    m = d.month - 1 + months
    y = d.year + m // 12
    return date(y, m % 12 + 1, 1)


def _short_signed(n: float) -> str:
    a = abs(n)
    sign = "+" if n >= 0 else "-"
    if a >= 1_000_000:
        body = f"{a / 1_000_000:.1f}M"
    elif a >= 1_000:
        body = f"{a / 1_000:.0f}K"
    else:
        body = f"{a:.0f}"
    return f"{sign}{body}"


def _money_delta(n: float, *, up_is_good: bool = True, eps: float = 0.5):
    if abs(n) < eps:
        return None
    direction = "up" if n > 0 else "down"
    positive = (n > 0) if up_is_good else (n < 0)
    return {"value": _short_signed(n), "direction": direction, "positive": positive}


def _pace_delta(pct_fraction: float | None, elapsed_fraction: float):
    pp = ((pct_fraction or 0.0) - elapsed_fraction) * 100
    if abs(pp) < 0.5:
        return None
    return {"value": f"{pp:+.0f}pp",
            "direction": "up" if pp > 0 else "down", "positive": pp > 0}


class TodayKpisService(TenantScopedService):
    async def kpis(
        self,
        *,
        period: str = "quarter",
        start: date | None = None,
        end: date | None = None,
    ) -> dict[str, Any]:
        from src.core.exceptions import Validation

        if period == "custom":
            if start is None or end is None or start >= end:
                raise Validation(
                    "custom period requires start < end",
                    details={"start": str(start), "end": str(end)},
                )
        elif period not in _PERIODS:
            raise Validation(
                f"period must be one of {_PERIODS} or 'custom'",
                details={"period": period},
            )
        custom = (start, end) if period == "custom" else None
        role = self.actor.role
        if role in _LEADERSHIP_KPI:
            return {"period": period, "scope": "org",
                    "tiles": await self._revenue_tiles(period, None, custom),
                    "drill_to": "/mission-control"}
        if role in _REP_KPI:
            return {"period": period, "scope": "self",
                    "tiles": await self._revenue_tiles(period, self.actor.user_id, custom)}
        if role == "marketing_lead":
            return {"period": period, "scope": "marketing",
                    "tiles": await self._marketing_tiles(period, custom)}
        if role == "delivery_pmo_user":
            return {"period": period, "scope": "delivery",
                    "tiles": await self._delivery_tiles()}
        return {"period": period, "scope": "none", "tiles": []}


    async def _fiscal_ctx(self):
        from src.services.org_settings_service import OrgSettingsService
        from src.services.revenue_guards import (
            fiscal_year_and_period,
            fiscal_year_bounds,
        )

        settings = await OrgSettingsService(self.session, self.actor).get_settings()
        start_month = int(settings.fiscal_year_start_month or 1)
        today = datetime.now(UTC).date()
        fy, fperiod = fiscal_year_and_period(today, start_month)
        quarter = (fperiod - 1) // 3 + 1
        fy_start, fy_end = fiscal_year_bounds(fy, start_month)
        q_start = _add_months(fy_start, (quarter - 1) * 3)
        q_end = _add_months(q_start, 3)
        return {
            "start_month": start_month, "today": today, "fy": fy,
            "fperiod": fperiod, "quarter": quarter,
            "fy_start": fy_start, "fy_end": fy_end,
            "q_start": q_start, "q_end": q_end,
        }

    def _window(
        self, period: str, ctx: dict,
        custom: tuple[date | None, date | None] | None = None,
    ) -> tuple[date, date, str]:
        today = ctx["today"]
        if period == "custom" and custom is not None:
            s, e = custom
            return s, e + timedelta(days=1), f"{s.isoformat()} – {e.isoformat()}"
        if period == "year":
            return ctx["fy_start"], ctx["fy_end"], f"FY{ctx['fy']}"
        if period == "quarter":
            return ctx["q_start"], ctx["q_end"], f"FY{ctx['fy']} Q{ctx['quarter']}"
        if period == "month":
            m_start = today.replace(day=1)
            return m_start, _add_months(m_start, 1), "this month"
        w_start = today - timedelta(days=today.weekday())
        return w_start, w_start + timedelta(days=7), "this week"


    async def _revenue_tiles(
        self, period: str, sp,
        custom: tuple[date | None, date | None] | None = None,
    ) -> list[dict[str, Any]]:
        from src.services.target_forecast_service import ForecastService

        fsvc = ForecastService(self.session, self.actor)
        ctx = await self._fiscal_ctx()
        drill = "/revenue-attainment"

        cum = await fsvc.cumulative_forecast(ctx["fy"], salesperson_user_id=sp)
        ccy = cum["reporting_currency"]
        weighted = float(cum["in_pipeline_weighted"])
        tiles: list[dict[str, Any]] = []

        mv: dict = {"baseline": False}
        if sp is None and not self.is_region_scoped:
            from src.services.revenue_controller_service import (
                RevenueControllerService,
            )

            mv = await RevenueControllerService(self.session, self.actor).metric_movement(
                fiscal_year=ctx["fy"]
            )

        if period in ("quarter", "year"):
            if period == "year":
                target = float(cum["target"])
                booked = float(cum["won_to_date"])
                gap = float(cum["gap"])
                coverage = (
                    float(cum["coverage"]) if cum["coverage"] is not None else None
                )
            else:
                target = float(await self._quarter_target(fsvc, ctx, sp, ccy))
                booked = float(
                    await fsvc.bookings_in_window(
                        start=ctx["q_start"], end=ctx["q_end"],
                        reporting_currency=ccy, salesperson_user_id=sp,
                    )
                )
                gap = float(rf.gap(Decimal(str(target)), Decimal(str(booked))))
                cov = rf.coverage(
                    pipeline_weighted=Decimal(str(weighted)),
                    target=Decimal(str(target)),
                    bookings=Decimal(str(booked)),
                )
                coverage = float(cov) if cov is not None else None
            pct = rf.attainment(Decimal(str(booked)), Decimal(str(target)))
            pct_f = float(pct) if pct is not None else None
            elapsed = self._elapsed(period, ctx)
            tiles.append({
                "key": "attainment", "label": "Attainment", "unit": "percent",
                "value": round((pct_f or 0.0) * 100, 1), "currency": None,
                "so_what": self._pace_so_what(pct_f, booked, target, ccy, elapsed),
                "delta": _pace_delta(pct_f, elapsed),
                "drill_to": drill,
            })
            if sp is None:
                plabel = f"FY{ctx['fy']}" if period == "year" else f"Q{ctx['quarter']}"
                won_delta = (_money_delta(mv["won_to_date"])
                             if (mv.get("baseline") and period == "year") else None)
                tiles.append({
                    "key": "won", "label": f"Won {plabel}", "unit": "currency",
                    "value": booked, "currency": ccy,
                    "so_what": f"{ccy} {booked:,.0f} firm-booked {plabel}",
                    "delta": won_delta,
                    "drill_to": drill,
                })
            gap_delta = (_money_delta(mv["gap"], up_is_good=False)
                         if (mv.get("baseline") and period == "year") else None)
            tiles.append({
                "key": "gap", "label": "Gap to target", "unit": "currency",
                "value": gap, "currency": ccy,
                "so_what": ("On/ahead of plan" if gap <= 0
                            else f"{ccy} {gap:,.0f} still to book"),
                "delta": gap_delta,
                "drill_to": drill,
            })
            if coverage is not None:
                tiles.append({
                    "key": "coverage", "label": "Coverage", "unit": "ratio",
                    "value": round(coverage, 2), "currency": None,
                    "so_what": ("Healthy (≥3×)" if coverage >= 3
                                else "Thin — build pipeline"),
                    "drill_to": drill,
                })
        else:
            w_start, w_end, wlabel = self._window(period, ctx, custom)
            booked = float(
                await fsvc.bookings_in_window(
                    start=w_start, end=w_end,
                    reporting_currency=ccy, salesperson_user_id=sp,
                )
            )
            tiles.append({
                "key": "booked", "label": f"Booked {wlabel}", "unit": "currency",
                "value": booked, "currency": ccy,
                "so_what": (f"{ccy} {booked:,.0f} won {wlabel}" if booked
                            else f"Nothing booked {wlabel} yet"),
                "drill_to": drill,
            })

        pipe_delta = _money_delta(mv["weighted_pipeline"]) if mv.get("baseline") else None
        tiles.append({
            "key": "weighted_pipeline", "label": "Weighted pipeline",
            "unit": "currency", "value": weighted, "currency": ccy,
            "so_what": f"{ccy} {weighted:,.0f} open, probability-weighted (now)",
            "delta": pipe_delta,
            "drill_to": drill,
        })
        return tiles

    async def _marketing_tiles(
        self, period: str,
        custom: tuple[date | None, date | None] | None = None,
    ) -> list[dict[str, Any]]:
        from sqlalchemy import func, select

        from src.models.lead import Lead, LeadStatus, SqlStatus

        ctx = await self._fiscal_ctx()
        w_start, w_end, wlabel = self._window(period, ctx, custom)
        qualified = (await self.session.execute(
            select(func.count(Lead.id)).where(
                Lead.org_id == self.org_id, Lead.is_deleted.is_(False),
                Lead.sql_status == SqlStatus.APPROVED,
                Lead.converted_opportunity_id.is_(None),
            )
        )).scalar_one()
        new_leads = (await self.session.execute(
            select(func.count(Lead.id)).where(
                Lead.org_id == self.org_id, Lead.is_deleted.is_(False),
                Lead.created_at >= w_start, Lead.created_at < w_end,
            )
        )).scalar_one()
        return [
            {"key": "qualified_leads", "label": "Qualified to convert",
             "unit": "count", "value": int(qualified), "currency": None,
             "so_what": (f"{qualified} qualified lead(s) awaiting conversion"
                         if qualified else "No qualified leads waiting"),
             "drill_to": "/leads"},
            {"key": "new_leads", "label": f"New leads {wlabel}",
             "unit": "count", "value": int(new_leads), "currency": None,
             "so_what": f"{new_leads} new lead(s) {wlabel}", "drill_to": "/leads"},
        ]

    async def _delivery_tiles(self) -> list[dict[str, Any]]:
        from sqlalchemy import func, select

        from src.models.customer_success_handoff import (
            CsHandoffStatus,
            CustomerSuccessHandoff,
        )
        from src.models.revenue_actual import RevenueActual

        pending = (await self.session.execute(
            select(func.count(CustomerSuccessHandoff.id)).where(
                CustomerSuccessHandoff.org_id == self.org_id,
                CustomerSuccessHandoff.status == CsHandoffStatus.PENDING,
            )
        )).scalar_one()
        last_actual = (await self.session.execute(
            select(func.max(RevenueActual.created_at)).where(
                RevenueActual.org_id == self.org_id
            )
        )).scalar_one_or_none()
        tiles: list[dict[str, Any]] = [
            {"key": "handoffs_pending", "label": "Awaiting handoff", "unit": "count",
             "value": int(pending), "currency": None,
             "so_what": (f"{pending} won deal(s) awaiting delivery handoff"
                         if pending else "No pending handoffs"),
             "drill_to": "/activities"},
        ]
        if last_actual is not None:
            days = (datetime.now(UTC) - last_actual).days
            tiles.append({
                "key": "actuals_fresh", "label": "Actuals last synced",
                "unit": "count", "value": days, "currency": None,
                "so_what": (f"PMO actuals last received {days}d ago"
                            if days else "PMO actuals received today"),
                "drill_to": "/revenue-attainment"})
        return tiles

    async def _quarter_target(self, fsvc, ctx, sp, reporting_ccy) -> Decimal:
        from src.services.target_forecast_service import TargetService

        targets = await TargetService(self.session, self.actor).list_targets(
            fiscal_year=ctx["fy"]
        )
        if sp is not None:
            rows = [t for t in targets if t.salesperson_user_id == sp]
        else:
            rows, _lvl = rf.select_target_level(targets)
        q_rows = [t for t in rows if t.quarter == ctx["quarter"]]
        if q_rows:
            total, _ = await fsvc.sum_converted(
                [(t.target_amount, t.currency) for t in q_rows], reporting_ccy
            )
            return total
        annual = [t for t in rows if t.quarter is None]
        total, _ = await fsvc.sum_converted(
            [(t.target_amount, t.currency) for t in annual], reporting_ccy
        )
        return total / Decimal(4)

    def _elapsed(self, period: str, ctx: dict) -> float:
        from src.services.revenue_controller_rules import fiscal_elapsed_fraction

        if period == "year":
            return fiscal_elapsed_fraction(
                ctx["today"], fiscal_year=ctx["fy"], start_month=ctx["start_month"]
            )
        total = (ctx["q_end"] - ctx["q_start"]).days or 1
        done = (ctx["today"] - ctx["q_start"]).days
        return max(0.0, min(1.0, done / total))

    def _pace_so_what(self, pct, booked, target, ccy, elapsed) -> str:
        if not target:
            return "No target set for this period"
        p = (pct or 0.0) * 100
        e = elapsed * 100
        pace = "ahead of pace" if (pct or 0) >= elapsed else "behind pace"
        return (f"{ccy} {booked:,.0f} of {target:,.0f} — {p:.0f}% attained, "
                f"{e:.0f}% of the period elapsed ({pace})")
