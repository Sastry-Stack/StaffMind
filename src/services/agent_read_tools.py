"""Agent read-tool implementations — the shared, agent-independent tool host
(ADR-009, Tool Registry completion).

These are the READ tools both agents use. They were lifted verbatim out of
AskStaffMindService so the implementations are owned by NEITHER agent: Ask
StaffMind (the operator) and the Analyst (the researcher) each construct an
AgentReadTools(session, actor) and hand it to the Tool Registry
(src/agents/tools.py) — one implementation, one dispatch, no duplication.

Contract:
  * READ-ONLY — no tool here writes. Every governed write stays on the Action
    Execution Engine (StaffMind's confirm_action path); nothing changed.
  * Iron Rule 4 — every tool reads through the SCOPED services (org + region +
    restricted-partner), and leadership-gated tools refuse a rep honestly.
  * Typed I/O — inputs are coerced/validated by the registry
    (dispatch_staffmind_tool + staffmind_tool_input_schema); every row is a
    ToolRow carrying a cite id the citation validator checks.
"""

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
    """The typed output contract for a tool row. A row ALWAYS carries a
    cite (the citation validator keys on it); label/detail render
    it; extra_cites adds more ids. A refusal / honest-absence row sets
    non_evidence=True so it is shown to the model but never enters the
    citable evidence set. Tools may attach further tool-specific keys
    (e.g. risks, due, priority_why) — documented per tool."""

    cite: str
    label: str
    detail: str
    extra_cites: list[str]
    non_evidence: bool


#: A tool's typed output: rows each conforming to ToolRow (plus tool extras).
ToolRows = list[ToolRow]


def _looks_like_uuid(value: str) -> bool:
    """Cheap enough to run per filter value, and it only has to be right
    about things that ARE ids -- a false negative just gets looked up."""
    try:
        uuid.UUID(str(value))
    except (ValueError, AttributeError, TypeError):
        return False
    return True


