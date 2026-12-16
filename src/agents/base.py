"""Agent base class — Iron Rule 4 (tenancy) + Iron Rule 5 (HITL) + Iron Rule 8.

Every concrete agent extends `AgentBase` and implements `_run`. The base
handles:

  * Constructing the LLM client via the factory (D-11 abstraction).
  * Persisting an `agent_decisions` row with provider, model, cost,
    confidence, rationale, latency, input_summary, output.
  * Setting `hitl_status` to PENDING when the output is customer-visible
    or financially-material, NOT_REQUIRED otherwise.
  * Writing an audit log entry.
  * Translating LLM DegradedMode into a friendly agent-level error.

Spec: §06.20 agent-acceptance-gates, Iron Rule 5.
"""

from __future__ import annotations

import json
import re
import time
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, Generic, TypeVar

from src.core.exceptions import DegradedMode
from src.core.logging import get_logger
from src.integrations.llm import LLMClient, LLMResponse, get_llm_client
from src.models.agent_decision import AgentDecision, HitlStatus
from src.services.base import TenantScopedService

log = get_logger(__name__)

T = TypeVar("T")


# ─── LLM JSON extraction helper ───────────────────────────────────────────
# Used by every agent that asks the LLM for a JSON object back. The old
# pattern `json.loads(content) if content.startswith("{") else {}` silently
# fell through to `{}` whenever the LLM wrapped its response in a markdown
# fence (```json ... ```) or prepended a sentence — making agents look
# broken even though the LLM call returned 200. This helper handles those
# common formats so every agent gets the same resilient parsing.

_CODE_FENCE_RE = re.compile(r"```(?:json)?\s*(.+?)\s*```", re.DOTALL | re.IGNORECASE)
# Half-open fence — handles truncated responses where the closing ``` was
# cut off by max_tokens. Greedy: takes everything from the opening fence
# to end-of-string so brace-balancing (path 3) gets the largest possible
# candidate window.
_OPEN_FENCE_RE = re.compile(r"```(?:json)?\s*(.+)$", re.DOTALL | re.IGNORECASE)


#: What may legitimately follow a string's CLOSING quote in JSON.
_AFTER_CLOSING_QUOTE = frozenset(",:}]")


def _escape_stray_quotes(text: str) -> str:
    """Escape double quotes that sit INSIDE a string value.

    A model told to copy a sentence word for word copies its quote marks too —
    `… revenue cycle management ("RCM") company …` — without escaping them, and
    one such quote makes the whole reply unreadable (company research on
    MedTek, 2026-12-02). Inside a string, a `"` is taken as the closing quote
    only when the next non-space character could follow a string (`, : } ]`)
    or the text ends; any other `"` is the page's own quote mark and is
    escaped. A quote mark immediately followed by a comma is still read as a
    close — this repairs the common case, it does not pretend to repair all.
    Only ever called after normal parsing has failed.
    """
    out: list[str] = []
    in_string = False
    escaped = False
    n = len(text)
    for i, ch in enumerate(text):
        if not in_string:
            out.append(ch)
            if ch == '"':
                in_string = True
            continue
        if escaped:
            out.append(ch)
            escaped = False
            continue
        if ch == "\\":
            out.append(ch)
            escaped = True
            continue
        if ch == '"':
            j = i + 1
            while j < n and text[j] in " \t\r\n":
                j += 1
            if j >= n or text[j] in _AFTER_CLOSING_QUOTE:
                out.append(ch)
                in_string = False
            else:
                out.append('\\"')
            continue
        out.append(ch)
    return "".join(out)


def extract_json_object(raw: str) -> dict[str, Any]:
    """Pull a JSON object out of an LLM response.

    Strategy, in order:
      1. Direct json.loads on the trimmed string.
      2. Strip a fenced code block (```json ... ``` or ``` ... ```) and
         parse its inner content.
      3. Substring from the first `{` to the matching last `}`.
      4. That substring with stray quote marks inside string values escaped
         (`_escape_stray_quotes` — a word-for-word quote copied unescaped).
    Returns `{}` if none of the strategies recover a JSON object — and
    logs a warning with a head of the response so agents that consistently
    fail to parse can be diagnosed without re-running.
    """
    if not isinstance(raw, str):
        return {}
    text = raw.strip()
    if text.startswith("{"):
        try:
            obj = json.loads(text)
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            pass
    fence_match = _CODE_FENCE_RE.search(text)
    if fence_match:
        inner = fence_match.group(1).strip()
        try:
            obj = json.loads(inner)
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            pass
    # If only an opening fence is present (response truncated by max_tokens),
    # strip the fence and let path 3 try the brace-substring approach on
    # what's left.
    search_text = text
    open_fence = _OPEN_FENCE_RE.search(text)
    if open_fence and not fence_match:
        search_text = open_fence.group(1)
    first = search_text.find("{")
    last = search_text.rfind("}")
    if first != -1 and last > first:
        candidate = search_text[first : last + 1]
        try:
            obj = json.loads(candidate)
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            pass
        # 4. Last resort: repair stray quote marks inside string values.
        repaired = _escape_stray_quotes(candidate)
        if repaired != candidate:
            try:
                obj = json.loads(repaired, strict=False)
                if isinstance(obj, dict):
                    log.info("agent.json_extract_repaired", length=len(text))
                    return obj
            except json.JSONDecodeError:
                pass
    log.warning(
        "agent.json_extract_failed",
        head=text[:300],
        tail=text[-200:] if len(text) > 200 else "",
        length=len(text),
    )
    return {}


