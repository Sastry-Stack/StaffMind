"""Opportunity Workspace — the living, AI-managed view of one deal (MVP-2).

COMPOSITION ONLY, mirroring Mission Control / Today: it relays what the AI
organization already produced and adds labels — it never re-derives risk
(the Deal Coach owns that), never re-computes revenue (the Formula Library
owns that), and adds no parallel store. One read returns everything a sales
manager needs to understand a deal in 30 seconds:

  timeline · health · readiness · buying committee · relationship intel ·
  recommendations (next best action + the Coach's risks) · memory

Reuses: OpportunityService (scoped get / 404), DealCoachService (signals +
risks + narrative), ActivityService (scoped activity list), Quote/ActionIntent/
AuditLog/MeetingTranscript/TranscriptTag/Contact reads, and the pure
`opportunity_intelligence_rules`.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select

from src.core.logging import get_logger
from src.services import audit_rules
from src.services import opportunity_intelligence_rules as rules
from src.services.base import TenantScopedService

log = get_logger(__name__)


class OpportunityWorkspaceService(TenantScopedService):
    async def workspace(self, opportunity_id: uuid.UUID) -> dict[str, Any]:
        from src.services.opportunity_service import OpportunityService

        # Gate visibility (org + region + partner; 404 if not visible). This
        # also authorizes the un-overlaid AuditLog read below.
        opp = await OpportunityService(self.session, self.actor).get(opportunity_id)

        assessment = await self._coach_assessment(opp)
        signals = (assessment.get("signals") or {}) if assessment else {}
        risk_score = int(assessment.get("risk_score") or 0) if assessment else 0
        risks = (assessment.get("risks") or []) if assessment else []

        activities = await self._activities(opp.id)
        quotes = await self._quotes(opp.id)
        quote_status = quotes[0]["status"] if quotes else None
        committee = await self._committee(opp, activities)
        has_signed_contract_doc = await self._has_signed_contract_doc(opp.id)
        readiness = rules.assess_readiness(
            stage=opp.stage.value,
            quote_status=quote_status,
            signals=signals,
            risk_score=risk_score,
            contract_status=opp.contract_status,
            has_signed_contract_doc=has_signed_contract_doc,
        )
        health = rules.compute_health(signals, risk_score)
        relationship = rules.relationship_signals(committee, signals)
        nba = rules.next_best_action(risks, readiness)
        memory = await self._memory(opp, assessment)
        timeline = await self._timeline(opp, activities, quotes)

        return {
            "opportunity": {
                "id": str(opp.id),
                "short_id": opp.short_id,
                "name": opp.name,
                "stage": opp.stage.value,
                "close_outcome": opp.close_outcome.value if opp.close_outcome else None,
                "tcv_amount": str(opp.tcv_amount) if opp.tcv_amount is not None else None,
                "tcv_currency": opp.tcv_currency,
                "contract_status": opp.contract_status,
            },
            "health": health,
            "readiness": readiness,
            "buying_committee": committee,
            "relationship_intelligence": relationship,
            "recommendations": {
                "next_best_action": nba,
                # The Deal Coach's risks, relayed verbatim (one reasoning brain).
                "risks": risks,
                "coach_narrative": (assessment or {}).get("narrative"),
            },
            "memory": memory,
            "timeline": timeline,
        }

    async def memory(self, opportunity_id: uuid.UUID) -> dict[str, Any]:
        """Just the consolidated Opportunity Memory (what Ask StaffMind answers
        from). A read — reads the latest Coach read but never seeds one."""
        from src.services.deal_coach_service import DealCoachService
        from src.services.opportunity_service import OpportunityService

        opp = await OpportunityService(self.session, self.actor).get(opportunity_id)
        a = await DealCoachService(self.session, self.actor).latest(opp.id)
        return await self._memory(opp, {"narrative": a.narrative} if a else None)

    # ── consume the Deal Coach (seed once if never assessed) ───────────────
    async def _coach_assessment(self, opp: Any) -> dict[str, Any] | None:
        from src.services.deal_coach_service import DealCoachService

        coach = DealCoachService(self.session, self.actor)
        a = await coach.latest(opp.id)
        if a is None:
            # Seed DETERMINISTICALLY (no LLM) so the workspace renders instantly
            # and never hangs on the GET path (PP-H3); then enqueue an
            # event-driven reassessment to add the narrative when a worker runs.
            try:
                a = await coach.assess(
                    opp.id, trigger="workspace_open", narrate=False
                )
            except Exception:  # — coaching is best-effort; workspace still renders
                return None
            try:
                from src.jobs.tasks import reassess_deal

                reassess_deal.delay(str(self.org_id), str(opp.id), "workspace_open")
            except Exception as exc:  # a dead broker must never break the read
                log.warning("workspace.reassess_enqueue_failed", error=str(exc))
        return {
            "signals": a.signals,
            "risk_score": a.risk_score,
            "risks": a.risks,
            "narrative": a.narrative,
            "assessment_id": str(a.id),
        }

    async def _activities(self, opp_id: uuid.UUID) -> list[Any]:
        from src.services.activity_service import ActivityService

        items, _ = await ActivityService(self.session, self.actor).list(
            opportunity_id=opp_id, limit=200
        )
        return items

    async def _quotes(self, opp_id: uuid.UUID) -> list[dict[str, Any]]:
        from src.models.quote import Quote

        rows = (
            await self.session.execute(
                select(Quote)
                .where(Quote.org_id == self.org_id, Quote.opportunity_id == opp_id)
                .order_by(Quote.version.desc())
            )
        ).scalars().all()
        return [
            {
                "id": str(q.id),
                "version": q.version,
                "status": q.status.value,
                "amount": str(q.amount),
                "currency": q.currency,
                "sent_at": q.sent_at.isoformat() if q.sent_at else None,
                "accepted_at": q.accepted_at.isoformat() if q.accepted_at else None,
                "created_at": q.created_at.isoformat() if q.created_at else None,
            }
            for q in rows
        ]

    async def _has_signed_contract_doc(self, opp_id: uuid.UUID) -> bool:
        """Manual fallback evidence for the closed_won readiness rung — a
        "contract"-category document uploaded via this opportunity's own
        Documents panel (AttachmentPanel), for accounts with no live CLM
        sync. Advisory only; the real close-won evidence gate is untouched."""
        from src.models.document import Document, DocumentEntityType, DocumentStatus

        row = (
            await self.session.execute(
                select(Document.id)
                .where(
                    Document.org_id == self.org_id,
                    Document.entity_type == DocumentEntityType.OPPORTUNITY,
                    Document.entity_id == opp_id,
                    Document.category == "contract",
                    Document.status.in_([DocumentStatus.UPLOADED, DocumentStatus.READY]),
                    Document.is_deleted.is_(False),
                )
                .limit(1)
            )
        ).first()
        return row is not None

    async def _committee(self, opp: Any, activities: list[Any]) -> dict[str, Any]:
        """Roster = account contacts (the honest proxy — there is no per-deal
        contact table); engagement = last touch from THIS deal's activities."""
        from src.models.contact import Contact

        now = datetime.now(UTC)
        last_touch: dict[uuid.UUID, datetime] = {}
        for a in activities:
            if a.contact_id and a.occurred_at:
                prev = last_touch.get(a.contact_id)
                if prev is None or a.occurred_at > prev:
                    last_touch[a.contact_id] = a.occurred_at
        contacts = (
            await self.session.execute(
                select(Contact).where(
                    Contact.org_id == self.org_id,
                    Contact.account_id == opp.account_id,
                    Contact.is_deleted.is_(False),
                )
            )
        ).scalars().all()
        members = []
        for c in contacts:
            lt = last_touch.get(c.id)
            days = (now - lt).days if lt else None
            members.append({
                "contact_id": str(c.id),
                "name": f"{c.first_name or ''} {c.last_name or ''}".strip()
                        or (c.email or "Unnamed contact"),
                "title": c.title,
                "is_primary": c.id == opp.primary_contact_id or bool(c.is_primary),
                "is_decision_maker": bool(c.is_decision_maker),
                "is_influencer": bool(c.is_influencer),
                "last_touch_days": days,
            })
        analysis = rules.analyze_committee(members)
        analysis["note"] = (
            "Committee is the account's contacts with per-deal engagement. "
            "Champion / blocker / economic-buyer personas are not persisted yet."
        )
        return analysis

    async def _memory(self, opp: Any, assessment: dict[str, Any] | None) -> dict[str, Any]:
        """Everything learned, consolidated (MVP-2). Reuses the meeting-memory
        join pattern; adds tags + scalar deal memory + the Coach's read."""
        from src.models.activity_transcript import (
            Activity,
            MeetingTranscript,
            TranscriptTag,
        )

        tid_subq = (
            select(Activity.transcript_id).where(
                Activity.org_id == self.org_id,
                Activity.opportunity_id == opp.id,
                Activity.transcript_id.isnot(None),
            )
        )
        summaries = []
        for t in (
            await self.session.execute(
                select(MeetingTranscript)
                .where(
                    MeetingTranscript.org_id == self.org_id,
                    MeetingTranscript.id.in_(tid_subq),
                    MeetingTranscript.summary_json.isnot(None),
                )
                .order_by(MeetingTranscript.recorded_at.desc())
            )
        ).scalars():
            sj = t.summary_json or {}
            summaries.append({
                "cite": f"transcript:{t.id}",
                "date": t.recorded_at.date().isoformat(),
                "summary": str(sj.get("summary_markdown", ""))[:2000],
                "key_decisions": sj.get("key_decisions"),
                "risks": sj.get("risks"),
            })
        tags = [
            {"cite": f"tag:{tg.id}", "type": tg.tag_type.value, "content": tg.tag_content}
            for tg in (
                await self.session.execute(
                    select(TranscriptTag).where(
                        TranscriptTag.org_id == self.org_id,
                        TranscriptTag.entity_type == "opportunities",
                        TranscriptTag.entity_id == opp.id,
                    )
                )
            ).scalars()
        ]
        return {
            "meetings": summaries,
            "knowledge_tags": tags,
            "notes": opp.notes,
            "competitor_intel": opp.competitor_intel,
            "closed_won_reasons": list(opp.closed_won_reasons or []),
            "closed_lost_reason": (
                opp.closed_lost_reason.value if opp.closed_lost_reason else None
            ),
            "coach_read": (assessment or {}).get("narrative"),
        }

    async def _timeline(
        self, opp: Any, activities: list[Any], quotes: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """One chronological, clickable, auditable stream merged from every
        source: activities, proposal versions, AI decisions/approvals/contract
        events (ActionIntent + AuditLog), and risk assessments."""
        from src.models.action_intent import ActionIntent, IntentStatus
        from src.models.audit_log import AuditLog
        from src.models.deal_assessment import DealAssessment

        events: list[dict[str, Any]] = []

        for a in activities:
            events.append({
                "ts": a.occurred_at.isoformat() if a.occurred_at else None,
                "kind": a.activity_type.value,
                "title": a.subject or a.activity_type.value,
                "ref": {"type": "activity", "id": str(a.id)},
                "source": "scribe" if a.extracted_by_agent else "seller",
            })
        for q in quotes:
            events.append({
                "ts": q["created_at"],
                "kind": "proposal",
                "title": f"Proposal v{q['version']} ({q['status']}) — "
                         f"{q['currency']} {q['amount']}",
                "ref": {"type": "quote", "id": q["id"]},
                "source": "platform",
            })
        # AI decisions / approvals / contract requests + execution (intents).
        intents = (
            await self.session.execute(
                select(ActionIntent).where(
                    ActionIntent.org_id == self.org_id,
                    ActionIntent.subject_type == "opportunities",
                    ActionIntent.subject_id == opp.id,
                )
            )
        ).scalars().all()
        for i in intents:
            # The title is READ by a seller, so it carries the human label, not
            # the engine's dispatch key — this row used to render
            # `send_proposal (executed)` verbatim (found 2026-08-30). The status
            # is deliberately NOT repeated here: an intent that has not executed
            # is qualified, and one that has simply reads as what happened.
            title = audit_rules.intent_label(i.intent_type)
            if i.status is not IntentStatus.EXECUTED:
                title = f"{title} — {audit_rules.intent_status_label(i.status.value)}"
            events.append({
                "ts": (i.executed_at or i.created_at).isoformat()
                if (i.executed_at or i.created_at) else None,
                "kind": "ai_action",
                "title": title,
                "ref": {"type": "action_intent", "id": str(i.id)},
                "source": i.actor_agent_id or "action_engine",
            })
        # Risk assessments (risk changes over time).
        for a in (
            await self.session.execute(
                select(DealAssessment)
                .where(
                    DealAssessment.org_id == self.org_id,
                    DealAssessment.opportunity_id == opp.id,
                )
            )
        ).scalars():
            events.append({
                "ts": a.created_at.isoformat() if a.created_at else None,
                "kind": "risk_assessment",
                # `trigger` is an internal string literal set at ~11 call
                # sites, so there is no registry to derive a label map from and
                # any map written here would go stale silently. Humanising is
                # the one treatment that cannot: whatever trigger is added
                # later, it still reaches the reader as words rather than as
                # `workspace_open` (found by the same sweep that caught the
                # intent leak, 2026-08-30).
                "title": (
                    f"Deal Coach reassessed — risk score {a.risk_score} "
                    f"({audit_rules.humanize_action(a.trigger).lower()})"
                ),
                "ref": {"type": "deal_assessment", "id": str(a.id)},
                "source": "deal_coach",
            })
        # Stage/contract/close/activation audit events for this opportunity.
        for r in (
            await self.session.execute(
                select(AuditLog).where(
                    AuditLog.org_id == self.org_id,
                    AuditLog.entity_type == "opportunities",
                    AuditLog.entity_id == opp.id,
                )
            )
        ).scalars():
            if r.action.startswith("action_intent."):
                continue  # covered by the intent stream
            if r.action == "opportunity.details_updated":
                # Surface VALUE-relevant edits as their own explained milestone
                # (previously dropped entirely, so an amount change produced no
                # timeline event — the deal just "refreshed"). Keep skipping
                # low-signal edits (notes / competitor intel) to avoid noise.
                changes = (r.context or {}).get("changes") or {}
                parts: list[str] = []
                if "tcv_amount" in changes:
                    ch = changes["tcv_amount"]
                    parts.append(f"value {ch.get('prior') or '—'} → {ch.get('new') or '—'}")
                if "tcv_currency" in changes:
                    ch = changes["tcv_currency"]
                    parts.append(f"currency {ch.get('prior') or '—'} → {ch.get('new') or '—'}")
                if "expected_close_date" in changes:
                    ch = changes["expected_close_date"]
                    parts.append(f"close date {ch.get('prior') or '—'} → {ch.get('new') or '—'}")
                if not parts:
                    continue
                events.append({
                    "ts": r.created_at.isoformat() if r.created_at else None,
                    "kind": "milestone",
                    "title": "Deal updated — " + "; ".join(parts),
                    "ref": {"type": "audit_log", "id": str(r.id)},
                    "source": "platform",
                })
                continue
            if r.action == "opportunity.stage_changed":
                # Human-readable stage move + the regression reason (RD §C.3)
                # so the audit shows WHY a deal went backward, not just a raw
                # action code.
                ctx = r.context or {}
                frm = str(ctx.get("from") or "").replace("_", " ").title() or "—"
                to = str(ctx.get("to") or "").replace("_", " ").title() or "—"
                title = f"Stage moved: {frm} → {to}"
                if ctx.get("reason"):
                    title += f" — {ctx['reason']}"
                events.append({
                    "ts": r.created_at.isoformat() if r.created_at else None,
                    "kind": "milestone",
                    "title": title,
                    "ref": {"type": "audit_log", "id": str(r.id)},
                    "source": "platform",
                })
                continue
            # Any other audited action. This used to render the RAW code, so the
            # timeline printed "claim.status_refreshed" at a user — indefensible
            # now that it sits in the same card as a Changes segment that labels
            # the identical row "Contract status refreshed". One humanizer, one
            # answer (src/services/audit_rules.py).
            events.append({
                "ts": r.created_at.isoformat() if r.created_at else None,
                "kind": "milestone",
                "title": audit_rules.action_label(r.action),
                "ref": {"type": "audit_log", "id": str(r.id)},
                "source": "platform",
            })

        # Documents attached to this opportunity — ONE event per document
        # (its upload). Documents are first-class objects, not activities; they
        # only PROJECT a timeline event here. No double-render: document audit
        # rows use entity_type="documents", so the AuditLog loop above (scoped
        # to entity_type="opportunities") never emits them.
        from src.models.document import Document, DocumentStatus

        for d in (
            await self.session.execute(
                select(Document).where(
                    Document.org_id == self.org_id,
                    Document.entity_type == "opportunity",
                    Document.entity_id == opp.id,
                    Document.is_deleted.is_(False),
                    Document.status.in_(
                        [DocumentStatus.READY, DocumentStatus.ARCHIVED]
                    ),
                )
            )
        ).scalars():
            events.append({
                "ts": d.created_at.isoformat() if d.created_at else None,
                "kind": "document",
                "title": f"Document uploaded — {d.display_name}",
                "ref": {"type": "document", "id": str(d.id)},
                "source": "seller",
            })
        # News on the deal's account — the Researcher's items, read through
        # their owner (nothing while research is off).
        from src.services.research_service import ResearchService

        if opp.account_id is not None:
            events += await ResearchService(self.session, self.actor).account_news_timeline(
                opp.account_id
            )

        events = [e for e in events if e["ts"]]
        events.sort(key=lambda e: e["ts"], reverse=True)
        return events
