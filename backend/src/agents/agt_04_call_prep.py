
from __future__ import annotations

import uuid
from typing import Any

from src.agents.base import AgentBase
from src.integrations.llm.base import LLMMessage, LLMResponse
from src.services.opportunity_service import OpportunityService


class CallPrepAgent(AgentBase):
    agent_id = "AGT-04"
    version = "0.1.0"
    requires_hitl = False
    informational = True

    SYSTEM_PROMPT = (
        "You are a sales coach preparing an account exec for a "
        "customer meeting. Given an opportunity record + recent "
        "activities, produce a markdown brief with sections: "
        "## Who you're meeting, ## Where we stand, ## Open items "
        "(theirs / ours), ## Recommended talk-track, ## Known "
        "objections, ## Risks. Be terse. Cite specific dates and "
        "names from the activities. Where you're guessing, mark the "
        "line with `(low-confidence)` so the rep verifies."
    )

    async def _run(
        self,
        *,
        opportunity_id: uuid.UUID,
        linked_entity_type: str = "opportunities",
        linked_entity_id: uuid.UUID | None = None,
        **_kwargs: Any,
    ) -> tuple[LLMResponse, dict[str, Any]]:
        opp_svc = OpportunityService(self.session, self.actor)
        opp = await opp_svc.get(opportunity_id)

        from src.services.activity_service import ActivityService
        act_svc = ActivityService(self.session, self.actor)
        activities, _ = await act_svc.list(
            opportunity_id=opportunity_id, limit=10
        )

        activity_summary = "\n".join(
            f"- {a.occurred_at:%Y-%m-%d} [{a.activity_type.value}] "
            f"{a.subject or '(no subject)'}: {(a.body or '')[:200]}"
            for a in activities
        ) or "(no activities logged yet)"

        user_msg = (
            f"Opportunity: {opp.name} ({opp.short_id})\n"
            f"Stage: {opp.stage.value}; heat: {opp.heat.value}; "
            f"promise: {opp.has_promise}\n"
            f"TCV: {opp.tcv_currency} {opp.tcv_amount or '(unknown)'}\n"
            f"Expected close: {opp.expected_close_date or '(unknown)'}\n"
            f"\nRecent activities:\n{activity_summary}\n"
            f"\nReturn the markdown brief now."
        )

        llm_resp = await self._llm.complete(
            system=self.SYSTEM_PROMPT,
            messages=[LLMMessage(role="user", content=user_msg)],
            max_tokens=900,
            temperature=0.3,
        )
        return llm_resp, {
            "brief_markdown": llm_resp.content,
            "opportunity_id": str(opp.id),
            "opportunity_short_id": opp.short_id,
            "activities_considered": len(activities),
        }
