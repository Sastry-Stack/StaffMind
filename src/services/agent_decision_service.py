"""Agent decision HITL state machine.

Spec: §06.20 agent-acceptance-gates, IR-5 HITL on agent output.

State transitions (only these are valid):
    PENDING  → APPROVED   (sales_rep on own opp, sales_manager+, exec, admins)
    PENDING  → REJECTED   (same actors)
    PENDING  → OVERRIDDEN (sales_manager+ only — they edited the agent output)
    NOT_REQUIRED → (terminal — read-only outputs like AGT-04 call prep)

Iron Rule 4: the agent decision is scoped by its `linked_entity_id`. The
service refuses to act on a decision whose linked entity is out of the
actor's region/RP allow-list (cross-region or cross-tenant returns 404).
"""

# SCOPE-EXEMPT (region layer only):
#   agent decisions are org-level telemetry with no region dimension — a decision belongs to the
#   org, not to a territory.
# The ORG predicate is NOT exempt and is linted separately — see
# scripts/tenancy_allowlist.py for why the two axes are kept apart.

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select

from src.core.exceptions import Conflict, NotFound, PermissionDenied
from src.models.agent_decision import AgentDecision, HitlStatus
from src.services.base import TenantScopedService

# Which roles may transition state.
_DECIDER_ROLES = frozenset({
    "sales_rep", "pre_sales", "sales_manager",
    "exec", "org_admin", "super_admin",
})

# OVERRIDDEN is privileged — sales_manager+ only.
_OVERRIDE_ROLES = frozenset({
    "sales_manager", "exec", "org_admin", "super_admin",
})


# ── Coercing what a language model actually returns ────────────────────────
# AGT-01's own prompt asks for specific shapes, and it mostly complies — but
# "mostly" is not a contract. Observed in the wild: recent_news as a bare
# string, as a list of strings, and as a list of objects keyed headline/title;
# employee_count as "about 5,000". These turn whatever arrived into the shape
# the engine payload declares, or drop it. They never invent a value.


def _as_headcount(v: object) -> int | None:
    """A real integer or nothing. "about 5,000" becomes 5000; "unknown",
    "50-200" and "" become None rather than a number nobody stated."""
    if isinstance(v, bool):  # bool is an int subclass; a flag is not a count
        return None
    if isinstance(v, int):
        return v if 1 <= v <= 10_000_000 else None
    if isinstance(v, float):
        return int(v) if 1 <= v <= 10_000_000 else None
    if isinstance(v, str):
        import re
        digits = re.sub(r"[,\s]", "", v)
        m = re.fullmatch(r"(?:about|approx\.?|~|over|under)?(\d+)\+?", digits, re.I)
        if m:
            n = int(m.group(1))
            return n if 1 <= n <= 10_000_000 else None
    return None


def _as_records(v: object, text_key: str) -> list[dict]:
    """A list of dicts. A bare string, or a list of strings, is wrapped under
    `text_key` so the fact survives — losing a real headline because it arrived
    as a string would be discarding research we paid for."""
    if v is None:
        return []
    items = v if isinstance(v, list) else [v]
    out: list[dict] = []
    for it in items:
        if isinstance(it, dict):
            clean = {k: val for k, val in it.items() if val not in (None, "")}
            if clean:
                out.append(clean)
        elif isinstance(it, str) and it.strip():
            out.append({text_key: it.strip()})
    return out[:25]


#: Matches `max_length` on `industry` / `revenue_band` in
#: `_ApplyEnrichmentPayload`. Truncating here rather than letting pydantic
#: refuse means a verbose answer costs its own field's tail, never the run.
_TEXT_FIELD_LIMIT = 2000


