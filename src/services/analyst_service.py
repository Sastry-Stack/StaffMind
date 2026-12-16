"""Analyst Agent (ADR-009) — the researcher of the 2-agent model.

Ask StaffMind is the interactive OPERATOR; the Analyst is the read-only
RESEARCHER. Both run on the SAME governed ``AgentRuntime`` tool-use loop,
consume the SAME shared read-tool surface (``build_read_only_runtime_tools``),
and obey the SAME laws (citation validation, honest-empty, composed-answer
parsing — all in ``staffmind_rules``). The difference is role:

  * The Analyst gets ONLY read tools — no governed-write proposals. It never
    mutates and never asks to; recommendations are suggestions a human decides
    on (and would execute, if at all, through Ask StaffMind's Action Execution
    Engine). It is L0 by construction.
  * It runs with a bigger budget (more turns / tokens) because analysis is
    multi-step, and it composes a structured executive report.

It re-derives NOTHING: the read tools compose the existing analysis services
(Revenue Controller, Revenue Intelligence, Deal Coach, Customer Workspace,
the Formula Library via pipeline_query, …). The Analyst just orchestrates them
and writes the report.

Tenancy/authorization: every tool runs through the SCOPED ``(session, actor)``
services, so Iron Rule 4 holds at the SQL layer, and leadership-gated tools
(revenue/customer briefings) refuse a rep honestly — the Analyst surface is
self-scoped and safe for any authenticated user.
"""

from __future__ import annotations

from typing import Any

from src.core.exceptions import DegradedMode, Validation
from src.core.logging import get_logger
from src.services.analyst_rules import (
    ANALYST_PROMPT_VERSION,
    ANALYST_SYSTEM_PROMPT,
    build_analysis_prompt,
)
from src.services.base import TenantScopedService
from src.services.staffmind_rules import (
    honest_empty_required,
    parse_composed_answer,
    render_evidence_fallback,
    validate_citations,
)

log = get_logger(__name__)

_DEGRADED_REPORT = (
    "The analysis engine is temporarily unavailable, so I can't produce a "
    "grounded report right now. Nothing was assumed or fabricated — please "
    "retry shortly, or check the AI provider configuration."
)
_NO_EVIDENCE_REPORT = (
    "I looked, but the tools returned no data to analyse for this request "
    "(within your visibility). There is nothing to report — I won't "
    "manufacture findings."
)

# Analysis is multi-step: a wider turn/token budget than a single StaffMind turn.
_ANALYST_MAX_TURNS = 10
_ANALYST_MAX_OUTPUT_TOKENS = 3000


class AnalystService(TenantScopedService):
    """Deep, read-only revenue research on the governed runtime."""

    async def analyze(
        self, question: str, *, scope: str | None = None
    ) -> dict[str, Any]:
        """Produce a structured, evidence-cited analytical report.

        Returns ``{report, citations, tools_used, turns, truncated, mode,
        prompt_version}``. Read-only: no action is proposed or executed. Any
        runtime/provider failure degrades honestly (never a fabricated
        report)."""
        question = (question or "").strip()
        if not question:
            raise Validation("Ask an analysis question — the request is empty.")

        # Cost governance: a deep analysis is the app's most expensive AI call.
        # Gate on the shared org AI budget (402 when exhausted) before any LLM
        # work — same ceiling the background agents respect.
        from src.services.agent_budget_service import AgentBudgetService

        await AgentBudgetService(self.session, self.actor).assert_within_budget()

        # Local imports keep this module free of a hard dependency on the
        # runtime port and the shared tool host.
        from src.agents.runtime import RunLimits, get_agent_runtime
        from src.agents.tools import (
            StaffMindTurnAccumulator,
            build_read_only_runtime_tools,
        )
        from src.models.staffmind_session import StaffMindSession
        from src.services.agent_read_tools import AgentReadTools

        # The read tools are the SHARED, agent-independent AgentReadTools host
        # (src/services/agent_read_tools.py) — the Analyst does NOT depend on Ask
        # StaffMind. It gets read tools ONLY (no governed-write proposals). The
        # transient session only carries in-run anchor state (never persisted —
        # this is not a conversation).
        host = AgentReadTools(self.session, self.actor)
        anchor_session = StaffMindSession(
            org_id=self.org_id, user_id=self.actor.user_id, title="analyst-run"
        )
        acc = StaffMindTurnAccumulator()
        tools = build_read_only_runtime_tools(host, anchor_session, acc)

        trace: dict[str, Any] = {
            "mode": "runtime",
            "tools": acc.trace_tools,
            "prompt_version": ANALYST_PROMPT_VERSION,
        }

        try:
            result = await get_agent_runtime().run(
                system=ANALYST_SYSTEM_PROMPT,
                user_text=build_analysis_prompt(question, scope),
                tools=tools,
                limits=RunLimits(
                    max_turns=_ANALYST_MAX_TURNS,
                    max_output_tokens_per_turn=_ANALYST_MAX_OUTPUT_TOKENS,
                ),
            )
        except DegradedMode as exc:
            log.warning("analyst.degraded", error=str(exc))
            return await self._finish("degraded", _DEGRADED_REPORT, [], trace, acc)
        except Exception as exc:  # any runtime failure degrades honestly
            log.warning("analyst.failed", error=str(exc))
            return await self._finish("degraded", _DEGRADED_REPORT, [], trace, acc)

        trace["turns"] = result.turns
        if result.truncated:
            trace["truncated"] = True

        # Honest-empty law: tools ran and ALL came back empty → say so.
        if honest_empty_required(acc.tool_results):
            return await self._finish(
                "runtime", _NO_EVIDENCE_REPORT, [], trace, acc
            )

        # Grounding guard: a run that called NO read tool has gathered no
        # evidence — never surface ungrounded model prose as findings. The
        # researcher must ground its report in what the tools returned.
        if not acc.tool_results:
            return await self._finish(
                "runtime", _NO_EVIDENCE_REPORT, [], trace, acc
            )

        try:
            report, claimed, suggested = parse_composed_answer(result.text)
        except ValueError:
            report = render_evidence_fallback(
                acc.tool_results, lead="## Findings", max_rows=5
            )
            claimed = sorted(acc.evidence_ids)
            suggested = None

        kept, stripped = validate_citations(claimed, acc.evidence_ids)
        if stripped:
            trace["stripped_citations"] = stripped
        if suggested:
            report = f"{report}\n\n**Suggested next:** {suggested}"
        return await self._finish("runtime", report, kept, trace, acc)

    async def _finish(
        self,
        mode: str,
        report: str,
        citations: list[str],
        trace: dict[str, Any],
        acc: Any,
    ) -> dict[str, Any]:
        trace["mode"] = mode
        await self.write_audit(
            action="analyst.analyze",
            entity_type="organizations",
            entity_id=self.org_id,
            context={
                "mode": mode,
                "tools": list(acc.trace_tools.keys()),
                "citations": len(citations),
                "stripped": len(trace.get("stripped_citations", [])),
                "prompt_version": ANALYST_PROMPT_VERSION,
            },
        )
        return {
            "report": report,
            "citations": citations,
            "tools_used": list(acc.trace_tools.keys()),
            "turns": trace.get("turns", 0),
            "truncated": bool(trace.get("truncated", False)),
            "mode": mode,
            "prompt_version": ANALYST_PROMPT_VERSION,
        }