class AgentReadTools(TenantScopedService):
    """Shared read-tool host. Constructed (session, actor); used by both
    Ask StaffMind and the Analyst. Read-only — writes never happen here."""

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
        """Declare that an answer is about the ANCHORED deal, not a named one.

        Without this the rows look identical whether the caller named a deal or
        silently inherited one, so an answer about the wrong deal is
        indistinguishable from an answer about the right one — and it arrives
        with real citations. Non-evidence: the model must be able to read the
        caveat and say it, never cite it as a fact.
        """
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
        """Point the conversation at a record, or clear it with `value=None`.

        The anchor is what makes "why is it at risk?" resolve to the deal the
        previous turn was about. It had exactly one writer — a name lookup that
        matched exactly one deal — and no way to change or clear it, so the
        FIRST deal named in a session became the answer to every later
        deal-scoped question in it. Asked to compare three deals, StaffMind
        assessed the same one three times and said so.
        """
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
    #: Worth MENTIONING. Below this a name resembles nothing in the book and
    #: "not found" is the true answer. Deliberately low, because the failure
    #: this closes was a plausible customer reported as absent — and a name we
    #: can name is always better than a dead end, even when we are unsure.
    _NAME_DISCOVERY_MIN = 0.35
    #: Worth ANSWERING ABOUT. Above this, with no rival close behind, we read
    #: the near match as the customer meant and say which name we used.
    #: Stricter than the dedup SUGGESTION threshold on purpose: showing a
    #: human a possible duplicate on a form they are reviewing is a cheaper
    #: mistake than narrating one customer's numbers under another's name.
    #:
    #: Measured, not guessed: "Western Governor University" scores 0.645
    #: against "Western Governors University", while "Northwind Healthcare"
    #: scores 0.542 against "Northwind Health" — close enough to raise, not
    #: close enough to assume.
    _NAME_SUBSTITUTION_MIN = 0.55
    #: How far ahead of the runner-up the winner must be. Two names this close
    #: to each other ("Northwind Health" / "Northwind Health Group") are a
    #: question, not a match — answering about either would be a coin toss
    #: wearing a citation.
    _NAME_SUBSTITUTION_MARGIN = 0.12

    async def _resolve_account_by_name(
        self, name: str
    ) -> tuple[str | None, str | None, list[str]]:
        """Scoped account lookup by name (Iron Rule 4).

        Returns ``(account_id, substituted_name, ambiguous_names)``:
        `substituted_name` is set ONLY when the caller's spelling was not found
        and a near match was used instead, so the tool can SAY so.

        This used to be a bare ``ilike('%name%')``, which meant a name had to
        be a literal substring of the stored one. "Western Governors
        University" was reported as missing when asked for as "Western Governor
        University" — the missing letter is mid-string, so the substring test
        fails even though the account is plainly there. Meanwhile the platform
        already had the right instrument: ``AccountService.dedup_check`` does
        trigram similarity, per-org threshold, all three Iron-Rule-4 layers.
        There were simply two implementations of "find an account by name" and
        the agent had the weaker one (rule 12).

        A near match is USED, never guessed at silently: the caller declares
        the substitution in a non-citable row, so an answer about a different
        customer than the one named can never look like an answer about the
        one that was named.
        """
        from src.models.account import Account

        frag = name.strip()
        if not frag:
            return None, None, []
        # Exact-ish first: a literal containment match is what the user asked
        # for, and it must not be beaten by a fuzzy rival.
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

        # Search WIDE, act NARROW. One threshold meant a name that scored 0.54
        # came back as "no such account" — the same dead end the exact-match
        # version produced, just one notch down. Discovery decides what is
        # worth naming; substitution decides what is worth answering about.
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
        """Collaboration with the Revenue Controller (MISSION-006): the CRO's
        read or the snapshot-diff movement — consumed, never recomputed."""
        from src.services.revenue_controller_service import RevenueControllerService

        rc = RevenueControllerService(self.session, self.actor)
        if self.actor.role not in rc._ALLOWED_ROLES:
            # Honest refusal — same pattern as revenue_briefing.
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
        # THE NARRATIVE IS A SNAPSHOT; THE NUMBERS ARE READ LIVE.
        #
        # `latest_review` serves the most recent stored review — normally the
        # nightly cadence run. Asked "where do we stand right now", StaffMind
        # relayed a narrative written at 04:45 that said no target existed; the
        # targets were created at 05:43. The narrative was true when written and
        # false an hour later, and nothing in the row said when it was written.
        #
        # Recomputing the whole review here is not the answer: it costs an LLM
        # narration inside a 30s tool budget and persists a new cadence row
        # every time someone asks a question. So the narrative is served DATED,
        # and the figures come from the Controller's own live metric
        # consumption — no new formula, no LLM, nothing written.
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
        except Exception:  # a live read must never take the narrative down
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
        """MVP-3 — the CRO's morning briefing, composed by Revenue
        Intelligence (leadership-gated; honest refusal for a rep)."""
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
                # cite carries the OPPORTUNITY id — see the note in _tool_deal_assessment.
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
        """MVP-4 — one active customer's operating system, composed by the
        Customer Workspace (scoped read; 404 → honest not-found row). Answers
        'What's happening with Contoso?' / 'expansion?' / 'ready for renewal?'."""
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
                # Several names are equally close. Answering about any of them
                # would be a coin toss wearing a citation.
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
        # The spelling note leads, so the model meets the substitution before
        # it meets the facts it is being asked to narrate.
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
        """MVP-4 — the executive customer briefing (leadership-gated; honest
        refusal for a rep). Composed by the Customer Workspace portfolio."""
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
        """MVP-5 — the autonomous operations memory (leadership-gated; honest
        refusal for a rep). Composed by AutonomousOpsService — never recomputed."""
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
            return []  # honest empty — no cycle has run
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
        """MVP-3 — revenue memory: the history of executive reviews + how the
        insight picture has trended (leadership-gated)."""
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
        # These are SNAPSHOTS OF THE PAST, and must read as such.
        #
        # Asked how accurate the forecast had been, StaffMind answered from these
        # rows and stated "no target was ever set in FY2026 — gap-to-plan is
        # literally undefined", then recommended escalating the missing target
        # to leadership. Four targets existed; a live forecast returned a
        # target, a gap and a coverage ratio. Every review was accurate ON THE
        # DAY IT WAS WRITTEN — the reviews pre-dated the targets — and nothing
        # in the rows said so, so their conclusions were read as the present.
        #
        # That is the worst failure this product can have: not a refusal, not a
        # thin answer, but a confident, well-sourced, false one. The fix is at
        # the DATA layer rather than in a prompt, so it holds however the prompt
        # is later rewritten: every row states its as-at date, and a standing
        # caveat names the tool that knows the present.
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
        if len(rows) == 1:  # the caveat only — no reviews matched
            rows = []
            rows.append({"cite": "revenue_memory:empty",
                         "label": "No reviews yet",
                         "detail": "No executive revenue reviews recorded yet.",
                         "non_evidence": True})
        return rows
    async def _tool_deal_assessment(
        self, s: StaffMindSession, opportunity_id: Any
    ) -> list[dict[str, Any]]:
        """Collaboration with the Deal Coach (MISSION-004): one teammate in
        front, the strategist behind. With a deal in context → its latest
        judgment (computed fresh if none exists); without → the worry ranking."""
        from src.services.deal_coach_service import DealCoachService

        coach = DealCoachService(self.session, self.actor)
        # NO DEAL NAMED MEANS THE WHOLE BOOK — never the anchored deal.
        #
        # This tool overloaded an absent id to mean BOTH "the deal we were
        # discussing" and "rank my open deals". Whichever deal a session had
        # touched first therefore captured every later portfolio question:
        # asked which deals were at risk, StaffMind assessed one deal three
        # times. The ambiguity WAS the defect, so it is removed rather than
        # papered over — name a deal to get its read, omit it for the book.
        named = self._coerce_uuid(opportunity_id)
        if named is not None:
            await self._set_anchor(s, "opportunity", named)  # safe: no fallback below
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
                # A citation's id must be the id of the record its CHIP OPENS. `assessment:`
                # routes to /deals/<id>, so it carries the OPPORTUNITY id — the same convention
                # `worry:` already follows ("the cite id IS the opportunity id"). It used to
                # carry the DealAssessment row id, which sent every click to /deals/<assessment
                # uuid> and a "Deal not found" page. There is no assessment page to open; the
                # useful jump was always the deal.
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
        """Lead-funnel snapshot — the top-of-funnel that the opportunity-centric
        tools don't cover. Counts by lifecycle status + MQL/SQL qualification,
        conversion, recency and source. Scope is role-honest: a rep gets ONLY
        their own leads ("your leads"); leadership (sales_manager+) gets every
        lead visible under Iron Rule 4 ("team scope") — the header always names
        which one was used. Empty scope → no evidence, so the honest-empty law
        fires instead of the model narrating a zero."""
        from collections import Counter
        from datetime import datetime, timedelta

        from src.services.lead_service import LeadService

        team_wide = self.actor.role in (LEADERSHIP_ROLES | {"sales_manager"})
        # include_terminal so converted / disqualified leads (soft-deleted on the
        # backend) are still counted in the funnel; tenancy/region/partner scope
        # is the service's job — the owner filter is what keeps "your leads" true.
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
        # A few concrete leads (most recent first) as citable evidence, so
        # "which leads…" questions can point at real rows.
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
        """MISSION-002's memory paying off: persisted summaries + commitments."""
        from src.models.activity_transcript import (
            ActionItem,
            Activity,
            MeetingTranscript,
        )

        # Naming a deal MOVES the anchor, so "what do we know about it" in the
        # next turn follows the user rather than the first deal they ever
        # mentioned. This is only safe because `deal_assessment` no longer
        # inherits: the portfolio question can no longer be captured by it.
        # An INHERITED deal is still declared rather than silently assumed.
        named = self._coerce_uuid(opportunity_id)
        if named is not None:
            await self._set_anchor(s, "opportunity", named)
        opp_id = named or self._anchor_uuid(s, "opportunity")
        from_anchor = named is None and opp_id is not None
        rows: list[dict[str, Any]] = (
            [self._anchored_scope_note(str(opp_id))] if from_anchor else []
        )
        if opp_id is not None:
            # Iron Rule 4 — an explicit deal anchor must be VISIBLE to the
            # asker (region + partner overlay, 404-shaped). The old org-only
            # read let any rep cite any deal's meeting summaries.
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
            # No anchor → "my recent meetings", literally: only meetings
            # anchored to deals the asker OWNS — never the whole org's.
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
        # C4 (live ladder 2026-07-27): when NO deal anchor is given these rows
        # are "your recent meetings across all your deals". They used to be
        # labelled only "Meeting <date>", so a model asked about TechCorp
        # happily presented a WGU meeting as TechCorp's. The rows now name the
        # deal they belong to and the un-anchored set says what it is — a
        # wrong-deal answer is worse than no answer.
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
        """MVP-2 — StaffMind answers from the deal's consolidated memory. Reuses
        the ONE workspace memory composer (never a parallel read)."""
        from src.services.opportunity_workspace_service import (
            OpportunityWorkspaceService,
        )

        # Naming a deal MOVES the anchor, so "what do we know about it" in the
        # next turn follows the user rather than the first deal they ever
        # mentioned. This is only safe because `deal_assessment` no longer
        # inherits: the portfolio question can no longer be captured by it.
        # An INHERITED deal is still declared rather than silently assumed.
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
        """MISSION-005: one priority brain everywhere — this tool consumes the
        Today composer (delete-duplication law); StaffMind and the Today
        workspace can never disagree about what matters."""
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
        # Exactly one match → it becomes the conversation anchor.
        #
        # Anything else CLEARS it. Leaving the previous deal anchored after an
        # ambiguous or failed search is how a question about deal B came back
        # answered about deal A — silently, and with real citations, which is
        # the worst way to be wrong. No anchor is honest; a stale one is not.
        await self._set_anchor(
            s, "opportunity", matches[0].id if len(matches) == 1 else None
        )
        return rows

    # ── The composable pair (Stage 4) ───────────────────────────────────────
    #
    # `find_records` and `summarize_records` replace a nested LLM planner that
    # chose between ten hard-coded query shapes and returned NOTHING for
    # anything outside them — a refusal the turn then reported as "there is
    # nothing to report", so a question the data could answer looked like a
    # question the data had no answer to.
    #
    # Both read through the SCOPED services. That is not a preference: Iron
    # Rule 4 uses four different anchor strategies across these entities
    # (a deal on its own region, a contact through its account, an activity via
    # a four-way coalesce, a lead by early return for restricted partners),
    # plus soft-delete and lead terminal-status visibility. Hand-written SQL
    # would have to re-derive every one of them correctly, and that is exactly
    # where a tenant leak comes from.

    #: The uuid filters whose values people type as NAMES, and the table each
    #: one names. Without this the model had an id-shaped hole and nothing that
    #: produced ids, so it could not filter by offering, region or owner at all
    #: -- and answered about everything instead, which reads exactly like an
    #: answer to the question that was asked.
    _NAME_LOOKUPS: ClassVar[dict[str, str]] = {
        "account_id": "account",
        "service_offering_id": "offering",
        "region_id": "region",
        "owner_user_id": "user",
    }

    async def _name_candidates(self, kind: str) -> list[tuple[Any, str]]:
        """(id, name) pairs a typed name may resolve against, SCOPED.

        Bounded deliberately: these are catalogues, not populations. An org's
        offerings and regions are tens; its users are hundreds. Ranking them in
        Python costs nothing and keeps the matching rules in one pure, testable
        place rather than spread across four SQL dialects of "close enough".
        """
        if kind == "offering":
            from src.models.service_offering import ServiceOffering

            rows = await self.session.execute(
                select(ServiceOffering.id, ServiceOffering.name)
                .where(ServiceOffering.org_id == self.org_id)
                .limit(500)
            )
            return [(i, n) for i, n in rows.all()]
        if kind == "region":
            # Phase 11: org-scoped, like every sibling branch here.
            #
            # The previous reasoning — "matching one the org never uses is
            # harmless, the downstream query is still scoped, so it returns
            # nothing" — was about ROW leakage and was correct about that. It
            # missed that this resolver turns a NAME into an id for an AI
            # agent: an unscoped catalogue tells the agent which territories
            # exist, which is another tenant's configuration, and it does so
            # before any downstream scoping applies.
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
        """Replace typed NAMES with the ids their filters require.

        Returns the rewritten filter object and the rows DECLARING any
        substitution, so an answer about a near match never looks like an
        answer about the name that was asked for -- the rule D31 established
        for accounts, applied to the three filters that had no lookup at all.

        Ambiguity REFUSES, by raising with the candidates named. Picking one of
        two plausible offerings would be a coin toss reported as a fact, and
        the model can act on a refusal it can read.
        """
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
                # Already an id, or the self-token the coercer resolves.
                if not token or token.lower() in q._SELF_TOKENS or _looks_like_uuid(token):
                    resolved.append(item)
                    continue
                if kind == "account":
                    # ONE account matcher (rule 12) -- dedup_check, which has a
                    # normalized column and a per-org threshold these do not.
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

    #: Metric names that mean something NARROWER than they sound.
    #:
    #: The Revenue Controller's `weighted_pipeline` covers open deals that are
    #: PROMISED and closing INSIDE the fiscal year. `summarize_records`
    #: weights every open deal. Both are right and they differ by a lot -- on
    #: one local book, $842,800 against $3,625,900 -- so an answer quoted the
    #: narrow figure as "the weighted pipeline across all 15 open deals",
    #: which is false, and contradicted its own earlier answer.
    #:
    #: Neither number was wrong. Neither said what it counted. Expanded HERE,
    #: where the model reads them, rather than in the metrics dict -- Today,
    #: the digest and Mission Control share that dict and each renders it with
    #: its own surrounding context.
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
        """The SCOPED service that answers for an entity. Every read goes
        through one of these -- Iron Rule 4 uses a different anchor strategy
        per entity, and hand-written SQL would have to re-derive each correctly."""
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
        """Say, in the row itself, which population was read.

        A count with no statement of what it counted is the shape of every
        confidently wrong answer on this register: the number is real, the
        question it answers is not the one that was asked.
        """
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
        """Declare that a result covers EVERYONE in scope, not the asker.

        A rep who owned NO leads asked "how many leads do I have"; the tool
        returned every lead in the org, and the answer presented them as
        "Your Leads - 15 of your leads" with advice on working through them.
        The rows were not wrong, they were unlabelled: nothing in the evidence
        said whose records these were, so the model supplied the wrong owner.

        Non-citable, like the anchor note it is modelled on - the model must be
        able to read the caveat and say it, never cite it as a fact.
        """
        if "owner_user_id" in filters or not count:
            return None
        return {
            # ONE literal kind for both tools rather than one built from the
            # caller's name: `tests/test_citation_parity.py` reads these out
            # of the SOURCE, and a kind assembled from a variable is invisible
            # to it -- which is exactly how a dead chip type ships unnoticed.
            # Which tool spoke is already in the label and the trace.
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
        """One record, as a citable row. The cite id IS the record's own id, so
        the chip opens what it names (D28)."""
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
            # ContactService.list returns composed DICTS, not ORM rows -- it
            # joins the account name and deal tallies the grid shows.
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
        """List the records matching a described query — one citable row each."""
        from src.services import agent_query_rules as q

        entity = str(args.get("entity") or "").strip().lower()
        spec = q.entity_spec(entity)
        # Names become ids BEFORE coercion, which stays strict: a value
        # that reaches the coercer unresolved is still refused, never
        # dropped.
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
        # A name substitution leads, so the model meets "I read 'Clud' as
        # Cloud" before any number it is about to narrate.
        rows = [*name_notes, *(self._record_row(entity, item) for item in items)]
        scope = self._filters_sentence(spec.label, filters)
        if len(rows) == len(name_notes):
            # An empty RESULT is not an empty CAPABILITY. Said plainly, with
            # the population named, so the answer can be "none match" instead
            # of the scope message a silent empty used to produce.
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
        # How many RECORDS are being shown — counted before the non-evidence
        # rows are appended, or each disclosure would make the page look one
        # record longer and could hide the truncation it exists to declare.
        shown = len(rows) - len(name_notes)
        note = self._unowned_scope_note(
            spec.label, filters, shown
        )
        if note:
            rows.append(note)
        if total > shown:
            # Declared, never silent: the true total rides alongside the page,
            # so "20" can never be mistaken for "20 in total".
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
        """Break a described population down — counted in the DATABASE, over
        every matching row, never over a capped fetch."""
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
            # Listable but not groupable. Said plainly, with the thing that DOES
            # work named -- a bare "unsupported" reads as "no such data".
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
        # Names become ids BEFORE coercion, which stays strict: a value
        # that reaches the coercer unresolved is still refused, never
        # dropped.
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
                    # A bucket that IS a record cites that record and opens it.
                    # A bucket that is a computed slice has no page to open, so
                    # it says so rather than borrowing a member's id and landing
                    # the reader on one arbitrary deal.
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