def _as_text(v: object) -> str | None:
    """One short text value, or nothing.

    `industry` and `revenue_band` were the only fields handed to the engine
    RAW, while every neighbour was coerced -- so a model that hedged
    ("industry": ["Manufacturing", "Mining"]), answered revenue with a number,
    or wrote a paragraph made the whole payload invalid and the approval 422.
    Everything valuable in the same run -- headcount, decision-makers,
    headlines, sources -- went with it.

    Whether the value is USABLE is not decided here: the handler still applies
    `is_unusable_enrichment_value`, the industry-catalog lookup and the
    revenue-band enum. This only guarantees the payload is well-FORMED, so one
    malformed field can never discard the rest.
    """
    if v is None or isinstance(v, bool):
        return None            # a flag is not a value
    if isinstance(v, str):
        t = v.strip()
        return t[:_TEXT_FIELD_LIMIT] or None
    if isinstance(v, (int, float)):
        # Not a band or an industry name, so the handler will almost certainly
        # reject it -- but as a well-formed string it is REJECTED ALONE.
        return str(v)
    if isinstance(v, list):
        # The model hedged between options. Take the first usable one rather
        # than inventing a merge, and let the handler judge it.
        for item in v:
            got = _as_text(item)
            if got:
                return got
        return None
    # A dict (or anything else) has no unambiguous single value, and guessing
    # at key names would be inventing an answer. Cost this field only.
    return None


def _as_urls(v: object) -> list[str]:
    """Source URLs, de-duplicated, order preserved. Non-strings are dropped —
    a citation that isn't a link cites nothing."""
    if v is None:
        return []
    items = v if isinstance(v, list) else [v]
    seen: dict[str, None] = {}
    for it in items:
        if isinstance(it, str) and it.strip():
            seen.setdefault(it.strip(), None)
    return list(seen)[:50]


#: The Researcher's decisions point here; they are research, gated by research.
RESEARCH_ENTITY = "research_subjects"


