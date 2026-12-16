"""Today — the seller's front door (MISSION-005).

A COMPOSER, never a creator: every item on Today is the real work product of
the organization — approvals from the Action Execution Engine, risks and
coaching from the Deal Coach, commitments from the Scribe's extractions,
completed AI work from the intent ledger, changes from the notification
stream. This service gathers (all scoped), the pure rules rank
(today_rules — deterministic, explainable), and nothing here re-implements
business logic that lives elsewhere.

Every card answers: why am I seeing this, why now, what's the evidence,
which employee produced it, what can I do.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import select

from src.core.exceptions import Validation
from src.core.logging import get_logger
from src.models.today_dismissal import TodayDismissal
from src.services.base import TenantScopedService
from src.services.lead_service import TERMINAL_STATUSES
from src.services.today_rules import is_active_dismissal, rank_today

log = get_logger(__name__)

_PRIMARY_CAP = 8
_SNOOZE_MAX_DAYS = 14
_DISMISS_REASONS = ("done_elsewhere", "not_relevant", "wrong", "snooze")
#: News older than this (by its published date) no longer reaches Today.
_NEWS_DAYS = 7
#: News kinds that put the deal itself in question rank above the rest.
_NEWS_URGENT_KINDS = frozenset({"ownership", "compliance", "security"})


def _news_age(published: date, today: date) -> str:
    days = max(0, (today - published).days)
    if days == 0:
        return "today"
    if days == 1:
        return "yesterday"
    return f"{days} days ago"


class TodayService(TenantScopedService):
    # ── The queue ────────────────────────────────────────────────────────

    async def queue(self) -> dict[str, Any]:
        now = datetime.now(UTC)
        items: list[dict[str, Any]] = []
        items += await self._approval_items(now)
        items += await self._coach_items()
        items += await self._research_items(now)
        items += await self._commitment_items(now)
        items += await self._ai_completed_items(now)
        items += await self._changes_item()
        items += await self._customer_items()
        items += await self._revenue_items()
        items += await self._lead_conversion_items(now)
        items += await self._contract_ready_items()
        items += await self._mql_items(now)
        items += await self._sql_items(now)

        dismissed = await self._active_dismissals(now)
        ranked = rank_today(items, dismissed=dismissed)
        return {
            "as_of": now.isoformat(),
            "primary": ranked[:_PRIMARY_CAP],
            "more": ranked[_PRIMARY_CAP:],
            "dismissed_count": len(dismissed),
        }

    async def dismiss(
        self,
        *,
        fingerprint: str,
        reason: str,
        snooze_hours: int | None = None,
    ) -> dict[str, Any]:
        """Dismissals carry reasons — they are learning signal, never silent."""
        if reason not in _DISMISS_REASONS:
            raise Validation(f"reason must be one of {_DISMISS_REASONS}.")
        if not fingerprint.strip():
            raise Validation("fingerprint is required.")
        snoozed_until = None
        if reason == "snooze":
            hours = max(1, min(int(snooze_hours or 24), _SNOOZE_MAX_DAYS * 24))
            snoozed_until = datetime.now(UTC) + timedelta(hours=hours)

        existing = (
            await self.session.execute(
                select(TodayDismissal).where(
                    TodayDismissal.org_id == self.org_id,
                    TodayDismissal.user_id == self.actor.user_id,
                    TodayDismissal.fingerprint == fingerprint,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            existing.reason = reason
            existing.snoozed_until = snoozed_until
        else:
            self.session.add(
                TodayDismissal(
                    org_id=self.org_id,
                    user_id=self.actor.user_id,
                    fingerprint=fingerprint,
                    reason=reason,
                    snoozed_until=snoozed_until,
                )
            )
        await self.session.flush()
        await self.write_audit(
            action="today.dismissed",
            entity_type="today_dismissals",
            entity_id=None,
            context={"fingerprint": fingerprint, "reason": reason},
        )
        return {"fingerprint": fingerprint, "reason": reason, "snoozed_until": snoozed_until}

    async def _active_dismissals(self, now: datetime) -> set[str]:
        rows = (
            await self.session.execute(
                select(TodayDismissal).where(
                    TodayDismissal.org_id == self.org_id,
                    TodayDismissal.user_id == self.actor.user_id,
                )
            )
        ).scalars()
        return {
            d.fingerprint
            for d in rows
            if is_active_dismissal({"snoozed_until": d.snoozed_until}, now=now)
        }

    # ── Sources (composition only — each defers to its owner) ────────────

    async def _approval_items(self, now: datetime) -> list[dict[str, Any]]:
        """Engine approvals waiting for judgment. Past-SLA pins to the top —
        governance urgency is policy (005 §4)."""
        from src.services.approval_request_service import ApprovalRequestService

        rows = await ApprovalRequestService(self.session, self.actor).list_requests(
            status="pending", limit=20
        )
        opp_values = await self._opportunity_values(
            [r.entity_id for r in rows if r.entity_type == "opportunities" and r.entity_id]
        )
        items: list[dict[str, Any]] = []
        for r in rows:
            overdue = r.sla_due_at is not None and r.sla_due_at <= now
            hours_left = (
                max(0.0, (r.sla_due_at - now).total_seconds() / 3600)
                if r.sla_due_at
                else 999.0
            )
            items.append(
                {
                    "fingerprint": f"approval:{r.id}",
                    "type": "approval",
                    "title": r.request_type.replace("intent.", "").replace("_", " ").capitalize()
                    + " awaiting your approval",
                    "why_now": (
                        "SLA breached — this is blocking work"
                        if overdue
                        else f"decision due in {hours_left:.0f}h"
                    ),
                    "detail": (r.payload or {}).get("subject")
                    or (r.payload or {}).get("title")
                    or r.rationale[:160],
                    "evidence_refs": [f"approval:{r.id}"],
                    "source_employee": "action_engine",
                    "action": {"kind": "open_approval", "approval_id": str(r.id)},
                    "subject": {
                        "type": r.entity_type,
                        "id": str(r.entity_id) if r.entity_id else None,
                    },
                    "revenue_impact": opp_values.get(r.entity_id, 0),
                    "urgency": 1.0 if overdue else 0.9,
                    "evidence_strength": 1.0,
                    "pinned": overdue,
                }
            )
        return items

    async def _coach_items(self) -> list[dict[str, Any]]:
        """The Deal Coach's worry ranking — reused, never recomputed here."""
        from src.services.deal_coach_service import DealCoachService

        worries = await DealCoachService(self.session, self.actor).worry_ranking(limit=5)
        items: list[dict[str, Any]] = []
        for w in worries:
            items.append(
                {
                    "fingerprint": f"worry:{w['opportunity_id']}",
                    "type": "coach_risk",
                    "title": f"Deal Coach: {w['opportunity_name']} needs attention",
                    # Labels, not codes: this string is read by a human on
                    # the front door of the product.
                    "why_now": "top risks: " + ", ".join(
                        w.get("top_risk_labels") or w["top_risks"]
                    ),
                    "detail": f"risk score {w['risk_score']} — open the deal for the "
                    "full read and coaching",
                    "evidence_refs": [f"assessment:{w['assessment_id']}"],
                    "source_employee": "deal_coach",
                    "action": {
                        "kind": "open_deal",
                        "opportunity_id": w["opportunity_id"],
                    },
                    "subject": {"type": "opportunities", "id": w["opportunity_id"]},
                    "revenue_impact": float(w.get("tcv_amount") or 0),
                    "urgency": 0.8,
                    "evidence_strength": 0.9,
                    "pinned": False,
                }
            )
        return items

    async def _research_items(self, now: datetime) -> list[dict[str, Any]]:
        """Material news on the companies of the actor's OWN open leads and
        deals, published in the last week and not yet seen by them — the
        Researcher's work product, read through ResearchService (which also
        says "nothing" while research is off). One card per item: when an
        account's news touches several of the actor's records, the card opens
        the one with the most revenue behind it. Opening the brief marks the
        company seen, and the card goes."""
        from src.models.lead import Lead
        from src.models.opportunity import Opportunity
        from src.services.lead_service import TERMINAL_STATUSES
        from src.services.org_settings_service import OrgSettingsService
        from src.services.research_service import ResearchService

        from src.core.division import research_open

        settings = await OrgSettingsService(self.session, self.actor).get_settings()
        # This is the SERVICES queue; research is open to Staffing only for now,
        # so this stays empty until Services joins RESEARCH_DIVISIONS.
        if not (settings.research_enabled and research_open(self.division)):
            return []

        # The actor's own records (owner filter — the lead-conversion pattern).
        opps = (
            await self.session.execute(
                select(Opportunity.account_id, Opportunity.tcv_amount).where(
                    Opportunity.org_id == self.org_id,
                    Opportunity.owner_user_id == self.actor.user_id,
                    Opportunity.close_outcome.is_(None),
                    Opportunity.is_deleted.is_(False),
                    Opportunity.account_id.isnot(None),
                )
            )
        ).all()
        leads = (
            await self.session.execute(
                select(Lead.id, Lead.account_id, Lead.estimated_value).where(
                    Lead.org_id == self.org_id,
                    Lead.owner_user_id == self.actor.user_id,
                    Lead.is_deleted.is_(False),
                    Lead.status.notin_(TERMINAL_STATUSES),
                    Lead.converted_opportunity_id.is_(None),
                )
            )
        ).all()
        # (brief_kind, record_id, revenue) per account and per lead-only company.
        by_account: dict[uuid.UUID, list[tuple[str, uuid.UUID, float]]] = {}
        by_lead: dict[uuid.UUID, list[tuple[str, uuid.UUID, float]]] = {}
        for account_id, tcv in opps:
            by_account.setdefault(account_id, []).append(
                ("accounts", account_id, float(tcv or 0))
            )
        for lead_id, account_id, value in leads:
            entry = ("leads", lead_id, float(value or 0))
            if account_id is not None:
                by_account.setdefault(account_id, []).append(entry)
            else:
                by_lead.setdefault(lead_id, []).append(entry)

        found = await ResearchService(self.session, self.actor).unseen_material(
            account_ids=list(by_account),
            lead_ids=list(by_lead),
            published_since=(now - timedelta(days=_NEWS_DAYS)).date(),
        )
        items: list[dict[str, Any]] = []
        for item, subject in found:
            records = (
                by_account.get(subject.account_id)
                if subject.account_id is not None
                else by_lead.get(subject.lead_id)
            )
            if not records:
                continue
            brief_kind, record_id, revenue = max(records, key=lambda r: r[2])
            items.append(
                {
                    "fingerprint": f"research_news:{item.id}",
                    "type": "research_news",
                    "title": f"New on {subject.display_name}: {item.headline}",
                    "why_now": f"{item.kind.capitalize()} · "
                    f"{_news_age(item.published_at, now.date())} · found by Researcher",
                    "detail": item.summary,
                    "evidence_refs": [f"research_item:{item.id}", item.source_url],
                    "source_employee": "researcher",
                    "action": {
                        "kind": "open_brief",
                        "brief_kind": brief_kind,
                        "record_id": str(record_id),
                    },
                    "subject": {"type": "research_subjects", "id": str(subject.id)},
                    "revenue_impact": revenue,
                    "urgency": 0.9 if item.kind in _NEWS_URGENT_KINDS else 0.7,
                    "evidence_strength": min(1.0, 0.5 + 0.25 * item.source_count),
                    "pinned": False,
                }
            )
        return items

    async def _contract_ready_items(self) -> list[dict[str, Any]]:
        """A signed-contract document is on file (manual evidence, no CLM
        sync) for an open deal this actor owns — nudge toward reviewing and
        marking it Won. NEVER auto-closes: Mark Won stays a deliberate,
        evidence-gated human action (stage_transitions.
        validate_close_won_evidence owns the actual gate, untouched here).
        Excludes contract_status == 'executed' as a belt-and-suspenders
        check — CLM-executed deals close via the system-authority path on
        their own webhook and shouldn't double-nudge if sync lags."""
        from src.models.document import Document, DocumentEntityType, DocumentStatus
        from src.models.opportunity import Opportunity

        rows = (
            await self.session.execute(
                select(
                    Opportunity.id, Opportunity.name, Opportunity.tcv_amount,
                    Opportunity.contract_status,
                )
                .join(
                    Document,
                    (Document.entity_type == DocumentEntityType.OPPORTUNITY)
                    & (Document.entity_id == Opportunity.id)
                    & (Document.org_id == Opportunity.org_id),
                )
                .where(
                    Opportunity.org_id == self.org_id,
                    Opportunity.owner_user_id == self.actor.user_id,
                    Opportunity.close_outcome.is_(None),
                    Document.category == "contract",
                    Document.status.in_([DocumentStatus.UPLOADED, DocumentStatus.READY]),
                    Document.is_deleted.is_(False),
                )
                .distinct()
            )
        ).all()

        items: list[dict[str, Any]] = []
        for opp_id, name, tcv_amount, contract_status in rows:
            if contract_status == "executed":
                continue
            items.append(
                {
                    "fingerprint": f"contract_ready:{opp_id}",
                    "type": "contract_ready",
                    "title": f"{name}: signed contract on file",
                    "why_now": "A signed contract document is uploaded — ready to review and mark this deal Won.",
                    "detail": "Manual evidence on file (no CLM sync yet). Open the deal to review and Mark Won.",
                    "evidence_refs": [f"opportunity:{opp_id}"],
                    "source_employee": "opportunity_intelligence",
                    "action": {"kind": "open_deal", "opportunity_id": str(opp_id)},
                    "subject": {"type": "opportunities", "id": str(opp_id)},
                    "revenue_impact": float(tcv_amount or 0),
                    "urgency": 0.75,
                    "evidence_strength": 0.9,
                    "pinned": False,
                }
            )
        return items

    async def _commitment_items(self, now: datetime) -> list[dict[str, Any]]:
        """Overdue and due-today commitments (the Scribe's extractions +
        human tasks) — we-are-the-blocker items."""
        from src.models.activity_transcript import ActionItem, ActionItemStatus

        rows = (
            await self.session.execute(
                select(ActionItem)
                .where(
                    ActionItem.org_id == self.org_id,
                    ActionItem.owner_user_id == self.actor.user_id,
                    ActionItem.status == ActionItemStatus.OPEN,
                    ActionItem.due_date.isnot(None),
                    ActionItem.due_date <= (now + timedelta(days=1)).date(),
                )
                .order_by(ActionItem.due_date.asc())
                .limit(10)
            )
        ).scalars()
        items: list[dict[str, Any]] = []
        for t in rows:
            overdue = t.due_date < now.date()
            items.append(
                {
                    "fingerprint": f"task:{t.id}",
                    "type": "commitment",
                    "title": ("Overdue commitment" if overdue else "Commitment due today"),
                    "why_now": f"due {t.due_date.isoformat()}"
                    + (" — the customer is waiting on us" if overdue else ""),
                    "detail": t.description[:200],
                    "evidence_refs": [f"task:{t.id}"],
                    "source_employee": "scribe",
                    "action": {"kind": "open_task", "task_id": str(t.id)},
                    "subject": {
                        "type": "opportunities" if t.opportunity_id else "leads",
                        "id": str(t.opportunity_id or t.lead_id)
                        if (t.opportunity_id or t.lead_id)
                        else None,
                    },
                    "revenue_impact": 0,
                    "urgency": 1.0 if overdue else 0.85,
                    "evidence_strength": 0.8,
                    "pinned": False,
                }
            )
        return items

    async def _lead_conversion_items(self, now: datetime) -> list[dict[str, Any]]:
        """L0 'consider converting' suggestions — qualified, unconverted leads
        the viewer owns. Pure composition over lead state (no new store, no
        LLM): the card only RECOMMENDS; the human converts through the lead's
        own governed flow. Opportunity creation stays human-governed — the
        autonomy-model line this card deliberately does not cross.
        """
        from src.models.lead import Lead, LeadStatus, SqlStatus

        rows = (
            await self.session.execute(
                select(Lead)
                .where(
                    Lead.org_id == self.org_id,
                    Lead.owner_user_id == self.actor.user_id,
                    Lead.is_deleted.is_(False),
                    # SQL approval stopped writing status=QUALIFIED on 2026-08-13 (qualification and lifecycle are separate dimensions now), so this counts the qualification ATTRIBUTE. Reading `status` here would have silently dropped every newly qualified lead out of the number.
                    Lead.sql_status == SqlStatus.APPROVED,
                    Lead.converted_opportunity_id.is_(None),
                    # THE REPORTED BUG (2026-12-09). Qualification and
                    # lifecycle have been separate dimensions since
                    # 2026-08-13, and this query only ever read the
                    # qualification half. A lead that is SQL-approved and
                    # LATER disqualified keeps `sql_status=APPROVED` — which
                    # is correct history, the approval genuinely happened —
                    # so the card rendered forever.
                    # `is_deleted` was not enough and never could be: a
                    # disqualified lead is not a deleted one. They are
                    # different facts, and only one of them was being asked.
                    # Fixed at the READ, not the write: rewriting history to
                    # tidy a queue would be the wrong fix in the wrong layer
                    # (see `_close_on_gate_rejection`, deliberately unchanged).
                    Lead.status.notin_(TERMINAL_STATUSES),
                )
                .order_by(Lead.updated_at.asc())
                .limit(5)
            )
        ).scalars()
        items: list[dict[str, Any]] = []
        for lead in rows:
            waiting_days = max(0, (now - lead.updated_at).days) if lead.updated_at else 0
            value = float(lead.estimated_value or 0)
            why = "qualified and not yet converted"
            if waiting_days >= 1:
                why += f" — waiting {waiting_days} day{'s' if waiting_days != 1 else ''}"
            items.append(
                {
                    "fingerprint": f"lead_convert:{lead.id}",
                    "type": "lead_conversion",
                    "title": "Qualified lead awaiting conversion",
                    "why_now": why,
                    "detail": lead.subject[:200],
                    "evidence_refs": [f"lead:{lead.id}"],
                    "source_employee": "platform",
                    "action": {"kind": "open_lead", "lead_id": str(lead.id)},
                    "subject": {"type": "leads", "id": str(lead.id)},
                    "revenue_impact": value,
                    "urgency": 0.65 if waiting_days < 7 else 0.8,
                    "evidence_strength": 0.75,
                    "pinned": False,
                }
            )
        return items

    async def _mql_items(self, now: datetime) -> list[dict[str, Any]]:
        """Leads awaiting an MQL decision — the marketing side of lead
        qualification. This lives on the Lead entity itself, not the Action
        Execution Engine (rule 11: a plain human review, not an AI-agent
        intent), so it never appears in Approvals; Today is the only queue
        that can surface it. Visible only to the roles that can actually
        decide it — mirrors LeadService.mql_approve/reject's own
        require_role exactly, so a rep's Today never shows a decision that
        isn't theirs to make. AGENT_RECOMMENDED is included alongside
        PENDING: AGT-03's suggestion is advisory only (coach_rules law) —
        it still needs a human's actual Approve/Reject."""
        if self.actor.role not in (
            "marketing_lead", "sales_manager", "exec", "org_admin", "super_admin",
        ):
            return []
        from src.models.lead import Lead, MqlStatus

        stmt = (
            select(Lead)
            .where(
                Lead.org_id == self.org_id,
                Lead.is_deleted.is_(False),
                Lead.mql_status.in_([MqlStatus.PENDING, MqlStatus.AGENT_RECOMMENDED]),
                # Same blind spot as `_lead_conversion_items`, found by
                # looking rather than by being reported: a lead disqualified
                # by hand keeps `mql_status=PENDING`, so it asked a marketing
                # lead to review a lead that is already dead — forever.
                Lead.status.notin_(TERMINAL_STATUSES),
            )
            .order_by(Lead.created_at.asc())
            .limit(10)
        )
        stmt = self.apply_region_scope(stmt, Lead.region_id)
        rows = (await self.session.execute(stmt)).scalars()

        items: list[dict[str, Any]] = []
        for lead in rows:
            waiting_days = max(0, (now - lead.created_at).days) if lead.created_at else 0
            agent_hinted = lead.mql_status == MqlStatus.AGENT_RECOMMENDED
            why = (
                "AI-recommended — awaiting your MQL decision"
                if agent_hinted
                else "awaiting MQL review"
            )
            if waiting_days >= 1:
                why += f" — waiting {waiting_days} day{'s' if waiting_days != 1 else ''}"
            # Stakes belong on the card, not just in the ranking math — a
            # bare "Not yet scored" told the viewer nothing about why THIS
            # lead outranks another. Honest absence when there's no
            # estimated_value at all (never a fabricated $0).
            value = float(lead.estimated_value or 0)
            value_str = f"{lead.currency or 'USD'} {value:,.0f}" if value else None
            score_str = (
                f"AGT-03 score {lead.mql_score:g}"
                if agent_hinted and lead.mql_score is not None
                else "Not yet scored."
            )
            items.append(
                {
                    "fingerprint": f"mql:{lead.id}",
                    "type": "mql_review",
                    "title": f"MQL review: {lead.subject}",
                    "why_now": why,
                    "detail": f"{value_str} — {score_str}" if value_str else score_str,
                    "evidence_refs": [f"lead:{lead.id}"],
                    "source_employee": "agt_03" if agent_hinted else "platform",
                    "action": {"kind": "open_lead", "lead_id": str(lead.id)},
                    "subject": {"type": "leads", "id": str(lead.id)},
                    "revenue_impact": float(lead.estimated_value or 0),
                    "urgency": 0.85 if waiting_days >= 3 else 0.7,
                    "evidence_strength": 0.85 if agent_hinted else 0.65,
                    "pinned": False,
                }
            )
        return items

    async def _sql_items(self, now: datetime) -> list[dict[str, Any]]:
        """Leads awaiting an SQL decision — the sales side of qualification,
        once MQL has cleared. Mirrors LeadService.sql_approve/reject's own
        gate exactly (owner-or-manager, no marketing_lead exception): the
        lead's own owner sees their own leads regardless of role;
        sales_manager+ see every SQL-pending lead in region scope — the
        backend's manager-override, surfaced here so a manager doesn't have
        to already know to go looking for what a rep hasn't acted on yet."""
        from src.models.lead import Lead, MqlStatus, SqlStatus

        is_manager_plus = self.actor.role in (
            "sales_manager", "exec", "org_admin", "super_admin",
        )
        stmt = (
            select(Lead)
            .where(
                Lead.org_id == self.org_id,
                Lead.is_deleted.is_(False),
                Lead.sql_status == SqlStatus.PENDING,
                # Only actually actionable once MQL has cleared — a lead
                # still MQL-pending isn't sales's decision yet (mirrors the
                # ordering guard sql_approve itself enforces).
                Lead.mql_status.in_([MqlStatus.APPROVED, MqlStatus.NOT_APPLICABLE]),
                # Third site, same fix. A manager's SQL queue is the one that
                # spans other people's leads, so a dead row here is noise for
                # somebody who cannot even tell at a glance that it is dead.
                Lead.status.notin_(TERMINAL_STATUSES),
            )
            .order_by(Lead.created_at.asc())
            .limit(10)
        )
        if is_manager_plus:
            stmt = self.apply_region_scope(stmt, Lead.region_id)
        else:
            # Not a manager — only leads THIS actor owns are theirs to
            # decide (the owner-lock sql_approve/reject enforce); anything
            # else isn't their call to make.
            stmt = stmt.where(Lead.owner_user_id == self.actor.user_id)
        rows = (await self.session.execute(stmt)).scalars()

        items: list[dict[str, Any]] = []
        for lead in rows:
            waiting_days = max(0, (now - lead.created_at).days) if lead.created_at else 0
            why = "awaiting SQL review"
            if waiting_days >= 1:
                why += f" — waiting {waiting_days} day{'s' if waiting_days != 1 else ''}"
            value = float(lead.estimated_value or 0)
            value_str = f"{lead.currency or 'USD'} {value:,.0f}" if value else "Not yet valued."
            items.append(
                {
                    "fingerprint": f"sql:{lead.id}",
                    "type": "sql_review",
                    "title": f"SQL review: {lead.subject}",
                    "why_now": why,
                    "detail": value_str,
                    "evidence_refs": [f"lead:{lead.id}"],
                    "source_employee": "platform",
                    "action": {"kind": "open_lead", "lead_id": str(lead.id)},
                    "subject": {"type": "leads", "id": str(lead.id)},
                    "revenue_impact": value,
                    "urgency": 0.85 if waiting_days >= 3 else 0.7,
                    "evidence_strength": 0.7,
                    "pinned": False,
                }
            )
        return items

    async def _ai_completed_items(self, now: datetime) -> list[dict[str, Any]]:
        """What the organization finished while you were away — visibility
        into autonomous work, with the audit chain one click away."""
        from src.models.action_intent import ActionIntent, IntentStatus

        cutoff = now - timedelta(hours=24)
        rows = (
            await self.session.execute(
                select(ActionIntent)
                .where(
                    ActionIntent.org_id == self.org_id,
                    ActionIntent.on_behalf_of_user_id == self.actor.user_id,
                    ActionIntent.status == IntentStatus.EXECUTED,
                    ActionIntent.executed_at >= cutoff,
                    ActionIntent.actor_kind == "agent",
                )
                .order_by(ActionIntent.executed_at.desc())
                .limit(5)
            )
        ).scalars()
        return [
            {
                "fingerprint": f"ai_done:{i.id}",
                "type": "ai_completed",
                "title": f"{(i.actor_agent_id or 'AI').replace('_', ' ').title()} completed: "
                + i.intent_type.replace("_", " "),
                "why_now": "executed "
                + (i.executed_at.strftime("%H:%M UTC") if i.executed_at else "recently"),
                "detail": (i.payload or {}).get("subject")
                or (i.payload or {}).get("title", ""),
                "evidence_refs": [f"intent:{i.id}", *list(i.evidence_refs or [])[:3]],
                "source_employee": i.actor_agent_id or "action_engine",
                "action": {"kind": "review_audit", "intent_id": str(i.id)},
                "subject": {
                    "type": i.subject_type,
                    "id": str(i.subject_id) if i.subject_id else None,
                },
                "revenue_impact": 0,
                "urgency": 0.3,
                "evidence_strength": 1.0,
                "pinned": False,
            }
            for i in rows
        ]

    async def _changes_item(self) -> list[dict[str, Any]]:
        """One quiet digest item when unread notifications exist — never a
        wall of rows (the bell holds the detail)."""
        from src.services.notification_service import NotificationService

        unread = await NotificationService(self.session, self.actor).list_mine(
            limit=50, unread_only=True
        )
        if not unread:
            return []
        return [
            {
                "fingerprint": "changes:digest",
                "type": "what_changed",
                "title": f"{len(unread)} update(s) since you left",
                "why_now": "latest: " + unread[0].title,
                "detail": "Open the notification bell for the full list.",
                "evidence_refs": [f"notification:{unread[0].id}"],
                "source_employee": "platform",
                "action": {"kind": "open_notifications"},
                "subject": {"type": "notifications", "id": None},
                "revenue_impact": 0,
                "urgency": 0.4,
                "evidence_strength": 0.6,
                "pinned": False,
            }
        ]

    async def _customer_items(self) -> list[dict[str, Any]]:
        """Post-Won customer follow-ups for the accounts the seller owns:
        renewals coming into window and customers whose health has slipped —
        composed by the Customer Workspace (MVP-4), never recomputed here."""
        from src.services.customer_workspace_service import CustomerWorkspaceService

        scan = await CustomerWorkspaceService(self.session, self.actor).owner_attention(
            self.actor.user_id
        )
        items: list[dict[str, Any]] = []
        for r in scan["renewals_in_window"][:5]:
            days = r.get("days_to_renewal")
            at_risk = r.get("at_risk")
            items.append({
                "fingerprint": f"customer_renewal:{r['account_id']}",
                "type": "customer_renewal",
                "title": f"Renewal approaching: {r['name']}",
                "why_now": (f"{days} day(s) to renewal"
                            + (" — at risk" if at_risk else "")),
                "detail": "Prepare the renewal from the customer workspace.",
                "evidence_refs": r.get("evidence_refs") or [f"account:{r['account_id']}"],
                "source_employee": "customer_workspace",
                "action": {"kind": "open_customer", "account_id": r["account_id"]},
                "subject": {"type": "accounts", "id": r["account_id"]},
                "revenue_impact": 0,
                "urgency": 0.95 if at_risk else 0.75,
                "evidence_strength": 0.7,
                "pinned": False,
            })
        for a in scan["customers_needing_attention"][:5]:
            items.append({
                "fingerprint": f"customer_health:{a['account_id']}",
                "type": "customer_health",
                "title": f"Customer needs attention: {a['name']}",
                "why_now": a.get("why", f"health {a.get('health_band')}"),
                "detail": "Re-engage and close open commitments.",
                "evidence_refs": a.get("evidence_refs") or [f"account:{a['account_id']}"],
                "source_employee": "customer_workspace",
                "action": {"kind": "open_customer", "account_id": a["account_id"]},
                "subject": {"type": "accounts", "id": a["account_id"]},
                "revenue_impact": 0,
                "urgency": 0.9 if a.get("health_band") == "at_risk" else 0.6,
                "evidence_strength": 0.7,
                "pinned": False,
            })
        return items

    async def _revenue_items(self) -> list[dict[str, Any]]:
        """The Revenue Controller's high-severity portfolio insights — for
        leadership roles only (a rep's Today stays deal-level). Consumed from
        the latest review; never recomputed here (MISSION-006 one-brain law)."""
        if self.actor.role not in ("sales_manager", "exec", "org_admin", "super_admin"):
            return []
        from src.services.revenue_controller_service import RevenueControllerService

        review = await RevenueControllerService(self.session, self.actor).latest_review()
        if review is None:
            return []
        items: list[dict[str, Any]] = []
        for i in review.insights or []:
            if i["severity"] != "high":
                continue
            items.append(
                {
                    "fingerprint": f"revenue:{review.id}:{i['code']}",
                    "type": "revenue_insight",
                    "title": "Revenue Controller: "
                    + i["code"].replace("_", " ").capitalize(),
                    "why_now": "; ".join(i["evidence"])[:200],
                    "detail": i["coaching"]["impact"],
                    "evidence_refs": [f"review:{review.id}"],
                    "source_employee": "revenue_controller",
                    "action": {"kind": "open_revenue"},
                    "subject": {"type": "revenue_reviews", "id": str(review.id)},
                    "revenue_impact": float(
                        (review.metrics or {}).get("target") or 0
                    ),
                    "urgency": 0.85,
                    "evidence_strength": 0.9,
                    "pinned": False,
                }
            )
        return items

    # ── Helpers ──────────────────────────────────────────────────────────

    async def _opportunity_values(
        self, opp_ids: list[uuid.UUID]
    ) -> dict[uuid.UUID, float]:
        if not opp_ids:
            return {}
        from src.models.opportunity import Opportunity

        # SCOPE-EXEMPT: opp_ids arrive already region/partner-scoped — they are
        # the subject ids of THIS user's own Today items (their approvals,
        # coach worries, commitments), so this is a values lookup on already
        # authorized rows, not a discovery query. org_id filter suffices.
        rows = (
            await self.session.execute(
                select(Opportunity.id, Opportunity.tcv_amount).where(
                    Opportunity.org_id == self.org_id,
                    Opportunity.id.in_(opp_ids),
                )
            )
        ).all()
        return {rid: float(amount or 0) for rid, amount in rows}
