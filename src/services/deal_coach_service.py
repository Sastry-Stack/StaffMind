"""The Deal Coach — the organization's AI sales strategist (MISSION-004).

Owns REASONING, never execution: it studies the evidence (meeting memory,
commitments, activity stream, threading, timing), derives risks through the
deterministic rules (coach_rules — the LLM never computes a signal), writes
the "sales director's read" as an explanation over those facts, and coaches
with evidence + impact + action + expected outcome + priority.

Event-driven, never polling (mission law): reassessment happens when a
meeting is processed (Scribe tail), when a stage changes, or on demand.
All recommendations are L0 insights; any resulting work flows through the
Action Execution Engine via Ask StaffMind or the approval surfaces.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select

from src.core.logging import get_logger
from src.models.deal_assessment import DealAssessment
from src.services.base import TenantScopedService
from src.services.coach_rules import (
    compute_signals,
    derive_risks,
    rank_worry,
    risk_label,
    risk_score,
)
from src.services.prompt_hygiene import fence_untrusted

log = get_logger(__name__)

PROMPT_VERSION = "deal_coach.read.v1"
_EVIDENCE_WINDOW_DAYS = 90


class DealCoachService(TenantScopedService):
    # ── Assess ───────────────────────────────────────────────────────────

    async def assess(
        self, opportunity_id: uuid.UUID, *, trigger: str = "on_demand",
        narrate: bool = True,
    ) -> DealAssessment:
        """Gather evidence (scoped), derive signals+risks (deterministic),
        narrate (LLM, explanation only), persist, and notify the owner when
        a NEW high-severity risk appeared since the previous assessment.

        `narrate=False` skips the LLM entirely (the signals/risks/score are all
        deterministic) — used to seed off a request/GET path without paying the
        LLM latency; a follow-up event-driven assessment adds the narrative."""
        from src.services.opportunity_service import OpportunityService

        opp = await OpportunityService(self.session, self.actor).get(opportunity_id)
        evidence, evidence_refs = await self._gather_evidence(opp)
        signals = compute_signals(evidence)
        risks = derive_risks(signals, stage=opp.stage.value)
        score = risk_score(risks)
        if narrate:
            narrative, decision_id = await self._narrate(opp, signals, risks, evidence_refs)
        else:
            narrative, decision_id = None, None

        previous = await self.latest(opportunity_id)
        assessment = DealAssessment(
            org_id=self.org_id,
            opportunity_id=opp.id,
            trigger=trigger,
            signals=json.loads(json.dumps(signals, default=str)),
            risks=risks,
            risk_score=score,
            narrative=narrative,
            evidence_refs=evidence_refs,
            agent_decision_id=decision_id,
        )
        self.session.add(assessment)
        await self.session.flush()
        await self.write_audit(
            action="deal_coach.assessed",
            entity_type="deal_assessments",
            entity_id=assessment.id,
            context={
                "opportunity_id": str(opp.id),
                "trigger": trigger,
                "risk_score": score,
                "risk_codes": [r["code"] for r in risks],
            },
        )
        await self._notify_on_new_high_risk(opp, previous, assessment)
        return assessment

    async def latest(self, opportunity_id: uuid.UUID) -> DealAssessment | None:
        # Iron Rule 4 — the assessment carries risk evidence and fenced
        # meeting excerpts; readable only by actors who can SEE the deal
        # (region + restricted-partner overlay, 404-shaped). The old
        # org-only filter let any rep with a harvested deal UUID read any
        # deal's full assessment.
        from src.services.opportunity_service import OpportunityService

        await OpportunityService(self.session, self.actor).get(opportunity_id)
        return (
            await self.session.execute(
                select(DealAssessment)
                .where(
                    DealAssessment.org_id == self.org_id,
                    DealAssessment.opportunity_id == opportunity_id,
                )
                .order_by(DealAssessment.created_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()

    async def worry_ranking(self, *, limit: int = 5) -> list[dict[str, Any]]:
        """Which deals worry the coach most — latest assessment per open deal
        in the caller's scope, ranked by deterministic arithmetic
        (risk weight, then money at stake)."""
        from src.services.opportunity_service import OpportunityService

        opps, _ = await OpportunityService(self.session, self.actor).list(limit=200)
        open_opps = {o.id: o for o in opps if o.close_outcome is None}
        if not open_opps:
            return []
        rows = (
            await self.session.execute(
                select(DealAssessment)
                .where(
                    DealAssessment.org_id == self.org_id,
                    DealAssessment.opportunity_id.in_(list(open_opps.keys())),
                )
                .order_by(DealAssessment.created_at.desc())
            )
        ).scalars()
        latest_per_opp: dict[uuid.UUID, DealAssessment] = {}
        for a in rows:
            latest_per_opp.setdefault(a.opportunity_id, a)
        candidates = [
            {
                "opportunity_id": str(a.opportunity_id),
                "opportunity_name": open_opps[a.opportunity_id].name,
                "assessment_id": str(a.id),
                "risk_score": a.risk_score,
                "tcv_amount": open_opps[a.opportunity_id].tcv_amount,
                # CODES stay — they are machine-readable, they are what the
                # integration tests cite, and they are the stable contract.
                "top_risks": [r["code"] for r in (a.risks or [])[:3]],
                # LABELS alongside, same slice, same order, derived in ONE
                # place from one source, so the two lists cannot drift.
                # `risk_label` rather than r["label"] so an assessment row
                # PERSISTED before labels existed still reads as English.
                "top_risk_labels": [
                    risk_label(r["code"]) for r in (a.risks or [])[:3]
                ],
                "assessed_at": a.created_at.isoformat() if a.created_at else None,
            }
            for a in latest_per_opp.values()
            if a.risk_score > 0
        ]
        return rank_worry(candidates)[: max(1, min(limit, 20))]

    # ── Evidence gathering (all scoped) ──────────────────────────────────

    async def _gather_evidence(self, opp: Any) -> tuple[dict[str, Any], list[str]]:
        from src.models.activity_transcript import (
            ActionItem,
            Activity,
            MeetingTranscript,
        )

        now = datetime.now(UTC)
        cutoff = now - timedelta(days=_EVIDENCE_WINDOW_DAYS)
        refs: list[str] = [f"opportunity:{opp.id}"]

        activities = (
            (
                await self.session.execute(
                    select(Activity)
                    .where(
                        Activity.org_id == self.org_id,
                        Activity.opportunity_id == opp.id,
                        Activity.occurred_at >= cutoff,
                    )
                    .order_by(Activity.occurred_at.desc())
                    .limit(100)
                )
            )
            .scalars()
            .all()
        )
        transcript_ids = [a.transcript_id for a in activities if a.transcript_id]
        meetings: list[dict[str, Any]] = []
        if transcript_ids:
            for t in (
                await self.session.execute(
                    select(MeetingTranscript).where(
                        MeetingTranscript.org_id == self.org_id,
                        MeetingTranscript.id.in_(transcript_ids),
                    )
                )
            ).scalars():
                meetings.append(
                    {
                        "recorded_at": t.recorded_at,
                        "has_summary": t.summary_json is not None,
                        # H-7: transcript-derived — fenced as data.
                        "summary": fence_untrusted(
                            (t.summary_json or {}).get("summary_markdown", "")[:600],
                            source="meeting_summary",
                        ),
                        "flagged_risks": (t.summary_json or {}).get("risks"),
                    }
                )
                refs.append(f"transcript:{t.id}")

        commitments: list[dict[str, Any]] = []
        for ai in (
            await self.session.execute(
                select(ActionItem)
                .where(
                    ActionItem.org_id == self.org_id,
                    ActionItem.opportunity_id == opp.id,
                )
                .order_by(ActionItem.created_at.desc())
                .limit(50)
            )
        ).scalars():
            commitments.append(
                {
                    "status": ai.status.value,
                    "due_date": ai.due_date,
                    "description": ai.description[:200],
                }
            )
            refs.append(f"task:{ai.id}")

        evidence = {
            "now": now,
            "stage": opp.stage.value,
            "stage_changed_at": opp.stage_changed_at,
            "expected_close_date": opp.expected_close_date,
            "tcv_amount": float(opp.tcv_amount) if opp.tcv_amount is not None else None,
            "activities": [
                {
                    "occurred_at": a.occurred_at,
                    "contact_id": str(a.contact_id) if a.contact_id else None,
                }
                for a in activities
            ],
            "meetings": meetings,
            "commitments": commitments,
        }
        return evidence, refs

    # ── Narrative (LLM explains; deterministic fallback; never computes) ─

    async def _narrate(
        self,
        opp: Any,
        signals: dict[str, Any],
        risks: list[dict[str, Any]],
        evidence_refs: list[str],
    ) -> tuple[str, uuid.UUID | None]:
        from src.agents.base import extract_json_object
        from src.integrations.llm import LLMMessage, get_llm_client
        from src.models.agent_decision import AgentDecision, HitlStatus
        from src.services.prompt_hygiene import UNTRUSTED_CONTENT_RULE

        fallback = self._deterministic_read(signals, risks)
        try:
            resp = await get_llm_client().complete(
                system=(
                    "You are the Deal Coach — an experienced enterprise sales "
                    "director reviewing one deal. You are given SIGNALS and "
                    "RISKS that were computed deterministically from real "
                    "evidence. Write the director's read: what's genuinely "
                    "strong, what's weaker than it looks, and the ONE thing to "
                    "do next. Never introduce facts, numbers, names, or dates "
                    "not present in the input. Plain, direct, kind but honest.\n"
                    f"{UNTRUSTED_CONTENT_RULE}\n"
                    'Return JSON ONLY: {"read_markdown": str}'
                ),
                messages=[
                    LLMMessage(
                        role="user",
                        content=json.dumps(
                            {
                                "deal": opp.name,
                                "stage": opp.stage.value,
                                "signals": signals,
                                "risks": risks,
                            },
                            default=str,
                        )[:12000],
                    )
                ],
                max_tokens=500,
                temperature=0.2,
            )
            parsed = extract_json_object(resp.content)
            narrative = str(parsed.get("read_markdown", "")).strip() or fallback
        except Exception as exc:  # — deterministic fallback, never silence
            log.warning("deal_coach.narrate_failed", error=str(exc))
            return fallback, None

        decision = AgentDecision(
            org_id=self.org_id,
            agent_id="deal_coach.assess",
            agent_version="1.0",
            triggered_by="event",
            input_summary=f"assessment of {opp.name}",
            output={"read_markdown": narrative, "risk_codes": [r["code"] for r in risks]},
            confidence=resp.confidence,
            rationale=resp.rationale,
            latency_ms=0,
            llm_provider=resp.provider,
            llm_cost_usd=resp.cost_usd,
            hitl_status=HitlStatus.NOT_REQUIRED,  # L0 insight — no mutation
            linked_entity_type="opportunities",
            linked_entity_id=opp.id,
            prompt_version=PROMPT_VERSION,
            model_name=resp.model,
            input_hash=hashlib.sha256(
                json.dumps({"s": signals, "r": [r["code"] for r in risks]}, default=str).encode()
            ).hexdigest(),
        )
        self.session.add(decision)
        await self.session.flush()
        return narrative, decision.id

    @staticmethod
    def _deterministic_read(
        signals: dict[str, Any], risks: list[dict[str, Any]]
    ) -> str:
        """The honest fallback: the coach's conclusions rendered plainly from
        the rules' own words — no model required, nothing invented."""
        if not risks:
            return (
                "No structural risks detected from the current evidence. "
                "Keep the cadence: the strongest signal here is "
                f"{signals.get('distinct_contacts_30d', 0)} engaged contact(s) "
                f"and {signals.get('open_commitments', 0)} open commitment(s)."
            )
        # A SHORT summary, not a per-risk enumeration: the UI renders each risk
        # as its own card (code, severity, evidence, action) right below this
        # narrative, so listing them here duplicated every value on screen.
        top = sorted(risks, key=lambda x: x["coaching"]["priority"])[0]
        n = len(risks)
        return (
            f"The evidence flags {n} risk{'s' if n != 1 else ''}, in priority order — "
            f"most urgent: **{top['code']}** ({top['severity']}). "
            "See the risks below for the evidence and recommended action on each."
        )

    # ── Notify (only on NEW high risk — no nagging) ──────────────────────

    async def _notify_on_new_high_risk(
        self, opp: Any, previous: DealAssessment | None, current: DealAssessment
    ) -> None:
        if not opp.owner_user_id:
            return
        prev_high = {
            r["code"] for r in (previous.risks if previous else []) if r["severity"] == "high"
        }
        new_high = [
            r
            for r in current.risks
            if r["severity"] == "high" and r["code"] not in prev_high
        ]
        if not new_high:
            return
        from src.models.agent_decision import NotificationChannel
        from src.services.notification_service import NotificationService

        top = sorted(new_high, key=lambda r: r["coaching"]["priority"])[0]
        try:
            await NotificationService(self.session, self.actor).enqueue(
                recipient_user_id=opp.owner_user_id,
                channel=NotificationChannel.IN_APP,
                title=f"Deal Coach: new risk on {opp.name}",
                body=(
                    f"{top['code']} — {'; '.join(top['evidence'])}. "
                    f"Suggested: {top['coaching']['action']}"
                ),
                linked_entity_type="opportunities",
                linked_entity_id=opp.id,
            )
        except Exception as exc:  # — notification never blocks assessment
            log.warning("deal_coach.notify_failed", error=str(exc))
