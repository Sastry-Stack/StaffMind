"""Revenue Intelligence — the executive briefing composer (MVP-3).

COMPOSITION ONLY. It assembles the CRO's morning briefing from what the
one revenue brain already produced — it never re-derives a revenue number
(the Formula Library / Revenue Controller own that) and adds no store:

  exec summary + revenue health + movement + top wins/losses + largest
  risks + largest opportunities + forecast intelligence + ranked executive
  recommendations + the forecast-call agenda.

Reuses: RevenueControllerService (review/latest_review/movement — the
metrics + insights + narrative), DealCoachService.worry_ranking (deal
risks), ApprovalRequestService + mission_control_rules (approval
categories + the forecast brief), and revenue_scenario_rules (what-ifs via
the Formula Library). Read-only; leadership-gated like Mission Control.
"""

from __future__ import annotations

import statistics
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select

from src.core.exceptions import PermissionDenied
from src.services import revenue_formulas, revenue_scenario_rules
from src.services.base import LEADERSHIP_ROLES, TenantScopedService

_TOP_N = 5


class RevenueIntelligenceService(TenantScopedService):
    def _gate(self) -> None:
        # Executive surface — reps live in Today, not here (mirrors Mission
        # Control). sales_manager+ and leadership only.
        if self.actor.role not in (LEADERSHIP_ROLES | {"sales_manager"}):
            raise PermissionDenied(
                "Revenue Intelligence is a leadership surface — see Today.",
                details={"role": self.actor.role},
            )

    async def briefing(
        self, *, fiscal_year: int | None = None, refresh: bool = False
    ) -> dict[str, Any]:
        """Compose the CRO briefing over the ONE revenue brain.

        `refresh=True` runs a NEW Revenue Controller review first, instead of
        reusing the latest persisted one. Reported live: the panel read
        "Generated <today> … data as of <six days ago>", because the default
        path prefers `latest_review()` — so week-old numbers and narrative were
        rendered beside the page's own live KPIs, with nothing in the UI able to
        force a recompute. Refresh is the on-demand door; it costs an LLM
        narration call, so it is never implicit.
        """
        self._gate()
        from src.services.deal_coach_service import DealCoachService
        from src.services.mission_control_rules import (
            build_forecast_brief,
            categorize_approvals,
        )
        from src.services.org_settings_service import OrgSettingsService
        from src.services.revenue_controller_service import RevenueControllerService
        from src.services.revenue_guards import (
            fiscal_year_and_period,
            fiscal_year_bounds,
        )

        generated_at = datetime.now(UTC)
        # The org FISCAL year, not the calendar one. Every number below is
        # already fiscal-honest (they come from cumulative_forecast), but this
        # LABEL was `generated_at.year` -- so on any org whose year does not
        # start in January the briefing named the wrong year, and the window
        # published below would have drilled into it (rule 5).
        settings = await OrgSettingsService(self.session, self.actor).get_settings()
        start_month = int(settings.fiscal_year_start_month or 1)
        fy = fiscal_year or fiscal_year_and_period(generated_at, start_month)[0]
        fy_start, fy_end = fiscal_year_bounds(fy, start_month)
        rc = RevenueControllerService(self.session, self.actor)
        if refresh:
            review = await rc.review(fiscal_year=fy, trigger="briefing_refresh")
        else:
            review = await rc.latest_review(fiscal_year=fy) or await rc.review(
                fiscal_year=fy, trigger="briefing"
            )
        metrics = review.metrics or {}
        insights = review.insights or []
        movement = await rc.movement(fiscal_year=fy)
        worries = await DealCoachService(self.session, self.actor).worry_ranking(
            limit=_TOP_N
        )
        from src.services.approval_request_service import ApprovalRequestService

        pending = await ApprovalRequestService(self.session, self.actor).list_requests(
            status="pending", limit=100
        )
        approvals = categorize_approvals(
            [{"id": str(r.id), "request_type": r.request_type,
              "sla_due_at": r.sla_due_at, "entity_type": r.entity_type,
              "entity_id": r.entity_id}
             for r in pending],
            now=datetime.now(UTC),
        )
        brief = build_forecast_brief(movement, insights, worries)

        top_wins, top_losses = await self._top_wins_losses(fy)

        # Track every briefing generation (leadership exec surface) + stamp the
        # response so the UI can show when it ran and how fresh the data is.
        review_as_of = getattr(review, "created_at", None)
        # How old the underlying review is, in seconds. The UI needs the AGE,
        # not just the timestamp: printing two dates and leaving the reader to
        # subtract them is how a six-day-old briefing passed for a current one.
        review_age_seconds: float | None = None
        if review_as_of is not None:
            as_of = review_as_of
            if as_of.tzinfo is None:  # naive rows predate the tz-aware column
                as_of = as_of.replace(tzinfo=UTC)
            review_age_seconds = max(0.0, (generated_at - as_of).total_seconds())
        await self.write_audit(
            action="revenue_briefing.generated",
            entity_type="revenue_reviews",
            entity_id=getattr(review, "id", None),
            context={
                "fiscal_year": fy,
                "generated_at": generated_at.isoformat(),
                "review_as_of": review_as_of.isoformat() if review_as_of else None,
                "refresh": refresh,
            },
        )
        return {
            "fiscal_year": fy,
            # The window these figures cover, so a drill-through lands on the
            # same population. `period_end` is EXCLUSIVE.
            "period_start": fy_start.isoformat(),
            "period_end": fy_end.isoformat(),
            "generated_at": generated_at.isoformat(),
            "review_as_of": review_as_of.isoformat() if review_as_of else None,
            "review_age_seconds": review_age_seconds,
            "refreshed": refresh,
            "reporting_currency": metrics.get("reporting_currency"),
            "fx_indicative": metrics.get("fx_indicative"),
            "executive_summary": review.narrative,
            "revenue_health": self._revenue_health(metrics),
            "movement": movement,
            "top_wins": top_wins,
            "top_losses": top_losses,
            "largest_risks": worries,
            "largest_opportunities": self._largest_opportunities(metrics),
            "forecast_intelligence": await self._forecast_intelligence(fy, metrics, insights),
            "recommendations": self._recommendations(insights, worries, approvals),
            "leadership_agenda": brief.get("agenda"),
            "required_decisions": brief.get("discuss"),
            "weak_assumptions": brief.get("weak_assumptions"),
            "evidence_refs": review.evidence_refs,
        }

    async def scenario(
        self, *, scenario: dict[str, Any], fiscal_year: int | None = None
    ) -> dict[str, Any]:
        """Run a what-if against the current revenue truth — recomputed via
        the Formula Library, never invented."""
        self._gate()
        from src.services.revenue_controller_service import RevenueControllerService

        fy = fiscal_year or datetime.now(UTC).year
        rc = RevenueControllerService(self.session, self.actor)
        review = await rc.latest_review(fiscal_year=fy) or await rc.review(
            fiscal_year=fy, trigger="scenario"
        )
        m = review.metrics or {}
        result = revenue_scenario_rules.run_scenario(
            target=m.get("target", 0),
            won_to_date=m.get("won_to_date", 0),
            weighted_pipeline=m.get("weighted_pipeline", 0),
            scenario=scenario,
        )
        await self.write_audit(
            action="revenue_intelligence.scenario",
            entity_type="revenue_reviews",
            entity_id=review.id,
            context={"scenario_type": scenario.get("type")},
        )
        return result

    # ── composition helpers (no revenue re-derivation) ─────────────────────
    def _revenue_health(self, m: dict[str, Any]) -> dict[str, Any]:
        target = float(m.get("target") or 0)
        won = float(m.get("won_to_date") or 0)
        elapsed = float(m.get("elapsed_fraction") or 0)
        # Rule 5: attainment lives ONCE, in the Formula Library — consume it,
        # never re-derive won/target here.
        att = revenue_formulas.attainment(Decimal(str(won)), Decimal(str(target)))
        attainment = float(att) if att is not None else None
        pace = "on_track"
        if attainment is not None and elapsed:
            if attainment + 0.10 < elapsed:
                pace = "behind"
            elif attainment > elapsed + 0.10:
                pace = "ahead"
        return {
            "target": m.get("target"),
            "won_to_date": won,
            "won_provisional": m.get("won_provisional"),
            "weighted_pipeline": m.get("weighted_pipeline"),
            "gap": m.get("gap"),
            "coverage": m.get("coverage"),
            "attainment": attainment,
            "elapsed_fraction": elapsed,
            "pace": pace,
            "pace_evidence": (
                f"{(attainment or 0) * 100:.0f}% of target booked with "
                f"{elapsed * 100:.0f}% of the year elapsed."
            ),
        }

    def _largest_opportunities(self, m: dict[str, Any]) -> list[dict[str, Any]]:
        deals = list(m.get("open_deals") or [])
        deals.sort(key=lambda d: float(d.get("weighted") or 0), reverse=True)
        return [
            {"id": d.get("id"), "name": d.get("name"),
             "weighted": d.get("weighted"), "stage": d.get("stage"),
             "evidence_refs": [f"opportunity:{d.get('id')}"]}
            for d in deals[:_TOP_N]
        ]

    async def _top_wins_losses(
        self, fy: int
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        from src.models.opportunity import CloseOutcome
        from src.services.opportunity_service import OpportunityService
        from src.services.revenue_guards import in_fiscal_year

        svc = OpportunityService(self.session, self.actor)
        wins_raw, _ = await svc.list(close_outcome=CloseOutcome.WON, limit=200)
        losses_raw, _ = await svc.list(close_outcome=CloseOutcome.LOST, limit=200)

        # Both wins and losses resolve through `booked_amount`: a win reports
        # what it actually booked, and a loss has no captured amount to find so
        # it reports its estimate — which is what "the biggest deal we lost"
        # means. `basis` rides along so the CRO can see which figures are
        # outcomes and which are still estimates (rule 3: no number presented
        # as more certain than it is).
        from src.services.booked_amount import booked_amount

        def _fmt(o: Any) -> dict[str, Any]:
            booked = booked_amount(o)
            return {"id": str(o.id), "name": o.name,
                    "tcv": str(booked.amount) if booked.amount is not None else None,
                    "currency": booked.currency,
                    "amount_basis": booked.basis,
                    "evidence_refs": [f"opportunity:{o.id}"]}

        def _top(rows: list[Any]) -> list[dict[str, Any]]:
            fy_rows = [o for o in rows if in_fiscal_year(o.close_outcome_at, fy, 1)]
            # Ranked on the SAME number that is displayed. Sorting on the
            # estimate while showing the booked figure would produce a "top
            # wins" list that is visibly out of order.
            fy_rows.sort(
                key=lambda o: float(booked_amount(o).amount or 0), reverse=True
            )
            return [_fmt(o) for o in fy_rows[:_TOP_N]]

        return _top(wins_raw), _top(losses_raw)

    async def _forecast_intelligence(
        self, fy: int, m: dict[str, Any], insights: list[dict[str, Any]]
    ) -> dict[str, Any]:
        """Explained forecast-quality observations — coverage, concentration,
        late-period dependency, close-date hygiene (from the Controller's own
        insights) + volatility (from snapshot history). No fake confidence:
        every observation cites its figures."""
        from src.models.revenue_review import RevenueSnapshot

        codes = {"coverage_gap", "concentration_risk", "late_period_dependency",
                 "close_date_hygiene", "bookings_momentum_drop"}
        observations = [
            {"code": i["code"], "severity": i.get("severity"),
             "evidence": i.get("evidence"),
             "action": (i.get("coaching") or {}).get("action")}
            for i in insights if i.get("code") in codes
        ]

        snaps = (
            await self.session.execute(
                select(RevenueSnapshot)
                .where(RevenueSnapshot.org_id == self.org_id,
                       RevenueSnapshot.fiscal_year == fy)
                .order_by(RevenueSnapshot.created_at.desc())
                .limit(8)
            )
        ).scalars().all()
        won_series = [float((s.payload or {}).get("won_to_date") or 0) for s in snaps]
        volatility = None
        if len(won_series) >= 2:
            volatility = {
                "weighted_pipeline_stdev": round(statistics.pstdev(
                    [float((s.payload or {}).get("weighted_pipeline") or 0) for s in snaps]
                ), 2),
                "samples": len(snaps),
                "evidence": f"Computed over the last {len(snaps)} daily snapshots.",
            }
        else:
            volatility = {"samples": len(snaps),
                          "note": "Volatility needs ≥2 snapshots — the cadence is building it."}

        return {
            "coverage": m.get("coverage"),
            "late_period_weighted": m.get("late_period_weighted"),
            "stale_close_weighted": m.get("stale_close_weighted"),
            "close_past_count": m.get("close_past_count"),
            "observations": observations,
            "volatility": volatility,
        }

    def _recommendations(
        self,
        insights: list[dict[str, Any]],
        worries: list[dict[str, Any]],
        approvals: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Rank executive actions from the specialists' conclusions — every
        item carries why + evidence + business impact + expected outcome +
        priority. Composition, not a new recommendation brain."""
        recs: list[dict[str, Any]] = []
        overdue = [a for a in approvals if a.get("past_sla")]
        for i in insights:
            c = i.get("coaching") or {}
            recs.append({
                "code": i["code"],
                "why": f"{i['code'].replace('_', ' ')} ({i.get('severity')}).",
                "evidence": i.get("evidence") or [],
                "business_impact": c.get("impact"),
                "expected_outcome": c.get("expected_outcome"),
                "action": c.get("action"),
                "priority": c.get("priority", 3),
                "source": "revenue_controller",
            })
        for w in worries[:3]:
            recs.append({
                "code": "executive_attention",
                "why": f"{w.get('opportunity_name')} is among the most at-risk deals.",
                "evidence": [f"assessment:{w.get('assessment_id')}"],
                "business_impact": "A slip here moves the quarter.",
                "expected_outcome": "Executive sponsorship de-risks the deal.",
                "action": f"Give {w.get('opportunity_name')} executive attention.",
                "priority": 1,
                "source": "deal_coach",
            })
        if overdue:
            recs.append({
                "code": "clear_approval_bottleneck",
                "why": f"{len(overdue)} approval(s) are past SLA and block revenue.",
                "evidence": [f"approval:{a.get('id')}" for a in overdue[:5]],
                "business_impact": "Blocked approvals delay bookings.",
                "expected_outcome": "Unblocking releases the pending revenue.",
                "action": "Clear the overdue approval queue.",
                "priority": 1,
                "source": "action_engine",
            })
        recs.sort(key=lambda r: r.get("priority", 3))
        return recs
