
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


_CODE_FENCE_RE = re.compile(r"```(?:json)?\s*(.+?)\s*```", re.DOTALL | re.IGNORECASE)
_OPEN_FENCE_RE = re.compile(r"```(?:json)?\s*(.+)$", re.DOTALL | re.IGNORECASE)


_AFTER_CLOSING_QUOTE = frozenset(",:}]")


def _escape_stray_quotes(text: str) -> str:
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

    output: T
    decision_id: uuid.UUID
    hitl_required: bool
    confidence: float
    rationale: str | None


class AgentBase(TenantScopedService, ABC):

    agent_id: str = "abstract"
    version: str = "0.0.0"
    requires_hitl: bool = True
    informational: bool = False

    def __init__(self, session, actor, *, llm: LLMClient | None = None):
        super().__init__(session, actor)
        self._llm = llm or get_llm_client()
        self._llm_pinned = llm is not None

    async def model_name(self) -> str | None:
        from src.services.llm_resolver import resolve_model_for

        return await resolve_model_for(self.session, self.actor, self.agent_id)

    async def _apply_org_llm_config(self) -> None:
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
        from src.models.agent_setting import AgentGateState
        beta_forces_hitl = (
            effective.gate_state == AgentGateState.BETA and not self.informational
        )
        if beta_forces_hitl:
            self.requires_hitl = True
        if self.informational:
            self.requires_hitl = False

        from src.services.agent_budget_service import AgentBudgetService
        budget = AgentBudgetService(self.session, self.actor)
        await budget.check_can_spend()

        await self._apply_org_llm_config()

        t0 = time.perf_counter()
        try:
            llm_resp, output = await self._run(**kwargs)
        except DegradedMode:
            raise
        except Exception as exc:
            raise DegradedMode(
                f"Agent {self.agent_id} failed: {exc}",
                details={"agent_id": self.agent_id, "version": self.version},
            ) from exc

        if beta_forces_hitl:
            self.requires_hitl = True
        if self.informational:
            self.requires_hitl = False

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
        pass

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
        for key, label in self._SUBJECT_KEYS:
            raw = kwargs.get(key)
            if raw:
                return f"{label} {str(raw)[:8]}"
        entity = kwargs.get("linked_entity_type")
        if entity:
            return str(entity).replace("_", " ")
        return "no input recorded"
