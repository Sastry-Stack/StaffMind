"""AGT-14 — Shortfall-against-target narrative brief.

Spec: §06.14 shortfall-narrative, FR-AGT-14.

Reads ForecastService.quarterly_report (which is scope-aware), asks the
LLM to write a morning brief: where the gap is widest, why, what to do.

Read-only — no HITL.
"""

from __future__ import annotations

from typing import Any

from src.agents.base import AgentBase
from src.integrations.llm.base import LLMMessage, LLMResponse


class ShortfallBriefAgent(AgentBase):
    agent_id = "AGT-14"
    # 0.2.0 — prompt reworded to retire the "BoB" / "Book of Business"
    # vocabulary from generated copy (the model was echoing the field name
    # straight into the brief). Bumped per the prompt-governance rule so the
    # AgentDecision stamp distinguishes output written under the old wording.
    version = "0.2.0-phase3"
    requires_hitl = False
    informational = True  # provenance-only — never a pending gate

    SYSTEM_PROMPT = (
        "You are a sales-leader morning briefer for a B2B seller. Given a "
        "quarterly forecast report row-set (per salesperson + cumulative: "
        "target / delivery_revenue / won / provisional / in_pipeline / gap), "
        "produce a markdown morning brief with sections:\n"
        "  ## Headline gap\n"
        "  ## Top three at-risk segments\n"
        "  ## Recommended actions this week\n"
        "Be specific (cite the dollar gap, the worst-off salespeople, the "
        "service offerings with the largest exposure). Avoid generic "
        "platitudes. ≤ 400 words.\n"
        "VOCABULARY: never write \"BoB\", \"Book of Business\" or "
        "\"Book-of-Business\". Call that figure \"delivery revenue\"."
    )

    async def _run(
        self,
        *,
        fiscal_year: int,
        quarter: int,
        linked_entity_type: str = "organizations",
        linked_entity_id: Any = None,
        **_kwargs: Any,
    ) -> tuple[LLMResponse, dict[str, Any]]:
        import json

        from src.services.target_forecast_service import ForecastService

        fs = ForecastService(self.session, self.actor)
        # ForecastService.quarterly_report enforces scope; restricted-partner
        # actors are blocked with PermissionDenied inside the service.
        report = await fs.quarterly_report(
            fiscal_year=fiscal_year, quarter=quarter
        )
        # Convert Decimal → str for JSON
        def _conv(o: Any) -> Any:
            from decimal import Decimal as D
            if isinstance(o, D):
                return str(o)
            if isinstance(o, dict):
                return {k: _conv(v) for k, v in o.items()}
            if isinstance(o, list):
                return [_conv(v) for v in o]
            return o
        report_payload = _conv(report)

        # Relabel the `bob` key BEFORE the model ever sees it. Instructing the
        # prompt not to say "BoB" is not enough on its own — the field name
        # sits in the JSON payload, and the model reliably copies whatever the
        # data calls a figure. Only the LLM's view is renamed; the service
        # response and every API contract keep `bob` untouched.
        def _relabel_bob(o: Any) -> Any:
            if isinstance(o, dict):
                return {
                    ("delivery_revenue" if k == "bob" else k): _relabel_bob(v)
                    for k, v in o.items()
                }
            if isinstance(o, list):
                return [_relabel_bob(v) for v in o]
            return o

        llm_payload = _relabel_bob(report_payload)

        llm_resp = await self._llm.complete(
            system=self.SYSTEM_PROMPT,
            messages=[
                LLMMessage(role="user",
                           content=json.dumps(llm_payload)[:25000]),
            ],
            max_tokens=800,
            temperature=0.3,
        )
        return llm_resp, {
            "fiscal_year": fiscal_year,
            "quarter": quarter,
            "brief_markdown": llm_resp.content,
            "based_on_rows": len(report_payload.get("rows", [])),
        }
