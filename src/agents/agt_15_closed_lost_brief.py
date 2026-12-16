"""AGT-15 — Closed-Lost pattern brief for QBR.

Spec: §06.15 closed-lost-pattern-brief, FR-AGT-15.

Quarterly QBR brief: groups closed-lost opportunities by reason +
competitor + service offering, surfaces patterns, recommends sales-
leader actions. Read-only — no HITL.

Iron Rule 4: reads via OpportunityService.list (scope-aware).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from src.agents.base import AgentBase, extract_json_object
from src.integrations.llm.base import LLMMessage, LLMResponse


class ClosedLostBriefAgent(AgentBase):
    agent_id = "AGT-15"
    version = "0.1.0-phase3"
    requires_hitl = False
    informational = True  # provenance-only — never a pending gate

    SYSTEM_PROMPT = (
        "You produce a pre-QBR Closed-Lost brief for sales "
        "leadership. Given a list of closed-lost opportunities, return "
        "JSON with: "
        "  - `by_reason`: dict of reason → {count, total_tcv_lost, "
        "    representative_short_ids}\n"
        "  - `by_competitor`: dict of competitor → same shape\n"
        "  - `patterns`: list of {pattern, evidence_short_ids, "
        "    recommended_response}\n"
        "  - `narrative_md`: 4-6 sentence executive paragraph\n"
        "Cite specific opportunity short_ids in each pattern. "
        "NEVER invent short_ids."
    )

    async def _run(
        self,
        *,
        window_days: int = 90,
        linked_entity_type: str = "organizations",
        linked_entity_id: Any = None,
        **_kwargs: Any,
    ) -> tuple[LLMResponse, dict[str, Any]]:
        import json

        from src.models.opportunity import CloseOutcome
        from src.services.opportunity_service import OpportunityService

        cutoff = datetime.now(UTC) - timedelta(days=window_days)
        opp_svc = OpportunityService(self.session, self.actor)
        items, _ = await opp_svc.list(close_outcome=CloseOutcome.LOST, limit=2000)
        lost = [
            o for o in items
            if o.close_outcome_at is not None and o.close_outcome_at >= cutoff
        ]
        payload = {
            "window_days": window_days,
            "count": len(lost),
            "opps": [
                {
                    "short_id": o.short_id,
                    "name": o.name,
                    "tcv": str(o.tcv_amount) if o.tcv_amount else None,
                    "currency": o.tcv_currency,
                    "reason": o.closed_lost_reason.value if o.closed_lost_reason else None,
                    "competitor": o.closed_lost_competitor,
                    "service_offering_id": str(o.service_offering_id),
                    "heat_at_close": o.heat.value,
                }
                for o in lost[:100]
            ],
        }
        llm_resp = await self._llm.complete(
            system=self.SYSTEM_PROMPT,
            messages=[LLMMessage(role="user", content=json.dumps(payload))],
            max_tokens=1200,
            temperature=0.2,
        )
        parsed = extract_json_object(llm_resp.content)
        parsed["_meta"] = {
            "window_days": window_days,
            "count": len(lost),
            "agent_id": self.agent_id,
        }
        return llm_resp, parsed