@dataclass(frozen=True, slots=True)
class AgentResult(Generic[T]):
    """What every agent returns. `output` is the structured payload
    (per-agent type); `decision_id` is the `agent_decisions` row, which
    callers consult for HITL state."""

    output: T
    decision_id: uuid.UUID
    hitl_required: bool
    confidence: float
    rationale: str | None


class AgentBase(TenantScopedService, ABC):
    """Generic agent scaffolding. Subclasses set `agent_id` + `version`
    + override `_run`."""

    agent_id: str = "abstract"
    version: str = "0.0.0"
    #: When `True`, every run writes hitl_status=PENDING so the UI surfaces
    #: an accept/override gate before consumers use the output.
    requires_hitl: bool = True
    #: Informational agents produce provenance-only output (a narrative, a
    #: nudge) that nothing ever APPLIES or executes. Their runs never require
    #: HITL — not even under the BETA gate — because a pending row nobody can
    #: meaningfully approve is queue noise, not governance (the AGT-07 flood:
    #: a stuck deal minted a new un-actionable "pending approval" every day).
    informational: bool = False

    def __init__(self, session, actor, *, llm: LLMClient | None = None):
        super().__init__(session, actor)
        # The platform client is resolved eagerly so an agent is usable the
        # moment it is constructed. If the ORG has its own configuration
        # (ADR-010 Phase 2) `run()` swaps this for an org-scoped client before
        # `_run` executes — see `_apply_org_llm_config`. An explicitly injected
        # client (tests, callers that pin a provider) always wins.
        self._llm = llm or get_llm_client()
        self._llm_pinned = llm is not None

    async def model_name(self) -> str | None:
        """The model this agent will use for THIS org, or None to accept the
        adapter's own default. Agents that pass an explicit `model=` to the
        client should call this so the org's routing is honoured."""
        from src.services.llm_resolver import resolve_model_for

        return await resolve_model_for(self.session, self.actor, self.agent_id)

    async def _apply_org_llm_config(self) -> None:
        """Swap in the org's configured provider/model, when it has one.

        Never raises: a bad configuration must degrade to the platform
        default, not break every agent in the org.
        """
        if self._llm_pinned:
            return
        from src.services.llm_resolver import resolve_llm_client

        try:
            self._llm = await resolve_llm_client(
                self.session, self.actor, self.agent_id
            )
        except Exception as exc:
            log.warning("agent.org_llm_resolve_failed",
                        agent_id=self.agent_id, error=str(exc))

    async def run(self, **kwargs: Any) -> AgentResult:
        """Public entrypoint. Wraps `_run`, enforces enablement + the
        budget ceiling, persists the decision."""
        # Phase 3 P3-Set: enablement check. AgentBuilder may have disabled
        # this agent for the org; refuse before LLM call.
        from src.core.exceptions import AgentDisabled
        from src.services.agent_settings_service import AgentSettingsService
        settings = AgentSettingsService(self.session, self.actor)
        effective = await settings.effective(self.agent_id)
        if not effective.enabled:
            raise AgentDisabled(
                f"Agent {self.agent_id} is disabled for this org.",
                details={
                    "agent_id": self.agent_id,
                    "spec_doc": effective.spec.spec_doc,
                },
            )
        # Apply per-org HITL policy: if gate_state=BETA, force HITL even
        # when the class default is False (acceptance-gate §06.20).
        # RA4-H2: store the BETA-flag separately so per-_run intent
        # toggles cannot defeat the gate.
        # Informational agents are exempt: their output is never applied, so
        # a forced-pending row would be an approval nobody can act on.
        from src.models.agent_setting import AgentGateState
        beta_forces_hitl = (
            effective.gate_state == AgentGateState.BETA and not self.informational
        )
        if beta_forces_hitl:
            self.requires_hitl = True
        if self.informational:
            self.requires_hitl = False

        # Phase 2a follow-up F1: cost ceiling. Refuse to call the LLM if
        # the org has spent its AI budget. BudgetExceeded surfaces as
        # HTTP 402 to the caller.
        from src.services.agent_budget_service import AgentBudgetService
        budget = AgentBudgetService(self.session, self.actor)
        await budget.check_can_spend()  # pre-flight

        # ADR-010 Phase 2 — honour the org's own provider/model choice. Done
        # here (not in __init__) because the lookup is async, and after the
        # budget gate so a disabled//over-budget org never triggers it.
        await self._apply_org_llm_config()

        t0 = time.perf_counter()
        try:
            llm_resp, output = await self._run(**kwargs)
        except DegradedMode:
            raise
        except Exception as exc:  # — agents convert all to DM
            raise DegradedMode(
                f"Agent {self.agent_id} failed: {exc}",
                details={"agent_id": self.agent_id, "version": self.version},
            ) from exc

        # RA4-H2 closure: re-assert the BETA-forces-HITL invariant after
        # `_run`. Some agents toggle `requires_hitl` inside `_run` based on the
        # parsed intent. Per §06.20, when the agent's gate_state is BETA, every
        # output MUST require HITL regardless of per-intent classification.
        if beta_forces_hitl:
            self.requires_hitl = True
        if self.informational:  # provenance-only — never a pending gate
            self.requires_hitl = False

        # Post-flight: charge the actual cost.
        await budget.charge(cost_usd=llm_resp.cost_usd, agent_id=self.agent_id)

        latency_ms = int((time.perf_counter() - t0) * 1000)
        hitl = HitlStatus.PENDING if self.requires_hitl else HitlStatus.NOT_REQUIRED
        decision = AgentDecision(
            org_id=self.org_id,
            agent_id=self.agent_id,
            agent_version=self.version,
            triggered_by=self.actor.role,
            input_summary=self._summarise_input(kwargs)[:1000],
            output=output if isinstance(output, dict) else {"value": output},
            confidence=llm_resp.confidence,
            rationale=llm_resp.rationale,
            latency_ms=latency_ms,
            llm_provider=llm_resp.provider,
            llm_cost_usd=llm_resp.cost_usd,
            hitl_status=hitl,
            linked_entity_type=kwargs.get("linked_entity_type"),
            linked_entity_id=kwargs.get("linked_entity_id"),
        )
        self.session.add(decision)
        await self.session.flush()
        await self.write_audit(
            action=f"agent.{self.agent_id}.ran",
            entity_type="agent_decisions",
            entity_id=decision.id,
            context={
                "version": self.version,
                "provider": llm_resp.provider,
                "model": llm_resp.model,
                "confidence": llm_resp.confidence,
                "hitl": hitl.value,
                "input_tokens": llm_resp.input_tokens,
                "output_tokens": llm_resp.output_tokens,
                "cost_usd": str(llm_resp.cost_usd),
            },
        )
        return AgentResult(
            output=output,
            decision_id=decision.id,
            hitl_required=self.requires_hitl,
            confidence=llm_resp.confidence,
            rationale=llm_resp.rationale,
        )

    @abstractmethod
    async def _run(self, **kwargs: Any) -> tuple[LLMResponse, Any]:
        """Concrete agents return (llm_response, structured_output)."""

    #: Argument names that identify WHAT a run was about, most specific first.
    #: Used to build a readable summary without a database lookup.
    _SUBJECT_KEYS: tuple[tuple[str, str], ...] = (
        ("lead_id", "lead"),
        ("opportunity_id", "opportunity"),
        ("account_id", "account"),
        ("contact_id", "contact"),
        ("transcript_id", "transcript"),
        ("quote_id", "proposal"),
        ("linked_entity_id", "record"),
    )

    def _summarise_input(self, kwargs: dict[str, Any]) -> str:
        """A short HUMAN phrase describing what this run was about.

        This string is DISPLAYED — it is the "What ran" column on Agent Ops and a
        column in the activity export. It used to be `json.dumps(kwargs)`, which
        put raw payloads on screen: rows read
        `{"lead_id": "c1528c1d-…", "linked_entity_id": "c1528c1d-…"}`, twice the
        same UUID and nothing a reader could use. No subclass overrode it, so
        that was every agent that goes through this base class.

        Deliberately does NOT look the record's name up. That would be a DB read
        per decision write inside the agent hot path, and would put knowledge of
        every entity type into the base class. The subject TYPE plus a short id
        is honest and cheap; the row already names the agent beside it.
        """
        for key, label in self._SUBJECT_KEYS:
            raw = kwargs.get(key)
            if raw:
                return f"{label} {str(raw)[:8]}"
        entity = kwargs.get("linked_entity_type")
        if entity:
            return str(entity).replace("_", " ")
        # Honest absence rather than an empty-looking cell or a stray "{}".
        return "no input recorded"
