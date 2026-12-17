
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, ClassVar, TypedDict

from sqlalchemy import select

from src.core.exceptions import Validation
from src.services.audit_rules import humanize_action, intent_label
from src.services.base import LEADERSHIP_ROLES, TenantScopedService
from src.services.coach_rules import risk_label

if TYPE_CHECKING:  # pragma: no cover - typing only
    from src.models.staffmind_session import StaffMindSession


class ToolRow(TypedDict, total=False):

    cite: str
    label: str
    detail: str
    extra_cites: list[str]
    non_evidence: bool


ToolRows = list[ToolRow]


def _looks_like_uuid(value: str) -> bool:
    try:
        uuid.UUID(str(value))
    except (ValueError, AttributeError, TypeError):
        return False
    return True


class AgentReadTools(TenantScopedService):

    @staticmethod
    def _coerce_uuid(value: Any) -> uuid.UUID | None:
        try:
            return uuid.UUID(str(value)) if value else None
        except (ValueError, AttributeError, TypeError):
            return None
    def _anchor_uuid(self, s: StaffMindSession, key: str) -> uuid.UUID | None:
        return self._coerce_uuid((s.anchors or {}).get(key))

    @staticmethod
    def _anchored_scope_note(opp_name_hint: str) -> dict[str, Any]:
        return {
            "cite": "anchor:scope",
            "label": "About the deal already under discussion",
            "detail": (
                f"No deal was named in this request, so this is about "
                f"{opp_name_hint} — the deal this conversation is anchored to. "
                "Say so if the question was about a different deal, and look "
                "that one up by name instead."
            ),
            "non_evidence": True,
        }

    async def _set_anchor(self, s: StaffMindSession, key: str, value: Any) -> None:
        anchors = dict(s.anchors or {})
        if value is None:
            anchors.pop(key, None)
        else:
            anchors[key] = str(value)
        s.anchors = anchors
        await self.session.flush()
    def _anchor_str(self, s: StaffMindSession, key: str) -> str | None:
        v = (s.anchors or {}).get(key)
        return str(v) if v else None
    _NAME_DISCOVERY_MIN = 0.35
    _NAME_SUBSTITUTION_MIN = 0.55
    _NAME_SUBSTITUTION_MARGIN = 0.12

    async def _resolve_account_by_name(
        self, name: str
    ) -> tuple[str | None, str | None, list[str]]:
        from src.models.account import Account

        frag = name.strip()
        if not frag:
            return None, None, []
        stmt = select(Account).where(
            Account.org_id == self.org_id,
            Account.is_deleted.is_(False),
            Account.name.ilike(f"%{frag}%"),
        )
        stmt = self.apply_region_scope(stmt, Account.region_id)
        stmt = self.apply_ownership_scope(stmt, Account.owner_user_id)
        stmt = await self.apply_restricted_partner_scope(stmt, Account.id)
        row = (await self.session.execute(stmt.limit(1))).scalars().first()
        if row is not None:
            return str(row.id), None, []

        from src.services.account_service import AccountService

        candidates = await AccountService(self.session, self.actor).dedup_check(
            frag, threshold=self._NAME_DISCOVERY_MIN, limit=3
        )
        if not candidates:
            return None, None, []
        best = candidates[0]
        runner_up = candidates[1].similarity if len(candidates) > 1 else 0.0
        confident = (
            best.similarity >= self._NAME_SUBSTITUTION_MIN
            and best.similarity - runner_up >= self._NAME_SUBSTITUTION_MARGIN
        )
        if not confident:
            return None, None, [c.name for c in candidates]
        return str(best.id), best.name, []
    async def _tool_revenue_review(self, args: dict[str, Any]) -> list[dict[str, Any]]:
        from src.services.revenue_controller_service import RevenueControllerService

        rc = RevenueControllerService(self.session, self.actor)
        if self.actor.role not in rc._ALLOWED_ROLES:
            return [{"cite": "revenue_review:leadership_only",
                     "label": "Leadership only",
                     "detail": "The revenue review is a leadership surface.",
                     "non_evidence": True}]
        fy = args.get("fiscal_year")
        fy = int(fy) if fy else None
        if str(args.get("movement", "")).lower() in ("true", "1", "yes"):
            mv = await rc.movement(fiscal_year=fy)
            if not mv.get("baseline"):
                return [
                    {
                        "cite": "movement:no-baseline",
                        "label": "Movement",
                        "detail": mv.get("note", "no snapshot history yet"),
                        "non_evidence": True,
                    }
                ]
            rows = [
                {
                    "cite": ref,
                    "label": "Movement since last snapshot",
                    "detail": (
                        f"won {mv['won_delta']:+,.0f}; weighted pipeline "
                        f"{mv['pipeline_delta']:+,.0f}; "
                        f"{len(mv['entered_pipeline'])} entered, "
                        f"{len(mv['left_pipeline'])} left, "
                        f"{len(mv['resized'])} resized ({mv['from']} → {mv['to']})"
                    ),
                }
                for ref in mv["evidence_refs"][:1]
            ]
            for r in mv["resized"][:5]:
                rows.append(
                    {
                        "cite": f"opportunity:{r['id']}",
                        "label": f"Resized: {r['name']}",
                        "detail": f"weighted delta {r['delta']:+,.0f}",
                    }
                )
            return rows
        review = await rc.latest_review(fiscal_year=fy) or await rc.review(
            fiscal_year=fy, trigger="on_demand"
        )
        written_at = review.created_at.date().isoformat()
        rows = [
            {
                "cite": f"review:{review.id}",
                "label": f"Revenue Controller read, written {written_at}",
                "detail": (
                    f"[Narrative as at {written_at} — the figures below are live] "
                    + (review.narrative or "")[:1200]
                ),
                "as_at": written_at,
                "extra_cites": list(review.evidence_refs or [])[:10],
            }
        ]
        try:
            live, live_refs = await rc._consume_metrics(fy or datetime.now(UTC).year)
        except Exception:
            live, live_refs = {}, []
        if live:
            rows.append(
                {
                    "cite": f"review:{review.id}",
                    "label": "Current position (read just now)",
                    "detail": "; ".join(
                        f"{self._METRIC_LABELS.get(k, k.replace('_', ' '))} {v}"
                        for k, v in live.items()
                        if isinstance(v, int | float | str) and v not in (None, "")
                    )[:1600],
                    "extra_cites": list(live_refs or [])[:10],
                }
            )
        for i in review.insights or []:
            rows.append(
                {
                    "cite": f"review:{review.id}",
                    "label": f"Insight: {i['code']} ({i['severity']})",
                    "detail": (
                        f"{'; '.join(i['evidence'])} → {i['coaching']['action']}"
                    ),
                }
            )
        return rows
    async def _tool_revenue_briefing(
        self, args: dict[str, Any]
    ) -> list[dict[str, Any]]:
        from src.core.exceptions import PermissionDenied
        from src.services.revenue_intelligence_service import (
            RevenueIntelligenceService,
        )

        fy = args.get("fiscal_year")
        try:
            b = await RevenueIntelligenceService(self.session, self.actor).briefing(
                fiscal_year=int(fy) if fy else None
            )
        except PermissionDenied:
            return [{"cite": "revenue_intelligence:leadership_only",
                     "label": "Leadership only",
                     "detail": "The revenue briefing is a leadership surface.",
                     "non_evidence": True}]
        rows: list[dict[str, Any]] = [{
            "cite": f"briefing:{b['fiscal_year']}",
            "label": "Executive summary",
            "detail": (b.get("executive_summary") or "")[:1200],
            "extra_cites": list(b.get("evidence_refs") or [])[:10],
        }]
        h = b.get("revenue_health") or {}
        rows.append({
            "cite": f"briefing:{b['fiscal_year']}",
            "label": f"Revenue health — pace {h.get('pace')}",
            "detail": h.get("pace_evidence", ""),
        })
        for r in (b.get("recommendations") or [])[:5]:
            rows.append({
                "cite": (r.get("evidence") or [f"briefing:{b['fiscal_year']}"])[0],
                "label": f"Recommendation (p{r.get('priority')}): {r.get('code')}",
                "detail": f"{r.get('action')} — {r.get('business_impact')}",
            })
        for w in (b.get("largest_risks") or [])[:3]:
            rows.append({
                "cite": f"assessment:{w.get('opportunity_id')}",
                "label": f"At-risk deal: {w.get('opportunity_name')}",
                "detail": "top risks: " + ", ".join(
                    w.get("top_risk_labels") or w.get("top_risks") or []
                ),
            })
        return rows
    async def _tool_customer_workspace(
        self, args: dict[str, Any]
    ) -> list[dict[str, Any]]:
        import uuid as _uuid

        from src.core.exceptions import NotFound
        from src.services.customer_workspace_service import CustomerWorkspaceService

        account_id = args.get("account_id")
        asked_for = str(args.get("name") or "").strip()
        substituted: str | None = None
        ambiguous: list[str] = []
        if not account_id and asked_for:
            account_id, substituted, ambiguous = await self._resolve_account_by_name(
                asked_for
            )
        if not account_id:
            if ambiguous:
                return [{"cite": "customer_workspace:ambiguous",
                         "label": f"Several customers could be {asked_for!r}",
                         "detail": (
                             "Did you mean " + ", ".join(ambiguous) + "? Ask "
                             "again with the full name - I will not pick one "
                             "for you."
                         ),
                         "non_evidence": True}]
            return [{"cite": "customer_workspace:not_found",
                     "label": "No customer",
                     "detail": "Name an account (account_id) or a customer name I can find.",
                     "non_evidence": True}]
        try:
            ws = await CustomerWorkspaceService(self.session, self.actor).workspace(
                _uuid.UUID(str(account_id))
            )
        except NotFound:
            return [{"cite": "customer_workspace:not_found",
                     "label": "Not found",
                     "detail": "No such customer in your scope.",
                     "non_evidence": True}]
        spelling_note = (
            [{"cite": "customer_workspace:name_match",
              "label": f"Answering about {substituted}",
              "detail": (
                  f"No customer is named exactly {asked_for!r}. "
                  f"{substituted} is the closest match and this answer is "
                  "about that customer - say so, and say the name you used. "
                  "If it is the wrong one, ask again with the full name."
              ),
              "non_evidence": True}]
            if substituted
            else []
        )
        c = ws["customer"]
        h = ws["health"]
        r = ws["renewal"]
        rows: list[dict[str, Any]] = [*spelling_note, {
            "cite": f"account:{c['id']}",
            "label": f"{c['name']} — health {h['score']} ({h['band']})",
            "detail": "; ".join(f"{f['label']} {f['points']:+d}" for f in h["factors"]),
        }]
        cs = ws["contract_status"]
        rows.append({
            "cite": f"account:{c['id']}",
            "label": f"Contract: {cs.get('status') or 'none'}",
            "detail": (f"renews in {cs.get('days_to_renewal')} day(s)"
                       if cs.get("days_to_renewal") is not None
                       else cs.get("note", "no contract dates synced")),
        })
        rows.append({
            "cite": f"account:{c['id']}",
            "label": f"Renewal: {r.get('status')}",
            "detail": ("blockers: " + "; ".join(r["blockers"])) if r.get("blockers")
                      else ("; ".join(r.get("reasons") or []) or "not due"),
        })
        for s in ws["expansion"]:
            rows.append({"cite": f"account:{c['id']}",
                         "label": f"Expansion: {s['code']}", "detail": s["evidence"]})
        nba = ws["recommendations"]["next_best_action"]
        rows.append({"cite": f"account:{c['id']}",
                     "label": "Next best action", "detail": nba["action"]})
        for m in ws["memory"]["meetings"][:3]:
            rows.append({"cite": m["cite"], "label": "Meeting memory",
                         "detail": (m.get("summary") or "")[:200]})
        return rows
    async def _tool_customer_briefing(
        self, args: dict[str, Any]
    ) -> list[dict[str, Any]]:
        from src.core.exceptions import PermissionDenied
        from src.services.customer_workspace_service import CustomerWorkspaceService

        try:
            b = await CustomerWorkspaceService(self.session, self.actor).briefing()
        except PermissionDenied:
            return [{"cite": "customer_briefing:leadership_only",
                     "label": "Leadership only",
                     "detail": "The customer briefing is a leadership surface.",
                     "non_evidence": True}]
        rows: list[dict[str, Any]] = [{
            "cite": "customer_briefing:summary", "label": "Customer briefing",
            "detail": b["summary"],
        }]
        for a in b.get("leadership_agenda") or []:
            rows.append({"cite": "customer_briefing:agenda", "label": "Agenda", "detail": a})
        for x in (b.get("customers_needing_attention") or [])[:5]:
            rows.append({"cite": (x.get("evidence_refs") or ["customer_briefing:attention"])[0],
                         "label": f"Attention: {x['name']}",
                         "detail": x.get("why", f"health {x.get('health_band')}")})
        for x in (b.get("renewals_in_window") or [])[:5]:
            rows.append({"cite": (x.get("evidence_refs") or ["customer_briefing:renewal"])[0],
                         "label": f"Renewal: {x['name']}",
                         "detail": f"{x.get('days_to_renewal')} day(s)"
                                   + (" — at risk" if x.get("at_risk") else "")})
        return rows
    async def _tool_operations_review(
        self, args: dict[str, Any]
    ) -> list[dict[str, Any]]:
        from src.core.exceptions import PermissionDenied
        from src.services.autonomous_ops_service import AutonomousOpsService

        svc = AutonomousOpsService(self.session, self.actor)
        try:
            latest = await svc.latest()
            history = await svc.history(limit=int(args.get("limit") or 8))
        except PermissionDenied:
            return [{"cite": "operations_review:leadership_only",
                     "label": "Leadership only",
                     "detail": "Autonomous operations is a leadership surface.",
                     "non_evidence": True}]
        if latest is None:
            return []
        rows: list[dict[str, Any]] = [{
            "cite": f"operations_review:{latest.id}",
            "label": "Latest overnight cycle",
            "detail": (latest.narrative or "")[:1200],
            "extra_cites": list(latest.evidence_refs or [])[:10],
        }]
        for e in (latest.escalations or [])[:6]:
            rows.append({
                "cite": (e.get("evidence") or [f"operations_review:{latest.id}"])[0],
                "label": f"Escalation: {e['code']} ({e['severity']})",
                "detail": f"{e['why']} → {e['suggested_action']}",
            })
        diff = latest.changed_since_prev or {}
        if diff.get("baseline"):
            rows.append({
                "cite": f"operations_review:{latest.id}",
                "label": "What changed since the prior cycle",
                "detail": (f"won {diff.get('won_delta', 0):+,.0f}; gap "
                           f"{diff.get('gap_delta', 0):+,.0f}; new: "
                           f"{', '.join(diff.get('new_escalations') or []) or 'none'}; "
                           f"resolved: "
                           f"{', '.join(diff.get('resolved_escalations') or []) or 'none'}"),
            })
        for h in history[1:6]:
            when = h.created_at.date().isoformat() if h.created_at else "—"
            rows.append({
                "cite": f"operations_review:{h.id}",
                "label": f"Prior cycle ({when})",
                "detail": (h.narrative or "")[:300],
            })
        return rows
    async def _tool_revenue_memory(
        self, args: dict[str, Any]
    ) -> list[dict[str, Any]]:
        from src.models.revenue_review import RevenueReview

        if self.actor.role not in (
            LEADERSHIP_ROLES | {"sales_manager"}
        ):
            return [{"cite": "revenue_memory:leadership_only",
                     "label": "Leadership only",
                     "detail": "Revenue memory is a leadership surface.",
                     "non_evidence": True}]
        fy = args.get("fiscal_year")
        limit = int(args.get("limit") or 6)
        stmt = (
            select(RevenueReview)
            .where(RevenueReview.org_id == self.org_id)
            .order_by(RevenueReview.created_at.desc())
            .limit(max(1, min(limit, 20)))
        )
        if fy:
            stmt = stmt.where(RevenueReview.fiscal_year == int(fy))
        rows: list[dict[str, Any]] = [{
            "cite": "revenue_memory:as_of",
            "label": "These are past reviews, not the current position",
            "detail": (
                "Each row below is a snapshot of what was true ON ITS OWN DATE. "
                "Report them as history ('as at <date>, ...'), never as the "
                "position today — a target, gap or coverage figure may have "
                "changed since. For the CURRENT numbers call revenue_review."
            ),
            "non_evidence": True,
        }]
        for r in (await self.session.execute(stmt)).scalars():
            as_at = r.created_at.date().isoformat()
            rows.append({
                "cite": f"review:{r.id}",
                "label": f"Review as at {as_at} ({r.trigger})",
                "detail": f"[Snapshot as at {as_at}] " + (r.narrative or "")[:800],
                "as_at": as_at,
                "insight_codes": [i.get("code") for i in (r.insights or [])],
            })
        if len(rows) == 1:
            rows = []
            rows.append({"cite": "revenue_memory:empty",
                         "label": "No reviews yet",
                         "detail": "No executive revenue reviews recorded yet.",
                         "non_evidence": True})
        return rows
    async def _tool_deal_assessment(
        self, s: StaffMindSession, opportunity_id: Any
    ) -> list[dict[str, Any]]:
        from src.services.deal_coach_service import DealCoachService

        coach = DealCoachService(self.session, self.actor)
        named = self._coerce_uuid(opportunity_id)
        if named is not None:
            await self._set_anchor(s, "opportunity", named)
        opp_id = named
        from_anchor = False
        anchor_note = (
            [self._anchored_scope_note(str(opp_id))] if from_anchor else []
        )
        if opp_id is None:
            worries = await coach.worry_ranking(limit=5)
            return [
                {
                    "cite": f"assessment:{w['opportunity_id']}",
                    "label": f"{w['opportunity_name']} (risk score {w['risk_score']})",
                    "detail": "top risks: " + ", ".join(
                        w.get("top_risk_labels") or w["top_risks"]
                    ),
                    "opportunity_id": w["opportunity_id"],
                }
                for w in worries
            ]
        assessment = await coach.latest(opp_id) or await coach.assess(
            opp_id, trigger="on_demand"
        )
        rows: list[dict[str, Any]] = [
            *anchor_note,
            {
                "cite": f"assessment:{opp_id}",
                "label": "Deal Coach read",
                "detail": (assessment.narrative or "")[:1200],
                "risk_score": assessment.risk_score,
                "extra_cites": list(assessment.evidence_refs or []),
            }
        ]
        for r in assessment.risks or []:
            rows.append(
                {
                    "cite": f"assessment:{opp_id}",
                    "label": f"Risk: {risk_label(r['code'])} ({r['severity']})",
                    "detail": (
                        f"{'; '.join(r['evidence'])} → {r['coaching']['action']} "
                        f"(expected: {r['coaching']['expected_outcome']})"
                    ),
                }
            )
        return rows
    async def _tool_leads_query(self, question: str) -> list[dict[str, Any]]:
        from collections import Counter
        from datetime import datetime, timedelta

        from src.services.lead_service import LeadService

        team_wide = self.actor.role in (LEADERSHIP_ROLES | {"sales_manager"})
        items, _total = await LeadService(self.session, self.actor).list(
            include_terminal=True,
            limit=1000,
            owner_user_id=None if team_wide else self.actor.user_id,
        )
        if not items:
            return []

        def _s(v: Any) -> str:
            return getattr(v, "value", v) or "unknown"

        now = datetime.now(UTC)
        by_status: Counter[str] = Counter(_s(lead.status) for lead in items)
        by_source: Counter[str] = Counter((lead.source_channel or "unknown") for lead in items)
        mql_ok = sum(1 for lead in items if _s(lead.mql_status) == "approved")
        sql_ok = sum(1 for lead in items if _s(lead.sql_status) == "approved")
        converted = by_status.get("converted", 0)
        disqualified = by_status.get("disqualified", 0)
        open_leads = sum(
            v for k, v in by_status.items() if k not in ("converted", "disqualified")
        )

        def _since(days: int) -> int:
            cut = now - timedelta(days=days)
            return sum(1 for lead in items if lead.created_at and lead.created_at >= cut)

        created_today = sum(
            1 for lead in items if lead.created_at and lead.created_at.date() == now.date()
        )
        status_line = ", ".join(
            f"{k} {v}" for k, v in sorted(by_status.items(), key=lambda kv: -kv[1])
        )
        source_line = ", ".join(f"{k} {v}" for k, v in by_source.most_common(6))

        rendered = (
            f"Leads snapshot ({'team scope' if team_wide else 'your leads'}):\n"
            f"- Total leads: {len(items)}\n"
            f"- Open (still working): {open_leads}\n"
            f"- By status: {status_line}\n"
            f"- Qualification: MQL-approved {mql_ok}, SQL-approved {sql_ok}\n"
            f"- Converted to opportunities: {converted}; disqualified: {disqualified}\n"
            f"- Created: {created_today} today, {_since(7)} in last 7 days, "
            f"{_since(30)} in last 30 days, {_since(90)} in last 90 days\n"
            f"- By source: {source_line}"
        )
        rows: list[dict[str, Any]] = [
            {"cite": "leads:summary", "label": "Lead funnel snapshot", "detail": rendered}
        ]
        recent = sorted(items, key=lambda lead: (lead.created_at or now), reverse=True)[:15]
        for lead in recent:
            company = lead.company_name or lead.subject or "Lead"
            detail = f"{_s(lead.status)} · MQL {_s(lead.mql_status)} · SQL {_s(lead.sql_status)}"
            if lead.source_channel:
                detail += f" · {lead.source_channel}"
            if lead.created_at:
                detail += f" · created {lead.created_at.date().isoformat()}"
            rows.append({"cite": f"lead:{lead.id}", "label": company, "detail": detail})
        return rows

    async def _tool_meeting_recap(
        self, s: StaffMindSession, opportunity_id: Any
    ) -> list[dict[str, Any]]:
        from src.models.activity_transcript import (
            ActionItem,
            Activity,
            MeetingTranscript,
        )

        named = self._coerce_uuid(opportunity_id)
        if named is not None:
            await self._set_anchor(s, "opportunity", named)
        opp_id = named or self._anchor_uuid(s, "opportunity")
        from_anchor = named is None and opp_id is not None
        rows: list[dict[str, Any]] = (
            [self._anchored_scope_note(str(opp_id))] if from_anchor else []
        )
        if opp_id is not None:
            from src.services.opportunity_service import OpportunityService

            await OpportunityService(self.session, self.actor).get(opp_id)
        tq = (
            select(MeetingTranscript)
            .where(
                MeetingTranscript.org_id == self.org_id,
                MeetingTranscript.summary_json.isnot(None),
            )
            .order_by(MeetingTranscript.recorded_at.desc())
            .limit(3)
        )
        if opp_id is None:
            from src.models.opportunity import Opportunity

            my_tids = (
                select(Activity.transcript_id)
                .join(Opportunity, Opportunity.id == Activity.opportunity_id)
                .where(
                    Activity.org_id == self.org_id,
                    Activity.transcript_id.isnot(None),
                    Opportunity.owner_user_id == self.actor.user_id,
                )
            )
            tq = tq.where(MeetingTranscript.id.in_(my_tids))
        if opp_id is not None:
            activity_tids = (
                select(Activity.transcript_id)
                .where(
                    Activity.org_id == self.org_id,
                    Activity.opportunity_id == opp_id,
                    Activity.transcript_id.isnot(None),
                )
            )
            tq = tq.where(MeetingTranscript.id.in_(activity_tids))
        deal_names: dict[Any, str] = {}
        if opp_id is None:
            from src.models.opportunity import Opportunity

            pairs = (
                await self.session.execute(
                    select(Activity.transcript_id, Opportunity.name)
                    .join(Opportunity, Opportunity.id == Activity.opportunity_id)
                    .where(
                        Activity.org_id == self.org_id,
                        Activity.transcript_id.isnot(None),
                    )
                )
            ).all()
            deal_names = {tid: name for tid, name in pairs if tid}
            rows.append(
                {
                    "cite": "meeting_recap:scope",
                    "label": "Scope of these meetings",
                    "detail": (
                        "No specific deal was named, so these are your most "
                        "recent meetings ACROSS ALL your deals. Each row names "
                        "its deal — do not attribute one deal's meeting to "
                        "another. To answer about one deal, look it up first."
                    ),
                    "non_evidence": True,
                }
            )
        for t in (await self.session.execute(tq)).scalars():
            summary = t.summary_json or {}
            deal = deal_names.get(t.id)
            label = f"Meeting {t.recorded_at.date().isoformat()}"
            if deal:
                label = f"{label} — {deal}"
            rows.append(
                {
                    "cite": f"transcript:{t.id}",
                    "label": label,
                    "deal": deal,
                    "detail": str(summary.get("summary_markdown", ""))[:1500],
                    "key_decisions": summary.get("key_decisions"),
                    "risks": summary.get("risks"),
                }
            )
        if opp_id is not None:
            items = (
                await self.session.execute(
                    select(ActionItem)
                    .where(
                        ActionItem.org_id == self.org_id,
                        ActionItem.opportunity_id == opp_id,
                    )
                    .order_by(ActionItem.created_at.desc())
                    .limit(10)
                )
            ).scalars()
            for ai in items:
                rows.append(
                    {
                        "cite": f"task:{ai.id}",
                        "label": f"Commitment ({humanize_action(ai.status.value)})",
                        "detail": ai.description[:300],
                        "due": str(ai.due_date) if ai.due_date else None,
                    }
                )
        return rows
    async def _tool_opportunity_memory(
        self, s: StaffMindSession, opportunity_id: Any
    ) -> list[dict[str, Any]]:
        from src.services.opportunity_workspace_service import (
            OpportunityWorkspaceService,
        )

        named = self._coerce_uuid(opportunity_id)
        if named is not None:
            await self._set_anchor(s, "opportunity", named)
        opp_id = named or self._anchor_uuid(s, "opportunity")
        from_anchor = named is None and opp_id is not None
        if opp_id is None:
            return []
        mem = await OpportunityWorkspaceService(self.session, self.actor).memory(opp_id)
        rows: list[dict[str, Any]] = (
            [self._anchored_scope_note(str(opp_id))] if from_anchor else []
        )
        for m in mem.get("meetings", []):
            rows.append({
                "cite": m["cite"],
                "label": f"Meeting {m['date']}",
                "detail": m["summary"][:1500],
                "key_decisions": m.get("key_decisions"),
            })
        for tag in mem.get("knowledge_tags", []):
            rows.append({
                "cite": tag["cite"],
                "label": f"Knowledge: {tag['type']}",
                "detail": (tag.get("content") or "")[:500],
            })
        for field, label in (
            ("notes", "Deal notes"),
            ("competitor_intel", "Competitor intel"),
            ("closed_won_reasons", "Won reasons"),
            ("coach_read", "Deal Coach read"),
        ):
            val = mem.get(field)
            if val:
                rows.append({
                    "cite": f"opportunity:{opp_id}",
                    "label": label,
                    "detail": str(val)[:1500],
                })
        return rows
    async def _tool_what_changed(self, hours: int) -> list[dict[str, Any]]:
        from src.models.action_intent import ActionIntent, IntentStatus
        from src.services.notification_service import NotificationService

        hours = max(1, min(hours, 24 * 7))
        cutoff = datetime.now(UTC) - timedelta(hours=hours)
        rows: list[dict[str, Any]] = []
        for n in await NotificationService(self.session, self.actor).list_mine(limit=10):
            if n.created_at and n.created_at >= cutoff:
                rows.append(
                    {
                        "cite": f"notification:{n.id}",
                        "label": n.title,
                        "detail": n.body[:300],
                        "at": n.created_at.isoformat(),
                    }
                )
        executed = (
            await self.session.execute(
                select(ActionIntent)
                .where(
                    ActionIntent.org_id == self.org_id,
                    ActionIntent.on_behalf_of_user_id == self.actor.user_id,
                    ActionIntent.status == IntentStatus.EXECUTED,
                    ActionIntent.executed_at >= cutoff,
                )
                .order_by(ActionIntent.executed_at.desc())
                .limit(10)
            )
        ).scalars()
        for i in executed:
            rows.append(
                {
                    "cite": f"intent:{i.id}",
                    "label": f"AI work: {intent_label(i.intent_type)}",
                    "detail": f"by {i.actor_agent_id or 'you'}",
                    "at": i.executed_at.isoformat() if i.executed_at else None,
                }
            )
        return rows
    async def _tool_my_focus(self) -> list[dict[str, Any]]:
        from src.services.today_service import TodayService

        queue = await TodayService(self.session, self.actor).queue()
        return [
            {
                "cite": item["fingerprint"],
                "label": item["title"],
                "detail": f"{item['why_now']} — {item.get('detail', '')}"[:300],
                "priority_why": item["priority"]["why"],
                "source_employee": item["source_employee"],
                "extra_cites": list(item.get("evidence_refs") or [])[:3],
            }
            for item in queue["primary"]
        ]
    async def _tool_opportunity_lookup(
        self, s: StaffMindSession, name_fragment: str
    ) -> list[dict[str, Any]]:
        if not name_fragment.strip():
            raise Validation("opportunity_lookup requires a name.")
        from src.services.opportunity_service import OpportunityService

        opps, _ = await OpportunityService(self.session, self.actor).list(limit=200)
        frag = name_fragment.lower()
        matches = [o for o in opps if frag in (o.name or "").lower()][:5]
        rows = [
            {
                "cite": f"opportunity:{o.id}",
                "label": o.name,
                "detail": (
                    f"stage {o.stage.value}; value {o.tcv_amount} {o.tcv_currency}; "
                    f"close {o.expected_close_date or 'unset'}"
                ),
                "opportunity_id": str(o.id),
            }
            for o in matches
        ]
        await self._set_anchor(
            s, "opportunity", matches[0].id if len(matches) == 1 else None
        )
        return rows


    _NAME_LOOKUPS: ClassVar[dict[str, str]] = {
        "account_id": "account",
        "service_offering_id": "offering",
        "region_id": "region",
        "owner_user_id": "user",
    }

    async def _name_candidates(self, kind: str) -> list[tuple[Any, str]]:
        if kind == "offering":
            from src.models.service_offering import ServiceOffering

            rows = await self.session.execute(
                select(ServiceOffering.id, ServiceOffering.name)
                .where(ServiceOffering.org_id == self.org_id)
                .limit(500)
            )
            return [(i, n) for i, n in rows.all()]
        if kind == "region":
            from src.models.region import Region

            rows = await self.session.execute(
                select(Region.id, Region.name)
                .where(Region.org_id == self.org_id)
                .where(Region.is_active.is_(True))
                .limit(200)
            )
            return [(i, n) for i, n in rows.all()]
        if kind == "user":
            from src.models.user import User

            rows = await self.session.execute(
                select(User.id, User.first_name, User.last_name, User.email)
                .where(User.org_id == self.org_id)
                .where(User.is_deleted.is_(False))
                .limit(1000)
            )
            out: list[tuple[Any, str]] = []
            for uid, first, last, email in rows.all():
                full = f"{first or ''} {last or ''}".strip()
                out.append((uid, full or email))
            return out
        raise ValueError(f"no candidate source for {kind!r}")

    async def _resolve_named_filters(
        self, entity: str, raw: Any
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        from src.services import agent_query_rules as q

        if not isinstance(raw, dict):
            return raw, []
        spec = q.entity_spec(entity)
        out: dict[str, Any] = {}
        notes: list[dict[str, Any]] = []
        for field, value in raw.items():
            kind = self._NAME_LOOKUPS.get(field)
            f = spec.filters.get(field)
            if kind is None or f is None or f.kind != "uuid":
                out[field] = value
                continue
            resolved: list[Any] = []
            candidates: list[tuple[Any, str]] | None = None
            for item in q._as_list(value):
                token = str(item).strip()
                if not token or token.lower() in q._SELF_TOKENS or _looks_like_uuid(token):
                    resolved.append(item)
                    continue
                if kind == "account":
                    found, substituted, ambiguous = await self._resolve_account_by_name(
                        token
                    )
                    match = q.NameMatch(
                        id=found, substituted=substituted, ambiguous=tuple(ambiguous)
                    )
                else:
                    if candidates is None:
                        candidates = await self._name_candidates(kind)
                    match = q.rank_name_matches(token, candidates)
                if match.ambiguous:
                    raise Validation(
                        f"{field}={token!r} could mean "
                        + " or ".join(match.ambiguous)
                        + ". Ask which one is meant - I will not choose."
                    )
                if match.id is None:
                    raise Validation(
                        f"{field}={token!r} matches nothing you can see. Check "
                        "the spelling, or summarize by that dimension to list "
                        "what exists."
                    )
                resolved.append(match.id)
                if match.substituted:
                    notes.append(
                        {
                            "cite": f"name_match:{field}",
                            "label": f"Read {token!r} as {match.substituted}",
                            "detail": (
                                f"Nothing is named exactly {token!r}. "
                                f"{match.substituted} is the closest match and "
                                "these numbers are about that one - say so, and "
                                "say the name you used."
                            ),
                            "non_evidence": True,
                        }
                    )
            out[field] = resolved
        return out, notes

    _METRIC_LABELS: ClassVar[dict[str, str]] = {
        "weighted_pipeline": (
            "weighted pipeline (PROMISED deals closing inside this fiscal "
            "year only - narrower than all open deals)"
        ),
        "won_to_date": "won to date (firm wins, this fiscal year)",
        "won_provisional": "won provisionally (not firm, this fiscal year)",
        "target": "target (this fiscal year)",
        "gap": "gap to target (this fiscal year)",
        "coverage": "coverage (weighted pipeline divided by the gap)",
    }

    def _query_service(self, entity: str):
        from src.services.account_service import AccountService
        from src.services.contact_service import ContactService
        from src.services.lead_service import LeadService
        from src.services.opportunity_service import OpportunityService

        return {
            "opportunities": OpportunityService,
            "leads": LeadService,
            "accounts": AccountService,
            "contacts": ContactService,
        }[entity](self.session, self.actor)

    @staticmethod
    def _filters_sentence(entity: str, filters: dict[str, Any]) -> str:
        if not filters:
            return f"all {entity} you can see"
        parts = []
        for name, value in sorted(filters.items()):
            if isinstance(value, list):
                shown = ", ".join(
                    getattr(v, "value", str(v)) for v in value[:4]
                )
                if len(value) > 4:
                    shown += f", +{len(value) - 4} more"
            else:
                shown = getattr(value, "value", str(value))
            parts.append(f"{name}={shown}")
        return "; ".join(parts)

    @staticmethod
    def _unowned_scope_note(
        label: str, filters: dict[str, Any], count: int
    ) -> dict[str, Any] | None:
        if "owner_user_id" in filters or not count:
            return None
        return {
            "cite": "tool_scope:population",
            "label": f"These are all {label} you can see, not only yours",
            "detail": (
                f"No owner filter was applied, so this covers every one of the "
                f"{label} in your scope - including records owned by other "
                "people. If the question was about the asker's own work, run "
                'it again with owner_user_id="me". Do not describe these as '
                '"your" records otherwise.'
            ),
            "non_evidence": True,
        }

    def _record_row(self, entity: str, item: Any) -> dict[str, Any]:
        if entity == "opportunities":
            return {
                "cite": f"opportunity:{item.id}",
                "label": item.name,
                "detail": (
                    f"{item.stage.value}"
                    + (f" / {item.close_outcome.value}" if item.close_outcome else "")
                    + f"; value {item.tcv_amount or 'unset'} {item.tcv_currency}"
                    + f"; {item.probability_pct}% probability"
                    + f"; expected close {item.expected_close_date or 'unset'}"
                ),
                "opportunity_id": str(item.id),
            }
        if entity == "accounts":
            return {
                "cite": f"account:{item.id}",
                "label": item.name,
                "detail": (
                    f"{getattr(item.account_status, 'value', item.account_status)}"
                    + (
                        f"; revenue {item.public_revenue_usd}"
                        if getattr(item, "public_revenue_usd", None)
                        else ""
                    )
                ),
                "account_id": str(item.id),
            }
        if entity == "contacts":
            name = f"{item.get('first_name') or ''} {item.get('last_name') or ''}".strip()
            return {
                "cite": f"contact:{item['id']}",
                "label": name or (item.get("email") or "Contact"),
                "detail": "; ".join(
                    part for part in (
                        item.get("title"),
                        item.get("email"),
                        (f"at {item['account_name']}" if item.get("account_name") else None),
                    ) if part
                ),
                "contact_id": str(item["id"]),
            }
        return {
            "cite": f"lead:{item.id}",
            "label": item.subject,
            "detail": (
                f"{item.status.value}; MQL {item.mql_status.value}; "
                f"SQL {item.sql_status.value}; "
                f"value {item.estimated_value or 'unset'} {item.currency or ''}".strip()
            ),
            "lead_id": str(item.id),
        }

    async def _tool_find_records(self, args: dict[str, Any]) -> list[dict[str, Any]]:
        from src.services import agent_query_rules as q

        entity = str(args.get("entity") or "").strip().lower()
        spec = q.entity_spec(entity)
        named, name_notes = await self._resolve_named_filters(
            entity, args.get("filters")
        )
        filters = q.coerce_filters(
            entity, named, actor_user_id=self.actor.user_id
        )
        sort = str(args.get("sort") or "").strip().lower() or None
        if sort and sort not in spec.sort:
            raise Validation(
                f"{entity} cannot be sorted by {sort!r}. Available: "
                f"{', '.join(spec.sort)}."
            )
        order = "asc" if str(args.get("order") or "").lower() == "asc" else "desc"
        try:
            limit = int(args.get("limit") or 20)
        except (TypeError, ValueError):
            limit = 20
        limit = max(1, min(limit, q.MAX_RECORDS))

        svc = self._query_service(entity)
        items, total = await svc.list(
            **filters, sort=sort, order=order, limit=limit, offset=0
        )
        rows = [*name_notes, *(self._record_row(entity, item) for item in items)]
        scope = self._filters_sentence(spec.label, filters)
        if len(rows) == len(name_notes):
            return [
                *name_notes,
                {
                    "cite": "find_records:none",
                    "label": f"No {spec.label} match",
                    "detail": (
                        f"Searched {scope}. Nothing matched — this is an empty "
                        "result, not a missing capability."
                    ),
                    "non_evidence": True,
                }
            ]
        shown = len(rows) - len(name_notes)
        note = self._unowned_scope_note(
            spec.label, filters, shown
        )
        if note:
            rows.append(note)
        if total > shown:
            rows.append(
                {
                    "cite": "find_records:more",
                    "label": f"{total:,} {spec.label} match in total",
                    "detail": (
                        f"Showing {shown} of {total:,}, ordered by "
                        f"{sort or 'most recently created'} {order}. Searched "
                        f"{scope}. Narrow the filters or summarize instead of "
                        "describing these as the whole set."
                    ),
                    "non_evidence": True,
                }
            )
        return rows

    async def _tool_summarize_records(
        self, args: dict[str, Any]
    ) -> list[dict[str, Any]]:
        from src.services import agent_query_rules as q
        from src.services.aggregation import DEFAULT_MAX_BUCKETS

        entity = str(args.get("entity") or "").strip().lower()
        spec = q.entity_spec(entity)
        group_by = (
            str(args.get("group_by") or "").strip().lower()
            or spec.default_group_by
            or ""
        )
        if not spec.group_by:
            raise Validation(
                f"{entity.capitalize()} cannot be broken down into groups yet. "
                f"Use find_records to list {spec.label}, or summarize "
                "opportunities or leads instead."
            )
        if group_by not in spec.group_by:
            raise Validation(
                f"{entity} cannot be grouped by {group_by!r}. Available: "
                f"{', '.join(spec.group_by)}."
            )
        named, name_notes = await self._resolve_named_filters(
            entity, args.get("filters")
        )
        filters = q.coerce_filters(
            entity, named, actor_user_id=self.actor.user_id
        )
        try:
            max_buckets = int(args.get("max_buckets") or DEFAULT_MAX_BUCKETS)
        except (TypeError, ValueError):
            max_buckets = DEFAULT_MAX_BUCKETS
        max_buckets = max(1, min(max_buckets, DEFAULT_MAX_BUCKETS))

        svc = self._query_service(entity)
        summary = await svc.summarize(
            group_by=group_by, max_buckets=max_buckets, **filters
        )
        scope = self._filters_sentence(spec.label, filters)
        measure = "tcv" if entity == "opportunities" else "estimated_value"

        def _amounts(source: dict[str, Any], key: str) -> str:
            by_ccy = source.get(f"{key}_by_currency") or {}
            return ", ".join(f"{v} {c}" for c, v in by_ccy.items()) or "no value"

        rows: list[dict[str, Any]] = [*name_notes]
        for bucket in summary["rows"]:
            detail = f"{bucket['count']} {spec.label}; {_amounts(bucket, measure)}"
            weighted = _amounts(bucket, "weighted")
            if weighted != "no value":
                detail += f"; weighted {weighted}"
            rows.append(
                {
                    "cite": bucket.get("cite")
                    or f"group:{entity}.{group_by}.{bucket['bucket']}",
                    "label": f"{bucket['bucket']} — {bucket['count']} {spec.label}",
                    "detail": f"{detail}. Grouped by {group_by} across {scope}.",
                }
            )

        totals = summary.get("totals") or {}
        total_detail = f"{totals.get('count', 0)} {spec.label}; {_amounts(totals, measure)}"
        weighted_total = _amounts(totals, "weighted")
        if weighted_total != "no value":
            total_detail += f"; weighted {weighted_total}"
        rows.append(
            {
                "cite": f"group:{entity}.{group_by}.__total__",
                "label": f"Total across all {summary['bucket_count']} groups",
                "detail": (
                    f"{total_detail}. Counted in the database over {scope} — "
                    "the full matching population, not a sample."
                ),
            }
        )
        note = self._unowned_scope_note(
            spec.label, filters, totals.get("count") or 0
        )
        if note:
            rows.append(note)
        for key in ("fx_note", "note"):
            if summary.get(key):
                rows.append(
                    {
                        "cite": f"group:{entity}.{key}",
                        "label": "About these numbers",
                        "detail": str(summary[key]),
                        "non_evidence": True,
                    }
                )
        return rows
