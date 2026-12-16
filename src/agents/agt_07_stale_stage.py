"""AGT-07 — Stale-stage rationale.

Spec: §06.07 stale-stage, FR-AGT-07.

The existing Celery beat (`scan_stale_stages_all_orgs`) finds opportunities
stuck past their per-stage SLA. This agent enriches the alert: instead of
the generic "X has been in Y for Z days", the LLM looks at recent
activities + heat + last stage_changed_at and writes a 2-3-sentence
rationale ("Probably waiting on customer security review — last touch
was 19 days ago and heat dropped from Warm to Cold").

Iron Rule 5: read-only output → no HITL.
"""

from __future__ import annotations

import uuid
from typing import Any

from src.agents.base import AgentBase
from src.integrations.llm.base import LLMMessage, LLMResponse


class StaleStageRationaleAgent(AgentBase):
    agent_id = "AGT-07"
    version = "0.1.0-phase2a"
    requires_hitl = False  # rationale shown to humans, not autonomous
    informational = True  # provenance-only nudge — never a pending gate

    SYSTEM_PROMPT = (
        "You are a sales coach. Given a sales opportunity that has been "
        "stuck in its current stage past SLA, plus its recent activities "
        "and heat trend, write a 2-3-sentence rationale explaining the "
        "MOST LIKELY reason it's stuck. Be specific (cite the last "
        "activity date if useful), not generic. End with one suggested "
        "next move. No prose beyond those 2-3 sentences."
    )

    async def _run(
        self,
        *,
        opportunity_id: uuid.UUID,
        sla_days: int,
        linked_entity_type: str = "opportunities",
        linked_entity_id: uuid.UUID | None = None,
        **_kwargs: Any,
    ) -> tuple[LLMResponse, dict[str, Any]]:
        from src.services.activity_service import ActivityService
        from src.services.opportunity_service import OpportunityService

        opp_svc = OpportunityService(self.session, self.actor)
        opp = await opp_svc.get(opportunity_id)
        act_svc = ActivityService(self.session, self.actor)
        activities, _ = await act_svc.list(opportunity_id=opp.id, limit=5)
        recent = "\n".join(
            f"- {a.occurred_at:%Y-%m-%d} [{a.activity_type.value}] "
            f"{a.subject or '(no subject)'}"
            for a in activities
        ) or "(none in the last cycle)"

        user_msg = (
            f"Opportunity {opp.short_id} '{opp.name}': stage={opp.stage.value}, "
            f"heat={opp.heat.value}, stuck for >{sla_days} days "
            f"(stage_changed_at={opp.stage_changed_at:%Y-%m-%d}).\n"
            f"TCV: {opp.tcv_currency} {opp.tcv_amount or '(unknown)'}.\n"
            f"Recent activities:\n{recent}\n\n"
            f"Write the 2-3-sentence rationale + one next move."
        )

        llm_resp = await self._llm.complete(
            system=self.SYSTEM_PROMPT,
            messages=[LLMMessage(role="user", content=user_msg)],
            max_tokens=240,
            temperature=0.3,
        )
        return llm_resp, {
            "opportunity_id": str(opp.id),
            "opportunity_short_id": opp.short_id,
            "stage": opp.stage.value,
            "sla_days": sla_days,
            "rationale": llm_resp.content.strip(),
        }