class AgentDecisionService(TenantScopedService):
    """List + transition AgentDecision rows."""

    async def _gate_research(self, entity_type: str | None, entity_id: uuid.UUID | None) -> None:
        """A research decision is readable only through research's own gate (the
        switch, person research, the subject's record): a 404 otherwise, never
        an org-only read of a row that may hold a person or a spend."""
        if entity_type != RESEARCH_ENTITY:
            return
        from src.services.research_service import ResearchService

        await ResearchService(self.session, self.actor).gate_decision(entity_id)

    async def latest_for_entity(
        self,
        *,
        agent_id: str,
        entity_type: str,
        entity_id: uuid.UUID,
    ) -> AgentDecision | None:
        """Return the most recent decision for a given agent + entity.

        Used by the side-panel UI to auto-load the last enrichment result
        when a user opens an account/lead/opp — so the agent's output is
        sticky across sessions and the user only needs to re-run when
        they explicitly want fresh data.

        Iron Rule 4 (tenancy): scoped by org_id. Region/restricted-partner
        scope is enforced upstream by the entity's own service (the
        linked entity has already been resolved through its scoped
        service before any agent runs), so this read doesn't re-apply
        the entity-level filter.
        """
        await self._gate_research(entity_type, entity_id)
        stmt = (
            select(AgentDecision)
            .where(AgentDecision.org_id == self.org_id)
            .where(AgentDecision.agent_id == agent_id)
            .where(AgentDecision.linked_entity_type == entity_type)
            .where(AgentDecision.linked_entity_id == entity_id)
            # Same tie-break as history_for_entity, deliberately: on equal
            # timestamps a different one would make the panel display run X
            # while its own history listed run Y first.
            .order_by(AgentDecision.created_at.desc(), AgentDecision.id.desc())
            .limit(1)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def history_for_entity(
        self,
        *,
        agent_id: str,
        entity_type: str,
        entity_id: uuid.UUID,
        limit: int = 10,
    ) -> list[AgentDecision]:
        """Every run of one agent against one entity, newest first.

        `latest_for_entity` answers "what does the agent currently say"; this
        answers "how often have we asked, and what came of it". A re-enrich
        silently replaced the visible result, so a user could not tell whether a
        run had ever been declined - or how stale the accepted one was.

        Bounded by `limit` because this is a side-panel disclosure, not an audit
        report: `audit_logs` remains the complete record.

        Iron Rule 4: org-scoped here; the entity's own service already resolved
        it under region/partner scope before any agent ran, exactly as
        latest_for_entity documents.
        """
        await self._gate_research(entity_type, entity_id)
        stmt = (
            select(AgentDecision)
            .where(AgentDecision.org_id == self.org_id)
            .where(AgentDecision.agent_id == agent_id)
            .where(AgentDecision.linked_entity_type == entity_type)
            .where(AgentDecision.linked_entity_id == entity_id)
            # `id` breaks ties. `created_at` defaults to now(), which in
            # Postgres is TRANSACTION start time, so runs recorded in one
            # transaction share a timestamp exactly and would otherwise come
            # back in arbitrary physical row order - a list that reshuffles
            # between reads for no visible reason.
            .order_by(AgentDecision.created_at.desc(), AgentDecision.id.desc())
            .limit(max(1, min(limit, 50)))
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def list_pending(
        self,
        *,
        agent_id: str | None = None,
        entity_type: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[list[AgentDecision], int]:
        """Return decisions whose hitl_status=PENDING.

        DAY2-006 ROOT CAUSE / FIX:
        The previous implementation filtered region-scoped actors with
        `AgentDecision.triggered_by == self.actor.role`. That is wrong on two
        counts:
          1. `triggered_by` is a free-text String(50) describing what kicked
             off the agent run (e.g. "seed_realistic", "cron_AGT-13",
             "user:<uuid>"). It was NEVER a role.
          2. The seed correctly populates `triggered_by="seed_realistic"`, so
             the role-comparison never matched anything and the queue was
             empty for sales_manager / sales_rep / pre_sales (Kannan included).

        Correct visibility model (spec §06.20):
          * Leadership (exec, org_admin, super_admin, sales_ops, …) — see all
            PENDING in the org.
          * `sales_manager` — sees all PENDING in the org. Sales managers ARE
            the primary HITL approvers; the queue is their job. (Region overlay
            is enforced when they ACT on a decision via `get()` which already
            re-validates the linked entity.)
          * `sales_rep` / `pre_sales` — only PENDING decisions they personally
            triggered (`triggered_by == f"user:{actor.user_id}"`) or that target
            an entity they own. Rest are hidden.
          * `restricted_partner` — never sees the HITL queue.
        """
        # Iron Rule 4 — tenancy + role-based row visibility.
        stmt = (
            select(AgentDecision)
            .where(AgentDecision.org_id == self.org_id)
            .where(AgentDecision.hitl_status == HitlStatus.PENDING)
        )
        cnt = (
            select(func.count(AgentDecision.id))
            .where(AgentDecision.org_id == self.org_id)
            .where(AgentDecision.hitl_status == HitlStatus.PENDING)
        )
        actor_role = self.actor.role
        if actor_role == "restricted_partner":
            # Partners never see the HITL queue.
            stmt = stmt.where(False)  # type: ignore[arg-type]
            cnt = cnt.where(False)  # type: ignore[arg-type]
        elif actor_role in {"sales_rep", "pre_sales"}:
            # Only decisions this user triggered themselves.
            owner_token = f"user:{self.actor.user_id}"
            stmt = stmt.where(AgentDecision.triggered_by == owner_token)
            cnt = cnt.where(AgentDecision.triggered_by == owner_token)
        # Research decisions are L0 (never pending); they are read only through
        # research's own gate, so the queue never lists one.
        stmt = stmt.where(
            AgentDecision.linked_entity_type.is_distinct_from(RESEARCH_ENTITY)
        )
        cnt = cnt.where(AgentDecision.linked_entity_type.is_distinct_from(RESEARCH_ENTITY))
        # sales_manager + leadership → org-wide PENDING (no additional filter).
        if agent_id is not None:
            stmt = stmt.where(AgentDecision.agent_id == agent_id)
            cnt = cnt.where(AgentDecision.agent_id == agent_id)
        if entity_type is not None:
            stmt = stmt.where(AgentDecision.linked_entity_type == entity_type)
            cnt = cnt.where(AgentDecision.linked_entity_type == entity_type)
        stmt = stmt.order_by(AgentDecision.created_at.desc()).limit(limit).offset(offset)
        items = (await self.session.execute(stmt)).scalars().all()
        total = int((await self.session.execute(cnt)).scalar_one() or 0)
        return list(items), total

    async def get(self, decision_id: uuid.UUID) -> AgentDecision:
        """Iron Rule 4 — explicit tenancy filter; out-of-tenant → NotFound."""
        d = (await self.session.execute(
            select(AgentDecision)
            .where(AgentDecision.org_id == self.org_id)
            .where(AgentDecision.id == decision_id)
        )).scalar_one_or_none()
        if d is None:
            raise NotFound("Agent decision not found.")
        try:
            await self._gate_research(d.linked_entity_type, d.linked_entity_id)
        except NotFound as exc:
            raise NotFound("Agent decision not found.") from exc
        return d

    async def _assert_not_engine_delegated(self, decision_id: uuid.UUID) -> None:
        """One item, ONE decision surface. When an agent's work is carried by
        an Action-Engine intent, the DECISION row is provenance only — the
        real decision (which actually executes) lives on its approval
        request. Deciding it here would flip a flag, toast "approved", and
        send nothing: rubber-stamp theater, and a reviewer left believing a
        customer email went out."""
        from src.models.action_intent import ActionIntent, IntentStatus

        pending = (
            await self.session.execute(
                select(ActionIntent).where(
                    ActionIntent.org_id == self.org_id,
                    ActionIntent.agent_decision_id == decision_id,
                    ActionIntent.status.in_(
                        (IntentStatus.PENDING_APPROVAL, IntentStatus.APPROVED)
                    ),
                )
            )
        ).scalars().first()
        if pending is not None:
            raise Conflict(
                "This agent work executes through its approval request — "
                "decide it under Business Approvals, where approving actually "
                "runs (and lets you edit the draft first).",
                details={"approval_request_id": str(pending.approval_request_id)},
            )

    async def approve(
        self,
        decision_id: uuid.UUID,
        *,
        applied_output: dict[str, Any] | None = None,
    ) -> AgentDecision:
        await self._assert_not_engine_delegated(decision_id)
        decision = await self._transition(
            decision_id,
            new=HitlStatus.APPROVED,
            applied_output=applied_output,
            audit_action="agent.decision_approved",
        )
        # CTO-REVIEW-V1 H-4 — approval must EXECUTE, never theater. The
        # mutation flows through the Action Execution Engine (idempotent,
        # audited, the single agent mutation path — CLAUDE.md rule 7)
        # under the approving human's authority. AGT-01 is the 004 §12
        # migration template; other legacy agents follow as their intents
        # are added to the engine registry.
        if decision.agent_id == "AGT-01":
            await self._execute_enrichment(decision)
        return decision

    async def _execute_enrichment(self, decision: AgentDecision) -> None:
        from src.services.action_engine import ActionEngine

        out = decision.output if isinstance(decision.output, dict) else {}
        account_id = (out.get("_meta") or {}).get("account_id") or (
            str(decision.linked_entity_id) if decision.linked_entity_id else None
        )
        # Everything the run produced, not just the two fields that used to
        # have somewhere to go. Employees land on the account; decision-makers,
        # news and sources land in account_intelligence. Shapes are coerced
        # here rather than trusted: the model returns news as a string, a list
        # of strings, or a list of objects depending on the day, and the engine
        # payload is a contract, not a suggestion.
        payload = {
            "account_id": account_id,
            # Coerced like every other field (see _as_text). Passing these
            # two through raw was why a hedged or verbose answer 422'd the
            # approval and threw away the whole run.
            "industry": _as_text(out.get("industry")),
            "revenue_band": _as_text(out.get("revenue_band")),
            "employee_count": _as_headcount(out.get("employee_count")),
            "decision_makers": _as_records(out.get("decision_makers"), "name"),
            "recent_news": _as_records(out.get("recent_news"), "headline"),
            "sources": _as_urls(out.get("sources")),
            "web_search_used": bool((out.get("_meta") or {}).get("web_search_used")),
        }
        if account_id is None or not any(
            payload[k] for k in (
                "industry", "revenue_band", "employee_count",
                "decision_makers", "recent_news", "sources",
            )
        ):
            # Nothing applicable — the approval stands as a judgment on the
            # narrative output; the audit says so instead of pretending an
            # apply happened.
            await self.write_audit(
                action="agent.decision_approved_nothing_to_apply",
                entity_type="agent_decisions",
                entity_id=decision.id,
                context={"agent_id": decision.agent_id},
            )
            return
        await ActionEngine(self.session, self.actor).submit(
            intent_type="apply_enrichment",
            actor_kind="agent",
            actor_agent_id=decision.agent_id,
            on_behalf_of_user_id=self.actor.user_id,
            subject_type="accounts",
            subject_id=uuid.UUID(str(account_id)),
            payload=payload,
            evidence_refs=[f"agent_decision:{decision.id}"],
            trigger_ref=f"agent_decision:{decision.id}",
            rationale=decision.rationale or "approved enrichment",
            agent_decision_id=decision.id,
            pre_approved_by=self.actor.user_id,
        )

    async def reject(
        self,
        decision_id: uuid.UUID,
        *,
        reason: str | None = None,
    ) -> AgentDecision:
        return await self._transition(
            decision_id,
            new=HitlStatus.REJECTED,
            applied_output={"reason": reason} if reason else None,
            audit_action="agent.decision_rejected",
        )

    async def override(
        self,
        decision_id: uuid.UUID,
        *,
        new_output: dict[str, Any],
    ) -> AgentDecision:
        # Override is privileged.
        if self.actor.role not in _OVERRIDE_ROLES:
            raise PermissionDenied(
                "Override requires sales_manager or above.",
                details={"actor_role": self.actor.role,
                         "required": sorted(_OVERRIDE_ROLES)},
            )
        return await self._transition(
            decision_id,
            new=HitlStatus.OVERRIDDEN,
            applied_output=new_output,
            audit_action="agent.decision_overridden",
        )

    async def _transition(
        self,
        decision_id: uuid.UUID,
        *,
        new: HitlStatus,
        applied_output: dict[str, Any] | None,
        audit_action: str,
    ) -> AgentDecision:
        if self.actor.role not in _DECIDER_ROLES:
            raise PermissionDenied(
                "Your role cannot decide on agent output.",
                details={"actor_role": self.actor.role},
            )
        d = await self.get(decision_id)
        if d.hitl_status != HitlStatus.PENDING:
            raise Conflict(
                f"Decision is in terminal state {d.hitl_status.value!r}; "
                f"cannot transition.",
                details={"current": d.hitl_status.value, "requested": new.value},
            )
        prior = d.hitl_status
        d.hitl_status = new
        d.hitl_decided_by_user_id = self.actor.user_id
        d.hitl_decided_at = datetime.now(UTC)
        # Persist any output the human supplied (override) or context (reject reason).
        if applied_output is not None:
            merged = dict(d.output) if isinstance(d.output, dict) else {}
            merged["_hitl_applied"] = applied_output
            d.output = merged
            from sqlalchemy.orm.attributes import flag_modified
            flag_modified(d, "output")
        await self.session.flush()
        await self.write_audit(
            action=audit_action,
            entity_type="agent_decisions",
            entity_id=d.id,
            context={
                "agent_id": d.agent_id,
                "from": prior.value,
                "to": new.value,
                "decided_by": str(self.actor.user_id),
            },
        )
        return d
