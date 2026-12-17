
from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import aliased

from src.services.base import TenantScopedService

_PERIODS = ("week", "month", "quarter", "year")
_WORD = {"week": "this week", "month": "this month",
         "quarter": "this quarter", "year": "this year"}


def _add_months(d: date, months: int) -> date:
    m = d.month - 1 + months
    y = d.year + m // 12
    return date(y, m % 12 + 1, 1)


def _count_delta(cur: int, prev: int):
    d = cur - prev
    if d == 0:
        return None
    return {"value": f"{d:+d}", "direction": "up" if d > 0 else "down",
            "positive": d > 0}


class EntityKpisService(TenantScopedService):
    async def _windows(
        self, period: str,
        start: date | None = None, end: date | None = None,
    ) -> dict[str, Any]:
        from src.core.exceptions import Validation

        if period == "custom":
            if start is None or end is None or start >= end:
                raise Validation("custom period requires start < end",
                                 details={"start": str(start), "end": str(end)})
            end_excl = end + timedelta(days=1)
            span = end_excl - start
            return {"start": start, "end": end_excl,
                    "prev_start": start - span, "prev_end": start,
                    "word": f"{start.isoformat()} – {end.isoformat()}",
                    "label_word": "in range"}
        if period not in _PERIODS:
            raise Validation(f"period must be one of {_PERIODS} or 'custom'",
                             details={"period": period})
        from src.services.org_settings_service import OrgSettingsService
        from src.services.revenue_guards import (
            fiscal_year_and_period,
            fiscal_year_bounds,
        )

        settings = await OrgSettingsService(self.session, self.actor).get_settings()
        sm = int(settings.fiscal_year_start_month or 1)
        today = datetime.now(UTC).date()
        if period == "week":
            start = today - timedelta(days=today.weekday())
            end = start + timedelta(days=7)
            prev_start, prev_end = start - timedelta(days=7), start
        elif period == "month":
            start = today.replace(day=1)
            end = _add_months(start, 1)
            prev_start, prev_end = _add_months(start, -1), start
        elif period == "quarter":
            fy, fperiod = fiscal_year_and_period(today, sm)
            q = (fperiod - 1) // 3 + 1
            fy_start, _ = fiscal_year_bounds(fy, sm)
            start = _add_months(fy_start, (q - 1) * 3)
            end = _add_months(start, 3)
            prev_start, prev_end = _add_months(start, -3), start
        else:
            fy, _ = fiscal_year_and_period(today, sm)
            start, end = fiscal_year_bounds(fy, sm)
            prev_start, prev_end = fiscal_year_bounds(fy - 1, sm)
        return {"start": start, "end": end, "prev_start": prev_start,
                "prev_end": prev_end, "word": _WORD[period],
                "label_word": _WORD[period]}

    async def opportunities(
        self, *, period: str = "quarter",
        start: date | None = None, end: date | None = None,
    ) -> dict[str, Any]:
        from src.models.opportunity import CloseOutcome, Opportunity

        w = await self._windows(period, start, end)

        async def _n(*conds) -> int:
            stmt = (select(func.count(Opportunity.id))
                    .where(Opportunity.org_id == self.org_id)
                    .where(Opportunity.is_deleted.is_(False)))
            stmt = self.apply_region_scope(stmt, Opportunity.region_id)
            stmt = self.apply_ownership_scope(stmt, Opportunity.owner_user_id)
            stmt = await self.apply_restricted_partner_scope(stmt, Opportunity.account_id)
            for c in conds:
                stmt = stmt.where(c)
            return int((await self.session.execute(stmt)).scalar_one() or 0)

        won = await _n(Opportunity.close_outcome == CloseOutcome.WON,
                       Opportunity.close_outcome_at >= w["start"],
                       Opportunity.close_outcome_at < w["end"])
        won_prev = await _n(Opportunity.close_outcome == CloseOutcome.WON,
                            Opportunity.close_outcome_at >= w["prev_start"],
                            Opportunity.close_outcome_at < w["prev_end"])
        lost = await _n(Opportunity.close_outcome == CloseOutcome.LOST,
                        Opportunity.close_outcome_at >= w["start"],
                        Opportunity.close_outcome_at < w["end"])
        closing = await _n(Opportunity.close_outcome.is_(None),
                           Opportunity.expected_close_date.is_not(None),
                           Opportunity.expected_close_date >= w["start"],
                           Opportunity.expected_close_date < w["end"])
        open_n = await _n(Opportunity.close_outcome.is_(None))
        decided = won + lost

        from src.models.opportunity import OppHeat, OppStage

        stage_counts = {st.value: await _n(Opportunity.stage == st)
                        for st in OppStage}
        open_stage_counts = {
            st.value: await _n(Opportunity.stage == st,
                               Opportunity.close_outcome.is_(None))
            for st in OppStage
        }
        tcv_stmt = (select(func.coalesce(func.sum(Opportunity.tcv_amount), 0))
                    .where(Opportunity.org_id == self.org_id)
                    .where(Opportunity.is_deleted.is_(False)))
        tcv_stmt = self.apply_region_scope(tcv_stmt, Opportunity.region_id)
        tcv_stmt = self.apply_ownership_scope(tcv_stmt, Opportunity.owner_user_id)
        tcv_stmt = await self.apply_restricted_partner_scope(
            tcv_stmt, Opportunity.account_id)
        total_tcv = float((await self.session.execute(tcv_stmt)).scalar_one() or 0)
        cur_stmt = (select(Opportunity.tcv_currency, func.count())
                    .where(Opportunity.org_id == self.org_id)
                    .where(Opportunity.is_deleted.is_(False))
                    .group_by(Opportunity.tcv_currency))
        cur_stmt = self.apply_region_scope(cur_stmt, Opportunity.region_id)
        cur_stmt = self.apply_ownership_scope(cur_stmt, Opportunity.owner_user_id)
        cur_stmt = await self.apply_restricted_partner_scope(
            cur_stmt, Opportunity.account_id)
        currencies = {c: n for c, n in (await self.session.execute(cur_stmt)).all()}
        board = {
            "all": await _n(),
            "open": open_n,
            "stages": stage_counts,
            "open_stages": open_stage_counts,
            "won": await _n(Opportunity.close_outcome == CloseOutcome.WON),
            "lost": await _n(Opportunity.close_outcome == CloseOutcome.LOST),
            "hot": await _n(Opportunity.heat == OppHeat.HOT,
                            Opportunity.close_outcome.is_(None)),
            "high_prob": await _n(Opportunity.probability_pct >= 70,
                                  Opportunity.close_outcome.is_(None)),
            "total_tcv": total_tcv,
            "currencies": currencies,
        }
        win_rate = round(won / decided * 100, 1) if decided else 0.0
        word = w["word"]
        label_word = w["label_word"]
        tiles = [
            {"key": "open_opps", "label": "Open opportunities", "unit": "count",
             "value": open_n, "currency": None,
             "so_what": (f"{open_n} open in your view (now)" if open_n
                         else "No open opportunities in view"),
             "drill_to": "/opportunities?open_only=true"},
            {"key": "won_period", "label": f"Won {label_word}", "unit": "count",
             "value": won, "currency": None,
             "so_what": f"{won} won {word} ({won_prev} prior period)",
             "delta": _count_delta(won, won_prev),
             "drill_to": (f"/opportunities?filter=closed_won"
                          f"&outcome_from={w['start'].isoformat()}"
                          f"&outcome_to={w['end'].isoformat()}")},
            {"key": "win_rate", "label": f"Win rate {label_word}", "unit": "percent",
             "value": win_rate, "currency": None,
             "so_what": (f"{won} won of {decided} decided {word}"
                         if decided else f"No deals decided {word}"),
             "drill_to": (f"/opportunities?outcome_from={w['start'].isoformat()}"
                          f"&outcome_to={w['end'].isoformat()}")},
            {"key": "closing_soon", "label": f"Closing {label_word}", "unit": "count",
             "value": closing, "currency": None,
             "so_what": (f"{closing} due to close {word} (any stage) — chase them"
                         if closing else f"Nothing scheduled to close {word}"),
             "drill_to": (f"/opportunities?open_only=true"
                          f"&close_date_from={w['start'].isoformat()}"
                          f"&close_date_to={w['end'].isoformat()}")},
        ]
        return {"entity": "opportunities", "period": period, "tiles": tiles,
                "board": board}

    async def accounts(self) -> dict[str, Any]:
        from src.models.account import Account
        from src.models.activity_transcript import Activity
        from src.models.contact import Contact
        from src.models.opportunity import Opportunity

        async def _count_accounts(*conds) -> int:
            stmt = (select(func.count(Account.id))
                    .where(Account.org_id == self.org_id)
                    .where(Account.is_deleted.is_(False)))
            stmt = self.apply_region_scope(stmt, Account.region_id)
            stmt = self.apply_ownership_scope(stmt, Account.owner_user_id)
            stmt = await self.apply_restricted_partner_scope(stmt, Account.id)
            for c in conds:
                stmt = stmt.where(c)
            return int((await self.session.execute(stmt)).scalar_one() or 0)

        total = await _count_accounts()
        from src.models.account import RevenueBand

        bands = {b.value: await _count_accounts(Account.revenue_band == b)
                 for b in RevenueBand}

        c_acct = aliased(Account)
        c_stmt = (select(func.count(Contact.id))
                  .outerjoin(c_acct, c_acct.id == Contact.account_id)
                  .where(Contact.org_id == self.org_id)
                  .where(Contact.is_deleted.is_(False)))
        c_stmt = self.apply_region_scope(c_stmt, c_acct.region_id)
        c_stmt = self.apply_ownership_scope(c_stmt, Contact.owner_user_id)
        c_stmt = await self.apply_restricted_partner_scope(c_stmt, Contact.account_id)
        contacts = int((await self.session.execute(c_stmt)).scalar_one() or 0)

        o_base = (select(func.count(Opportunity.id))
                  .where(Opportunity.org_id == self.org_id)
                  .where(Opportunity.is_deleted.is_(False))
                  .where(Opportunity.close_outcome.is_(None)))
        o_base = self.apply_region_scope(o_base, Opportunity.region_id)
        o_base = self.apply_ownership_scope(o_base, Opportunity.owner_user_id)
        o_base = await self.apply_restricted_partner_scope(o_base, Opportunity.account_id)
        open_opps = int((await self.session.execute(o_base)).scalar_one() or 0)

        v_stmt = (select(func.coalesce(func.sum(Opportunity.tcv_amount), 0))
                  .where(Opportunity.org_id == self.org_id)
                  .where(Opportunity.is_deleted.is_(False))
                  .where(Opportunity.close_outcome.is_(None)))
        v_stmt = self.apply_region_scope(v_stmt, Opportunity.region_id)
        v_stmt = self.apply_ownership_scope(v_stmt, Opportunity.owner_user_id)
        v_stmt = await self.apply_restricted_partner_scope(v_stmt, Opportunity.account_id)
        open_tcv = float((await self.session.execute(v_stmt)).scalar_one() or 0)

        since = datetime.now(UTC) - timedelta(days=30)
        a_acct = aliased(Account)
        a_stmt = (select(func.count(func.distinct(Activity.account_id)))
                  .join(a_acct, a_acct.id == Activity.account_id)
                  .where(Activity.org_id == self.org_id)
                  .where(Activity.account_id.is_not(None))
                  .where(Activity.occurred_at >= since)
                  .where(a_acct.is_deleted.is_(False)))
        a_stmt = self.apply_region_scope(a_stmt, a_acct.region_id)
        a_stmt = self.apply_ownership_scope(a_stmt, a_acct.owner_user_id)
        a_stmt = await self.apply_restricted_partner_scope(a_stmt, Activity.account_id)
        active_30d = int((await self.session.execute(a_stmt)).scalar_one() or 0)

        return {
            "entity": "accounts",
            "total": total,
            "bands": bands,
            "contacts": contacts,
            "open_opportunities": open_opps,
            "open_tcv": open_tcv,
            "active_last_30d": active_30d,
        }

    async def leads(
        self, *, period: str = "quarter",
        start: date | None = None, end: date | None = None,
    ) -> dict[str, Any]:
        from sqlalchemy import and_, or_

        from src.models.lead import Lead, LeadStatus, SqlStatus

        w = await self._windows(period, start, end)

        _TERMINAL = (LeadStatus.CONVERTED, LeadStatus.DISQUALIFIED)
        _visible = or_(
            Lead.is_deleted.is_(False),
            and_(Lead.is_deleted.is_(True), Lead.status.in_(_TERMINAL)),
        )

        async def _n(*conds) -> int:
            stmt = (select(func.count(Lead.id))
                    .where(Lead.org_id == self.org_id)
                    .where(_visible))
            stmt = self.apply_region_scope(stmt, Lead.region_id)
            stmt = self.apply_ownership_scope(stmt, Lead.owner_user_id)
            if self.actor.is_restricted_partner:
                allow = await self.get_allowed_account_ids()
                stmt = stmt.where(Lead.account_id.in_(allow))
            for c in conds:
                stmt = stmt.where(c)
            return int((await self.session.execute(stmt)).scalar_one() or 0)

        new_n = await _n(Lead.created_at >= w["start"], Lead.created_at < w["end"])
        new_prev = await _n(Lead.created_at >= w["prev_start"],
                            Lead.created_at < w["prev_end"])
        open_n = await _n(Lead.status.notin_([LeadStatus.CONVERTED, LeadStatus.DISQUALIFIED]))
        qualified = await _n(Lead.sql_status == SqlStatus.APPROVED,
                             Lead.converted_opportunity_id.is_(None))
        converted = await _n(Lead.status == LeadStatus.CONVERTED)
        disqualified = await _n(Lead.status == LeadStatus.DISQUALIFIED)

        from src.models.lead import MqlStatus

        _LIFECYCLE = (
            LeadStatus.NEW, LeadStatus.ATTEMPTING_CONTACT, LeadStatus.ENGAGED,
            LeadStatus.QUALIFIED, LeadStatus.CONVERTED, LeadStatus.DISQUALIFIED,
        )
        pipeline = {
            "all": await _n(),
            **{st.value: await _n(Lead.status == st) for st in _LIFECYCLE},
            "mql_pending": await _n(Lead.mql_status == MqlStatus.PENDING),
            "mql_approved": await _n(Lead.mql_status == MqlStatus.APPROVED),
            "mql_rejected": await _n(Lead.mql_status == MqlStatus.REJECTED),
            "sql_approved": await _n(Lead.sql_status == SqlStatus.APPROVED),
            "sql_rejected": await _n(Lead.sql_status == SqlStatus.REJECTED),
        }
        decided = converted + disqualified
        conv_rate = round(converted / decided * 100, 1) if decided else 0.0
        word = w["word"]
        label_word = w["label_word"]
        tiles = [
            {"key": "open_leads", "label": "Open leads", "unit": "count",
             "value": open_n, "currency": None,
             "so_what": (f"{open_n} lead(s) still in play (now)" if open_n
                         else "No open leads in view"),
             "drill_to": ("/leads?include_terminal=false"
                          "&status=new,attempting_contact,engaged,qualified")},
            {"key": "new_period", "label": f"New {label_word}", "unit": "count",
             "value": new_n, "currency": None,
             "so_what": f"{new_n} new {word} ({new_prev} prior period)",
             "delta": _count_delta(new_n, new_prev),
             "drill_to": (f"/leads?include_terminal=true"
                          f"&date_from={w['start'].isoformat()}"
                          f"&date_to={(w['end'] - timedelta(days=1)).isoformat()}")},
            {"key": "qualified_leads", "label": "Qualified to convert", "unit": "count",
             "value": qualified, "currency": None,
             "so_what": (f"{qualified} qualified — convert them (now)"
                         if qualified else "No qualified leads waiting"),
             "drill_to": "/leads?status=qualified&include_terminal=false"},
            {"key": "conversion_rate", "label": "Conversion rate", "unit": "percent",
             "value": conv_rate, "currency": None,
             "so_what": (f"{converted} converted of {decided} decided leads (all-time)"
                         if decided else "No leads decided yet"),
             "drill_to": "/leads?status=converted&include_terminal=true"},
        ]
        return {"entity": "leads", "period": period, "tiles": tiles,
                "pipeline": pipeline}
