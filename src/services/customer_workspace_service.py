"""Customer Workspace — the living customer operating system (MVP-4).

COMPOSITION ONLY (mirrors the Opportunity Workspace / Revenue Intelligence):
it assembles, for one active customer (an Account), everything the AI
organization already produced — contract status, onboarding, commitments,
timeline, memory, health, risks, expansion, renewal, recommendations — and
adds no store, no parallel logic, and no revenue re-derivation.

StaffMind/CLM boundary held: contract renewal is CLM's; StaffMind surfaces renewal /
expansion OPPORTUNITY intelligence from the opportunity contract-sync
fields + open pipeline (RD). Reuses: AccountService (scoped 404 gate),
OpportunityService (won/open/lost per account + contract sync fields),
CustomerSuccessHandoff (onboarding), ContactService/Contact (relationships),
ActivityService (activity, unioned across the account's opps),
DealCoachService (risk, never re-derived), and the pure
`customer_intelligence_rules`.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import or_, select

from src.core.exceptions import PermissionDenied
from src.services import customer_intelligence_rules as rules
from src.services import revenue_formulas
from src.services.base import LEADERSHIP_ROLES, TenantScopedService
from src.services.industry_type_resolver import industry_name

_PORTFOLIO_CAP = 50


class CustomerWorkspaceService(TenantScopedService):
    # ── single customer (rep/CSM-facing; scoped by account visibility) ─────
    async def workspace(self, account_id: uuid.UUID) -> dict[str, Any]:
        from src.services.account_service import AccountService

        account = await AccountService(self.session, self.actor).get(account_id)
        ctx = await self._gather(account)
        health = rules.compute_customer_health(ctx["signals"])
        renewal = rules.assess_renewal(
            contract_status=ctx["contract"].get("status"),
            days_to_renewal=ctx["contract"].get("days_to_renewal"),
            days_to_expiration=ctx["contract"].get("days_to_expiration"),
            open_commitments=ctx["open_commitments"],
            overdue_commitments=ctx["overdue_commitments"],
            health_band=health["band"],
        )
        expansion = rules.expansion_signals(
            open_opp_count=ctx["open_opp_count"],
            open_opp_weighted=ctx["open_opp_weighted"],
            new_stakeholders=ctx["new_stakeholders"],
            contract_status=ctx["contract"].get("status"),
        )
        nba = rules.next_best_action(health=health, renewal=renewal, expansion=expansion)
        return {
            "customer": {
                "id": str(account.id),
                "name": account.name,
                "account_status": account.account_status.value,
                "industry": await industry_name(self.session, account.industry_type_id),
            },
            "contract_status": ctx["contract"],
            "onboarding": ctx["onboarding"],
            "open_commitments": ctx["commitment_rows"],
            "health": health,
            "renewal": renewal,
            "expansion": expansion,
            "risks": ctx["risks"],
            "recommendations": {"next_best_action": nba, "risks": ctx["risks"]},
            "memory": ctx["memory"],
            "timeline": ctx["timeline"],
            "relationships": ctx["relationships"],
        }

    async def memory(self, account_id: uuid.UUID) -> dict[str, Any]:
        """The consolidated customer memory Ask StaffMind answers from — a read
        (no side effects)."""
        from src.services.account_service import AccountService

        account = await AccountService(self.session, self.actor).get(account_id)
        ctx = await self._gather(account, memory_only=True)
        return ctx["memory"]

    # ── leadership portfolio (customers needing attention / renewals / expansion) ──
    def _gate(self) -> None:
        if self.actor.role not in (LEADERSHIP_ROLES | {"sales_manager"}):
            raise PermissionDenied(
                "The customer portfolio is a leadership surface — see the "
                "individual customer or Today.",
                details={"role": self.actor.role},
            )

    async def _active_customers(self, *, owner_user_id: uuid.UUID | None = None):
        from src.models.account import Account, AccountStatus

        stmt = select(Account).where(
            Account.org_id == self.org_id,
            Account.is_deleted.is_(False),
            Account.account_status == AccountStatus.ACTIVE_CUSTOMER,
        )
        if owner_user_id is not None:
            stmt = stmt.where(Account.owner_user_id == owner_user_id)
        stmt = self.apply_region_scope(stmt, Account.region_id)
        stmt = self.apply_ownership_scope(stmt, Account.owner_user_id)
        stmt = await self.apply_restricted_partner_scope(stmt, Account.id)
        rows = (await self.session.execute(stmt.limit(_PORTFOLIO_CAP + 1))).scalars().all()
        return rows[:_PORTFOLIO_CAP], len(rows) > _PORTFOLIO_CAP

    async def portfolio(self) -> dict[str, Any]:
        """Across the active customers in scope: who needs attention, which
        renewals are in-window/at-risk, where expansion is open. Lightweight
        per-account signals (capped), not the full workspace each."""
        self._gate()
        accounts, truncated = await self._active_customers()
        return await self._scan(accounts, truncated)

    async def owner_attention(self, owner_user_id: uuid.UUID) -> dict[str, Any]:
        """The same lightweight scan, restricted to the customers a user owns —
        the self-scoped feed Today consumes (no leadership gate: the caller
        passes their own id)."""
        accounts, truncated = await self._active_customers(owner_user_id=owner_user_id)
        return await self._scan(accounts, truncated)

    async def _scan(self, accounts, truncated: bool) -> dict[str, Any]:
        """Lightweight per-account signals for the whole account set in a
        handful of batched IN(...) queries — never one-query-per-account
        (PP-C1). The accounts are already visibility-scoped by
        `_active_customers`; opps/activities/commitments inherit that scope
        through their account. Signals are computed by the same pure rules as
        the single-customer workspace, so the numbers reconcile."""
        signals_by_acct = await self._batch_signals([a.id for a in accounts])

        attention: list[dict[str, Any]] = []
        renewals: list[dict[str, Any]] = []
        expansions: list[dict[str, Any]] = []
        for acct in accounts:
            s = signals_by_acct[acct.id]
            health = rules.compute_customer_health(s["signals"])
            renewal = rules.assess_renewal(
                contract_status=s["contract"].get("status"),
                days_to_renewal=s["contract"].get("days_to_renewal"),
                days_to_expiration=s["contract"].get("days_to_expiration"),
                open_commitments=s["open_commitments"],
                overdue_commitments=s["overdue_commitments"],
                health_band=health["band"],
            )
            base = {"account_id": str(acct.id), "name": acct.name,
                    "health_band": health["band"], "health_score": health["score"],
                    "evidence_refs": [f"account:{acct.id}"]}
            if health["band"] != "healthy":
                attention.append({**base, "why": f"Health {health['band']}."})
            if renewal.get("in_window"):
                at_risk = health["band"] != "healthy" or bool(renewal.get("blockers"))
                renewals.append({**base, "days_to_renewal": renewal.get("days_to_renewal"),
                                 "at_risk": at_risk})
            if s["open_opp_count"] >= 1:
                expansions.append({**base, "open_opps": s["open_opp_count"],
                                   "weighted": s["open_opp_weighted"]})
        attention.sort(key=lambda x: x["health_score"])
        renewals.sort(key=lambda x: x["days_to_renewal"]
                      if x["days_to_renewal"] is not None else 9999)
        expansions.sort(key=lambda x: x["weighted"], reverse=True)
        return {
            "customers_needing_attention": attention,
            "renewals_in_window": renewals,
            "expansion_opportunities": expansions,
            "scanned": len(accounts),
            "truncated": truncated,
        }

    async def _batch_signals(
        self, account_ids: list[uuid.UUID]
    ) -> dict[uuid.UUID, dict[str, Any]]:
        """One batched read per relation (opps, commitments, activities,
        contacts, meeting-memory) → per-account signal dicts. Replaces the
        old ~7-queries-per-account fan-out."""
        from src.models.activity_transcript import (
            ActionItem,
            ActionItemStatus,
            Activity,
            MeetingTranscript,
        )
        from src.models.contact import Contact
        from src.models.opportunity import CloseOutcome, Opportunity

        out: dict[uuid.UUID, dict[str, Any]] = {
            aid: {"won": [], "open_opps": [], "open_commitments": 0,
                  "overdue_commitments": 0, "last_touch": None,
                  "exec_engaged": False, "meetings_with_memory": 0}
            for aid in account_ids
        }
        if not account_ids:
            return out

        # 1. Opportunities for every account (one query).
        opp_to_acct: dict[uuid.UUID, uuid.UUID] = {}
        for o in (await self.session.execute(
            select(Opportunity).where(
                Opportunity.org_id == self.org_id,
                Opportunity.account_id.in_(account_ids),
                Opportunity.is_deleted.is_(False),
            )
        )).scalars():
            opp_to_acct[o.id] = o.account_id
            bucket = out[o.account_id]
            if o.close_outcome == CloseOutcome.WON:
                bucket["won"].append(o)
            elif o.close_outcome is None:
                bucket["open_opps"].append(o)
        all_opp_ids = list(opp_to_acct.keys())

        today = date.today()
        # 2. Open commitments across all opps (one query).
        if all_opp_ids:
            for ai in (await self.session.execute(
                select(ActionItem).where(
                    ActionItem.org_id == self.org_id,
                    ActionItem.opportunity_id.in_(all_opp_ids),
                    ActionItem.status == ActionItemStatus.OPEN,
                )
            )).scalars():
                acct = opp_to_acct.get(ai.opportunity_id)
                if acct is None:
                    continue
                out[acct]["open_commitments"] += 1
                if ai.due_date and ai.due_date < today:
                    out[acct]["overdue_commitments"] += 1

        # 3. Activities — account-direct or opp-linked (one query). Only the
        #    columns the signals need; newest per account gives last_touch, and
        #    per-contact recency gives executive engagement.
        now = datetime.now(UTC)
        contact_last_touch: dict[uuid.UUID, datetime] = {}
        acct_set = set(account_ids)
        conds = [Activity.account_id.in_(account_ids)]
        if all_opp_ids:
            conds.append(Activity.opportunity_id.in_(all_opp_ids))
        for acc_id, opp_id, contact_id, occurred in (await self.session.execute(
            select(
                Activity.account_id, Activity.opportunity_id,
                Activity.contact_id, Activity.occurred_at,
            ).where(Activity.org_id == self.org_id).where(or_(*conds))
        )).all():
            acct = acc_id if acc_id in acct_set else opp_to_acct.get(opp_id)
            if acct is None or occurred is None:
                continue
            cur = out[acct]["last_touch"]
            if cur is None or occurred > cur:
                out[acct]["last_touch"] = occurred
            if contact_id is not None:
                prev = contact_last_touch.get(contact_id)
                if prev is None or occurred > prev:
                    contact_last_touch[contact_id] = occurred

        # 4. Decision-maker contacts for every account (one query) → exec engagement.
        for c in (await self.session.execute(
            select(Contact.account_id, Contact.id, Contact.is_decision_maker).where(
                Contact.org_id == self.org_id,
                Contact.account_id.in_(account_ids),
                Contact.is_deleted.is_(False),
            )
        )).all():
            acct_id, contact_id, is_dm = c
            if not is_dm or acct_id not in out:
                continue
            lt = contact_last_touch.get(contact_id)
            if lt is not None and (now - lt).days <= 30:
                out[acct_id]["exec_engaged"] = True

        # 5. Meeting summaries linked to those opps (one query) → momentum.
        if all_opp_ids:
            seen_tx: dict[uuid.UUID, set] = defaultdict(set)
            for opp_id, tx_id in (await self.session.execute(
                select(Activity.opportunity_id, MeetingTranscript.id)
                .join(MeetingTranscript, Activity.transcript_id == MeetingTranscript.id)
                .where(
                    Activity.org_id == self.org_id,
                    Activity.opportunity_id.in_(all_opp_ids),
                    MeetingTranscript.summary_json.isnot(None),
                )
            )).all():
                acct = opp_to_acct.get(opp_id)
                if acct is not None:
                    seen_tx[acct].add(tx_id)
            for acct, txs in seen_tx.items():
                out[acct]["meetings_with_memory"] = len(txs)

        # Assemble the per-account signal payloads the rules consume.
        result: dict[uuid.UUID, dict[str, Any]] = {}
        for aid in account_ids:
            b = out[aid]
            last_touch_days = (now - b["last_touch"]).days if b["last_touch"] else None
            open_weighted = float(revenue_formulas.weighted_pipeline(
                [(o.tcv_amount, o.probability_pct) for o in b["open_opps"]]
            ))
            result[aid] = {
                "contract": self._contract_status(b["won"]),
                "open_commitments": b["open_commitments"],
                "overdue_commitments": b["overdue_commitments"],
                "open_opp_count": len(b["open_opps"]),
                "open_opp_weighted": round(open_weighted, 2),
                "signals": {
                    "days_since_last_touch": last_touch_days,
                    "open_commitments": b["open_commitments"],
                    "overdue_commitments": b["overdue_commitments"],
                    "exec_engaged": b["exec_engaged"],
                    "meetings_with_memory": b["meetings_with_memory"],
                    "expansion_open_count": len(b["open_opps"]),
                },
            }
        return result

    async def briefing(self) -> dict[str, Any]:
        """The executive Customer briefing — the customer equivalent of the
        Revenue briefing (leadership)."""
        self._gate()
        p = await self.portfolio()
        agenda: list[str] = []
        if p["customers_needing_attention"]:
            agenda.append(
                f"{len(p['customers_needing_attention'])} customer(s) need attention "
                f"(most at-risk: {p['customers_needing_attention'][0]['name']})."
            )
        at_risk_renewals = [r for r in p["renewals_in_window"] if r["at_risk"]]
        if at_risk_renewals:
            agenda.append(f"{len(at_risk_renewals)} in-window renewal(s) at risk.")
        if p["expansion_opportunities"]:
            agenda.append(
                f"{len(p['expansion_opportunities'])} customer(s) with open expansion."
            )
        if not agenda:
            agenda.append("Customer base is healthy — no escalations this cycle.")
        return {
            "summary": (
                f"Scanned {p['scanned']} active customer(s): "
                f"{len(p['customers_needing_attention'])} need attention, "
                f"{len(at_risk_renewals)} renewal(s) at risk, "
                f"{len(p['expansion_opportunities'])} with open expansion."
            ),
            "customers_needing_attention": p["customers_needing_attention"],
            "renewals_in_window": p["renewals_in_window"],
            "expansion_opportunities": p["expansion_opportunities"],
            "leadership_agenda": agenda,
            "truncated": p["truncated"],
        }

    # ── the one gather (composition; reuse everything) ─────────────────────
    async def _gather(
        self, account: Any, *, memory_only: bool = False, lightweight: bool = False
    ) -> dict[str, Any]:
        from src.models.opportunity import CloseOutcome
        from src.services.opportunity_service import OpportunityService

        opps, _ = await OpportunityService(self.session, self.actor).list(
            account_id=account.id, limit=200
        )
        won = [o for o in opps if o.close_outcome == CloseOutcome.WON]
        open_opps = [o for o in opps if o.close_outcome is None]
        opp_ids = [o.id for o in opps]

        contract = self._contract_status(won)
        activities = await self._account_activities(account.id, opp_ids)
        memory = await self._memory(account, opp_ids)
        if memory_only:
            return {"memory": memory}

        commitment_rows, open_c, overdue_c = await self._commitments(opp_ids)
        relationships, exec_engaged, new_stakeholders = await self._relationships(
            account.id, activities
        )

        now = datetime.now(UTC)
        last_touch_days = None
        if activities:
            latest = max((a.occurred_at for a in activities if a.occurred_at), default=None)
            if latest:
                last_touch_days = (now - latest).days
        # Rule 5: weighted pipeline lives ONCE, in the Formula Library.
        open_weighted = float(revenue_formulas.weighted_pipeline(
            [(o.tcv_amount, o.probability_pct) for o in open_opps]
        ))

        signals = {
            "days_since_last_touch": last_touch_days,
            "open_commitments": open_c,
            "overdue_commitments": overdue_c,
            "exec_engaged": exec_engaged,
            "meetings_with_memory": len(memory.get("meetings", [])),
            "expansion_open_count": len(open_opps),
        }
        ctx: dict[str, Any] = {
            "contract": contract, "signals": signals, "memory": memory,
            "open_commitments": open_c, "overdue_commitments": overdue_c,
            "commitment_rows": commitment_rows,
            "open_opp_count": len(open_opps), "open_opp_weighted": round(open_weighted, 2),
            "new_stakeholders": new_stakeholders, "relationships": relationships,
            "onboarding": await self._onboarding(account.id, open_c, overdue_c),
        }
        if lightweight:
            return ctx
        ctx["risks"] = await self._risks(open_opps)
        ctx["timeline"] = await self._timeline(account.id, opp_ids, activities)
        return ctx

    def _contract_status(self, won: list[Any]) -> dict[str, Any]:
        primary = next((o for o in won if o.contract_id), None) or (won[0] if won else None)
        if primary is None:
            return {"status": None, "note": "No won contract yet."}
        today = date.today()
        rdate = primary.contract_renewal_date
        edate = primary.contract_expiration_date
        return {
            "status": primary.contract_status,
            "contract_id": primary.contract_id,
            "contract_number": primary.contract_number,
            "value": str(primary.contract_value) if primary.contract_value is not None else None,
            "currency": primary.contract_currency,
            "effective_date": (primary.contract_effective_date.isoformat()
                               if primary.contract_effective_date else None),
            "expiration_date": edate.isoformat() if edate else None,
            "renewal_date": rdate.isoformat() if rdate else None,
            "days_to_renewal": (rdate - today).days if rdate else None,
            "days_to_expiration": (edate - today).days if edate else None,
            "opportunity_id": str(primary.id),
        }

    async def _account_activities(
        self, account_id: uuid.UUID, opp_ids: list[uuid.UUID]
    ) -> list[Any]:
        from src.models.activity_transcript import Activity

        stmt = (
            select(Activity)
            .where(Activity.org_id == self.org_id)
            .where(self._activity_visible(account_id, opp_ids))
            .order_by(Activity.occurred_at.desc())
            .limit(200)
        )
        return list((await self.session.execute(stmt)).scalars().all())

    def _activity_visible(self, account_id: uuid.UUID, opp_ids: list[uuid.UUID]):
        from src.models.activity_transcript import Activity

        if opp_ids:
            return (Activity.account_id == account_id) | (
                Activity.opportunity_id.in_(opp_ids)
            )
        return Activity.account_id == account_id

    async def _commitments(
        self, opp_ids: list[uuid.UUID]
    ) -> tuple[list[dict[str, Any]], int, int]:
        from src.models.activity_transcript import ActionItem, ActionItemStatus

        if not opp_ids:
            return [], 0, 0
        rows = (
            await self.session.execute(
                select(ActionItem).where(
                    ActionItem.org_id == self.org_id,
                    ActionItem.opportunity_id.in_(opp_ids),
                    ActionItem.status == ActionItemStatus.OPEN,
                )
            )
        ).scalars().all()
        today = date.today()
        out = []
        overdue = 0
        for ai in rows:
            is_overdue = bool(ai.due_date and ai.due_date < today)
            if is_overdue:
                overdue += 1
            out.append({
                "id": str(ai.id), "description": ai.description[:300],
                "due_date": ai.due_date.isoformat() if ai.due_date else None,
                "overdue": is_overdue,
                "evidence_refs": [f"task:{ai.id}"],
            })
        return out, len(rows), overdue

    async def _relationships(
        self, account_id: uuid.UUID, activities: list[Any]
    ) -> tuple[list[dict[str, Any]], bool, int]:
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
                    Contact.account_id == account_id,
                    Contact.is_deleted.is_(False),
                )
            )
        ).scalars().all()
        rows = []
        exec_engaged = False
        new_stakeholders = 0
        for c in contacts:
            lt = last_touch.get(c.id)
            days = (now - lt).days if lt else None
            engaged = days is not None and days <= 30
            if c.is_decision_maker and engaged:
                exec_engaged = True
            if engaged:
                new_stakeholders += 1
            rows.append({
                "contact_id": str(c.id),
                "name": f"{c.first_name or ''} {c.last_name or ''}".strip()
                        or (c.email or "Unnamed contact"),
                "is_decision_maker": bool(c.is_decision_maker),
                "last_touch_days": days,
                "engagement": "engaged" if engaged else "cold",
            })
        return rows, exec_engaged, new_stakeholders

    async def _onboarding(
        self, account_id: uuid.UUID, open_c: int, overdue_c: int
    ) -> dict[str, Any]:
        from src.models.customer_success_handoff import CustomerSuccessHandoff

        handoff = (
            await self.session.execute(
                select(CustomerSuccessHandoff).where(
                    CustomerSuccessHandoff.org_id == self.org_id,
                    CustomerSuccessHandoff.account_id == account_id,
                )
            )
        ).scalars().first()
        return {
            "handoff_created": handoff is not None,
            "handoff_status": handoff.status.value if handoff else None,
            "handoff_summary": handoff.summary if handoff else None,
            "open_commitments": open_c,
            "overdue_commitments": overdue_c,
            "evidence_refs": [f"cs_handoff:{handoff.id}"] if handoff else [],
        }

    async def _risks(self, open_opps: list[Any]) -> list[dict[str, Any]]:
        """Reuse the Deal Coach's latest read per open opp — never re-derive."""
        from src.services.deal_coach_service import DealCoachService

        coach = DealCoachService(self.session, self.actor)
        out: list[dict[str, Any]] = []
        for o in open_opps[:10]:
            a = await coach.latest(o.id)
            if a and a.risks:
                for r in a.risks:
                    out.append({
                        "opportunity": o.name, "code": r.get("code"),
                        "severity": r.get("severity"),
                        "evidence": r.get("evidence"),
                        "action": (r.get("coaching") or {}).get("action"),
                        "evidence_refs": [f"assessment:{a.id}"],
                    })
        return out

    async def _memory(self, account: Any, opp_ids: list[uuid.UUID]) -> dict[str, Any]:
        from src.models.activity_transcript import (
            Activity,
            MeetingTranscript,
            TranscriptTag,
        )

        meetings: list[dict[str, Any]] = []
        tags: list[dict[str, Any]] = []
        if opp_ids:
            tid_subq = select(Activity.transcript_id).where(
                Activity.org_id == self.org_id,
                Activity.opportunity_id.in_(opp_ids),
                Activity.transcript_id.isnot(None),
            )
            tx_rows = (await self.session.execute(
                select(MeetingTranscript)
                .where(
                    MeetingTranscript.org_id == self.org_id,
                    MeetingTranscript.id.in_(tid_subq),
                    MeetingTranscript.summary_json.isnot(None),
                )
                .order_by(MeetingTranscript.recorded_at.desc())
            )).scalars().all()
            for t in tx_rows:
                sj = t.summary_json or {}
                meetings.append({
                    "cite": f"transcript:{t.id}",
                    "date": t.recorded_at.date().isoformat(),
                    "summary": str(sj.get("summary_markdown", ""))[:2000],
                    "key_decisions": sj.get("key_decisions"),
                })
            tag_rows = (await self.session.execute(
                select(TranscriptTag).where(
                    TranscriptTag.org_id == self.org_id,
                    TranscriptTag.entity_type == "opportunities",
                    TranscriptTag.entity_id.in_(opp_ids),
                )
            )).scalars().all()
            tags = [
                {"cite": f"tag:{tg.id}", "type": tg.tag_type.value, "content": tg.tag_content}
                for tg in tag_rows
            ]
        return {
            "meetings": meetings,
            "knowledge_tags": tags,
            "industry": await industry_name(self.session, account.industry_type_id),
            "note": (
                "Customer memory composed from the account's opportunities' "
                "meeting summaries + tags. Usage/product telemetry is not tracked."
            ),
        }

    async def _timeline(
        self, account_id: uuid.UUID, opp_ids: list[uuid.UUID], activities: list[Any]
    ) -> list[dict[str, Any]]:
        from src.models.audit_log import AuditLog

        events: list[dict[str, Any]] = []
        for a in activities:
            events.append({
                "ts": a.occurred_at.isoformat() if a.occurred_at else None,
                "kind": a.activity_type.value,
                "title": a.subject or a.activity_type.value,
                "ref": {"type": "activity", "id": str(a.id)},
                "source": "scribe" if a.extracted_by_agent else "seller",
            })
        # Contract / activation / close milestones for the account's opps.
        milestone_actions = (
            "opportunity.closed_won_hard", "account.activated_on_won",
        )
        if opp_ids:
            for r in (
                await self.session.execute(
                    select(AuditLog).where(
                        AuditLog.org_id == self.org_id,
                        AuditLog.entity_type == "opportunities",
                        AuditLog.entity_id.in_(opp_ids),
                        AuditLog.action.in_(milestone_actions),
                    )
                )
            ).scalars():
                events.append({
                    "ts": r.created_at.isoformat() if r.created_at else None,
                    "kind": "milestone", "title": r.action,
                    "ref": {"type": "audit_log", "id": str(r.id)},
                    "source": "platform",
                })
        # Documents attached to this account — ONE event per document (upload).
        # First-class objects that only PROJECT a timeline event; no
        # double-render (document audit rows use entity_type="documents").
        from src.models.document import Document, DocumentStatus

        for d in (
            await self.session.execute(
                select(Document).where(
                    Document.org_id == self.org_id,
                    Document.entity_type == "account",
                    Document.entity_id == account_id,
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
        # News on the account's company — the Researcher's items, read through
        # their owner (nothing while research is off).
        from src.services.research_service import ResearchService

        events += await ResearchService(self.session, self.actor).account_news_timeline(
            account_id
        )

        events = [e for e in events if e["ts"]]
        events.sort(key=lambda e: e["ts"], reverse=True)
        return events
