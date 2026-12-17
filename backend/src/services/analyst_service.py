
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

_ANALYST_MAX_TURNS = 10
_ANALYST_MAX_OUTPUT_TOKENS = 3000


class AnalystService(TenantScopedService):

    async def analyze(
        self, question: str, *, scope: str | None = None
    ) -> dict[str, Any]:
        question = (question or "").strip()
        if not question:
            raise Validation("Ask an analysis question — the request is empty.")

        from src.services.agent_budget_service import AgentBudgetService

        await AgentBudgetService(self.session, self.actor).assert_within_budget()

        from src.agents.runtime import RunLimits, get_agent_runtime
        from src.agents.tools import (
            StaffMindTurnAccumulator,
            build_read_only_runtime_tools,
        )
        from src.models.staffmind_session import StaffMindSession
        from src.services.agent_read_tools import AgentReadTools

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
        except Exception as exc:
            log.warning("analyst.failed", error=str(exc))
            return await self._finish("degraded", _DEGRADED_REPORT, [], trace, acc)

        trace["turns"] = result.turns
        if result.truncated:
            trace["truncated"] = True

        if honest_empty_required(acc.tool_results):
            return await self._finish(
                "runtime", _NO_EVIDENCE_REPORT, [], trace, acc
            )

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

