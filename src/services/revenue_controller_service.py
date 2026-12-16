"""The Revenue Controller — the organization's AI revenue executive
(MISSION-006).

CONSUMES the Revenue Domain, never re-derives it: metrics come from the
existing `cumulative_forecast` and `booked_revenue_runrate` (the M001-fixed,
FY-honest computations) plus the scoped pipeline rows. The pure rules
(revenue_controller_rules) turn them into evidence-cited insights; the LLM
narrates the CRO's read (explanation only, deterministic fallback); movement
is a deterministic diff between cadence snapshots (RD §G.3's time machine).

It never changes revenue, forecasts, targets, or actuals — it reasons,
explains, challenges, and its insights flow to Today and Ask StaffMind.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select

from src.core.exceptions import PermissionDenied
from src.core.logging import get_logger
from src.models.revenue_review import RevenueReview, RevenueSnapshot
from src.services.base import LEADERSHIP_ROLES, TenantScopedService
from src.services.revenue_controller_rules import (
    derive_insights,
    explain_movement,
    fiscal_elapsed_fraction,
)

log = get_logger(__name__)

PROMPT_VERSION = "revenue_controller.read.v1"
_SNAPSHOT_MIN_AGE_HOURS = 20  # opportunistic cadence: at most one per day


class RevenueControllerService(TenantScopedService):
    # Org revenue truth (target/coverage/gap/insights/narrative) is a
    # LEADERSHIP surface — every sibling composer gates it (Mission
    # Control, Autonomous Ops, revenue_briefing); this service was the
    # one ungated door. sales_manager scope IS the team view.
    _ALLOWED_ROLES = LEADERSHIP_ROLES | {"sales_manager"}

    def _gate(self) -> None:
        if self.actor.role not in self._ALLOWED_ROLES:
            raise PermissionDenied(
                "The revenue review is a leadership surface.",
            )

    # ── Review (the reasoning run) ───────────────────────────────────────

    async def review(
        self, *, fiscal_year: int | None = None, trigger: str = "on_demand"
    ) -> RevenueReview:
        self._gate()
        fy = fiscal_year or datetime.now(UTC).year
        metrics, evidence_refs = await self._consume_metrics(fy)
        insights = derive_insights(metrics)
        narrative, decision_id = await self._narrate(fy, metrics, insights)

        review = RevenueReview(
            org_id=self.org_id,
            fiscal_year=fy,
            trigger=trigger,
            metrics=json.loads(json.dumps(metrics, default=str)),
            insights=insights,
            narrative=narrative,
            evidence_refs=evidence_refs,
            agent_decision_id=decision_id,
        )
        self.session.add(review)
        await self.session.flush()
        await self.write_audit(
            action="revenue_controller.reviewed",
            entity_type="revenue_reviews",
            entity_id=review.id,
            context={
                "fiscal_year": fy,
                "trigger": trigger,
                "insight_codes": [i["code"] for i in insights],
            },
        )
        await self._ensure_snapshot(fy, metrics)
        return review

    async def latest_review(self, *, fiscal_year: int | None = None) -> RevenueReview | None:
        self._gate()
        fy = fiscal_year or datetime.now(UTC).year
        return (
            await self.session.execute(
                select(RevenueReview)
                .where(
                    RevenueReview.org_id == self.org_id,
                    RevenueReview.fiscal_year == fy,
                )
                .order_by(RevenueReview.created_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()

    # ── Movement (the time machine) ──────────────────────────────────────

    async def movement(self, *, fiscal_year: int | None = None) -> dict[str, Any]:
        """What changed between the two most recent snapshots — deterministic
        attribution (won delta, entered/left/resized pipeline). Honest when
        history is thin: one snapshot means 'no baseline yet', never a guess."""
        self._gate()
        fy = fiscal_year or datetime.now(UTC).year
        snaps = (
            (
                await self.session.execute(
                    select(RevenueSnapshot)
                    .where(
                        RevenueSnapshot.org_id == self.org_id,
                        RevenueSnapshot.fiscal_year == fy,
                    )
                    .order_by(RevenueSnapshot.created_at.desc())
                    .limit(2)
                )
            )
            .scalars()
            .all()
        )
        if len(snaps) < 2:
            return {
                "baseline": False,
                "note": "Not enough snapshot history yet — movement needs two "
                "photos of the book. The daily cadence is building it.",
            }
        current, previous = snaps[0], snaps[1]
        mv = explain_movement(previous.payload, current.payload)
        mv["baseline"] = True
        mv["from"] = previous.created_at.isoformat()
        mv["to"] = current.created_at.isoformat()
        mv["evidence_refs"] = [f"snapshot:{previous.id}", f"snapshot:{current.id}"]
        return mv

    async def metric_movement(self, *, fiscal_year: int | None = None) -> dict[str, Any]:
        """Day-over-day deltas of the HEADLINE FY metrics (won / weighted
        pipeline / gap / attainment) from the two most-recent snapshots — the
        source for the Today KPI trend chips (the 'so what' the vision doc
        requires; a naked number is banned). Honest 'no baseline' when history
        is thin (one photo of the book can't move). gap/attainment are derived
        through the Formula Library (never a new formula) from the stored
        target/won; won/weighted are stored, diffed directly."""
        from decimal import Decimal

        from src.services import revenue_formulas as rf

        self._gate()
        fy = fiscal_year or datetime.now(UTC).year
        snaps = (
            (
                await self.session.execute(
                    select(RevenueSnapshot)
                    .where(
                        RevenueSnapshot.org_id == self.org_id,
                        RevenueSnapshot.fiscal_year == fy,
                    )
                    .order_by(RevenueSnapshot.created_at.desc())
                    .limit(2)
                )
            )
            .scalars()
            .all()
        )
        if len(snaps) < 2:
            return {"baseline": False}
        curr, prev = snaps[0].payload, snaps[1].payload

        def num(p: dict, k: str) -> float:
            return float(p.get(k) or 0)

        def att_pct(p: dict) -> float | None:
            a = rf.attainment(
                Decimal(str(num(p, "won_to_date"))),
                Decimal(str(num(p, "target"))),
            )
            return float(a) * 100 if a is not None else None

        def gap_of(p: dict) -> float:
            return float(
                rf.gap(
                    Decimal(str(num(p, "target"))),
                    Decimal(str(num(p, "won_to_date"))),
                )
            )

        a_c, a_p = att_pct(curr), att_pct(prev)
        return {
            "baseline": True,
            "won_to_date": num(curr, "won_to_date") - num(prev, "won_to_date"),
            "weighted_pipeline": num(curr, "weighted_pipeline")
            - num(prev, "weighted_pipeline"),
            "gap": gap_of(curr) - gap_of(prev),
            "attainment_pp": (a_c - a_p) if (a_c is not None and a_p is not None) else None,
            "from": snaps[1].created_at.isoformat(),
            "to": snaps[0].created_at.isoformat(),
        }

    async def snapshot(self, *, fiscal_year: int | None = None) -> RevenueSnapshot:
        fy = fiscal_year or datetime.now(UTC).year
        metrics, _ = await self._consume_metrics(fy)
        return await self._write_snapshot(fy, metrics)

    # ── Consumption (the Revenue Domain owns every formula) ─────────────

    async def _consume_metrics(self, fy: int) -> tuple[dict[str, Any], list[str]]:
        """Everything here is CONSUMED from the Revenue Domain — the
        Controller computes no revenue number of its own (one-brain law,
        CTO-REVIEW-V1 D-1). Aggregates cover the FULL scoped book (C-4 —
        the old 200-row scan silently mis-stated any org past 200 deals,
        and baked the error into immutable snapshots). Momentum compares
        TRUE rolling 30-day windows (M-12 — the old month-to-date vs
        full-prior-month comparison false-alarmed leadership every
        month-start)."""
        from src.services.org_settings_service import OrgSettingsService
        from src.services.target_forecast_service import ForecastService

        tf = ForecastService(self.session, self.actor)
        cumulative = await tf.cumulative_forecast(fy)
        reporting = cumulative["reporting_currency"]
        book = await tf.open_book(fiscal_year=fy, reporting_currency=reporting)

        settings = await OrgSettingsService(self.session, self.actor).get_settings()
        start_month = int(settings.fiscal_year_start_month or 1)

        now = datetime.now(UTC)
        today = now.date()
        recent = await tf.bookings_in_window(
            start=today - timedelta(days=30),
            end=today + timedelta(days=1),
            reporting_currency=reporting,
        )
        prior = await tf.bookings_in_window(
            start=today - timedelta(days=60),
            end=today - timedelta(days=30),
            reporting_currency=reporting,
        )

        metrics = {
            "fiscal_year": fy,
            "target": float(cumulative["target"]),
            "target_level": cumulative["target_level"],
            "won_to_date": float(cumulative["won_to_date"]),
            "won_provisional": float(cumulative["won_provisional"]),
            "weighted_pipeline": float(cumulative["in_pipeline_weighted"]),
            "gap": float(cumulative["gap"]),
            "coverage": (
                float(cumulative["coverage"])
                if cumulative["coverage"] is not None
                else None
            ),
            "elapsed_fraction": fiscal_elapsed_fraction(
                today, fiscal_year=fy, start_month=start_month
            ),
            "open_deals": book["sample"],
            "open_book_weighted": book["open_book_weighted"],
            "late_period_weighted": book["late_period_weighted"],
            "stale_close_weighted": book["stale_close_weighted"],
            "close_past_count": book["close_past_count"],
            "open_deal_count": book["open_deal_count"],
            "bookings_recent_30d": float(recent),
            "bookings_prior_30d": float(prior),
            "reporting_currency": reporting,
            "fx_indicative": bool(
                cumulative["fx_indicative"] or book["fx_indicative"]
            ),
        }
        refs = [
            "formula:cumulative_forecast",
            "formula:open_book",
            "formula:bookings_in_window",
        ]
        refs += [f"opportunity:{d['id']}" for d in book["sample"][:20]]
        return metrics, refs

    # ── Narrative (explanation only) ─────────────────────────────────────

    async def _narrate(
        self, fy: int, metrics: dict[str, Any], insights: list[dict[str, Any]]
    ) -> tuple[str, uuid.UUID | None]:
        from src.integrations.llm import LLMMessage, get_llm_client
        from src.models.agent_decision import AgentDecision, HitlStatus

        fallback = self._deterministic_read(metrics, insights)
        compact = {k: v for k, v in metrics.items() if k != "open_deals"}
        compact["open_deal_count"] = len(metrics.get("open_deals") or [])
        try:
            resp = await get_llm_client().complete(
                system=(
                    "You are the Revenue Controller — an experienced CRO "
                    "reviewing the whole book. You are given METRICS and "
                    "INSIGHTS computed deterministically by the Revenue "
                    "Domain. Write the executive read: where the year truly "
                    "stands, the one thing that most threatens plan, and what "
                    "to do this week. Never introduce numbers or facts not in "
                    "the input.\n"
                    "Output the markdown read DIRECTLY — do NOT wrap it in "
                    "JSON. Keep it under ~250 words: a heading, a short "
                    "standing paragraph, the single biggest threat, and this "
                    "week's action."
                ),
                messages=[
                    LLMMessage(
                        role="user",
                        content=json.dumps(
                            {"fiscal_year": fy, "metrics": compact, "insights": insights},
                            default=str,
                        )[:12000],
                    )
                ],
                # 500 cut every real read off mid-sentence (audit 2026-07-26):
                # the reply never closed its JSON, parsing failed, and the
                # boilerplate fallback was stamped as though it were the CRO's
                # read. Markdown-direct + room to finish fixes both halves.
                max_tokens=1400,
                temperature=0.2,
            )
            narrative = (resp.content or "").strip()
            if resp.provider == "mock":
                # The mock adapter echoes the prompt back ("[mock-llm reply
                # h=…] {…}"). Until 2026-07-26 this read parsed JSON, so the
                # echo failed to parse and the deterministic read was served;
                # switching to markdown-direct removed that accidental guard
                # and started stamping the echo as the CRO's executive read.
                # Mock is the DEFAULT provider in dev, so make it explicit:
                # no mock string is ever passed off as an agent narrative
                # (CLAUDE.md rule 3 — no fake AI), and no decision is stamped.
                log.info("revenue_controller.narrate_mock_provider")
                return fallback, None
            if len(narrative) < 40:
                # Nothing usable came back — take the deterministic read and
                # do NOT stamp a decision claiming the model wrote one.
                log.warning("revenue_controller.narrate_empty",
                            stop_reason=resp.stop_reason)
                return fallback, None
            if resp.truncated:
                # Markdown degrades gracefully, so we keep the partial read —
                # but it is recorded as partial, never passed off as complete.
                log.warning("revenue_controller.narrate_truncated",
                            chars=len(narrative))
        except Exception as exc:
            log.warning("revenue_controller.narrate_failed", error=str(exc))
            return fallback, None

        decision = AgentDecision(
            org_id=self.org_id,
            agent_id="revenue_controller.review",
            agent_version="1.0",
            triggered_by="review",
            input_summary=f"FY{fy} revenue review",
            output={
                "read_markdown": narrative,
                "insight_codes": [i["code"] for i in insights],
                # Honest provenance: a partial read is labelled partial.
                "truncated": bool(resp.truncated),
            },
            confidence=resp.confidence,
            rationale=resp.rationale,
            latency_ms=0,
            llm_provider=resp.provider,
            llm_cost_usd=resp.cost_usd,
            hitl_status=HitlStatus.NOT_REQUIRED,  # reasoning never mutates
            linked_entity_type="revenue_reviews",
            linked_entity_id=None,
            prompt_version=PROMPT_VERSION,
            model_name=resp.model,
            input_hash=hashlib.sha256(
                json.dumps(compact, default=str, sort_keys=True).encode()
            ).hexdigest(),
        )
        self.session.add(decision)
        await self.session.flush()
        return narrative, decision.id

    @staticmethod
    def _deterministic_read(
        metrics: dict[str, Any], insights: list[dict[str, Any]]
    ) -> str:
        head = (
            f"FY{metrics['fiscal_year']}: booked ${metrics['won_to_date']:,.0f} of "
            f"${metrics['target']:,.0f} with {metrics['elapsed_fraction'] * 100:.0f}% "
            f"of the year elapsed; weighted pipeline ${metrics['weighted_pipeline']:,.0f}."
        )
        if not insights:
            return head + " No structural concerns from the current evidence."
        lines = [head, "The evidence flags, in priority order:"]
        for i in sorted(insights, key=lambda x: x["coaching"]["priority"]):
            lines.append(
                f"- **{i['code']}** ({i['severity']}): {'; '.join(i['evidence'])}. "
                f"Do: {i['coaching']['action']}"
            )
        return "\n".join(lines)

    # ── Snapshot cadence (opportunistic + scheduled) ─────────────────────

    async def _ensure_snapshot(self, fy: int, metrics: dict[str, Any]) -> None:
        latest = (
            await self.session.execute(
                select(RevenueSnapshot)
                .where(
                    RevenueSnapshot.org_id == self.org_id,
                    RevenueSnapshot.fiscal_year == fy,
                )
                .order_by(RevenueSnapshot.created_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if latest is not None and latest.created_at is not None:
            age = datetime.now(UTC) - latest.created_at
            if age < timedelta(hours=_SNAPSHOT_MIN_AGE_HOURS):
                return
        await self._write_snapshot(fy, metrics)

    async def _write_snapshot(self, fy: int, metrics: dict[str, Any]) -> RevenueSnapshot:
        snap = RevenueSnapshot(
            org_id=self.org_id,
            fiscal_year=fy,
            payload=json.loads(
                json.dumps(
                    {
                        "won_to_date": metrics["won_to_date"],
                        "won_provisional": metrics.get("won_provisional"),
                        "weighted_pipeline": metrics["weighted_pipeline"],
                        "open_book_weighted": metrics.get("open_book_weighted"),
                        "target": metrics["target"],
                        "reporting_currency": metrics.get("reporting_currency"),
                        "open_deals": metrics["open_deals"],
                    },
                    default=str,
                )
            ),
        )
        self.session.add(snap)
        await self.session.flush()
        return snap
