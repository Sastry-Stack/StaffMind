
from __future__ import annotations

from typing import Any

from src.agents.base import AgentBase, extract_json_object
from src.integrations.llm.base import LLMMessage, LLMResponse


class TeamsCaptureAgent(AgentBase):
    agent_id = "AGT-02"
    version = "0.1.0"
    requires_hitl = True

    SYSTEM_PROMPT = (
        "You parse free-form B2B sales chatter from Microsoft Teams "
        "into a structured StaffMind intent. Return JSON with exactly these "
        "fields: `intent_type` (one of: create_lead, log_activity, "
        "update_opportunity_stage, set_heat, set_promise, close_won, "
        "close_lost, unknown), `params` (object with the action-specific "
        "fields the CRM needs — account_name, opportunity_short_id, "
        "stage, heat, tcv_amount, notes, etc.), `display_preview` "
        "(human-readable card text for the user to confirm), "
        "`requires_disambiguation` (boolean — true if the user's message "
        "could plausibly mean two different things). NEVER invent IDs; "
        "use names + free-text descriptors and let the CRM resolve them."
    )

    async def _run(
        self,
        *,
        user_text: str,
        teams_user_id: str | None = None,
        teams_channel_id: str | None = None,
        **_kwargs: Any,
    ) -> tuple[LLMResponse, dict[str, Any]]:
        llm_resp = await self._llm.complete(
            system=self.SYSTEM_PROMPT,
            messages=[LLMMessage(role="user", content=user_text)],
            max_tokens=600,
            temperature=0.0,
        )
        parsed = extract_json_object(llm_resp.content)
        if not parsed:
            parsed = {
                "intent_type": "unknown",
                "params": {},
                "display_preview": "Could not parse.",
                "requires_disambiguation": True,
            }
        parsed.setdefault("intent_type", "unknown")
        parsed["_meta"] = {
            "teams_user_id": teams_user_id,
            "teams_channel_id": teams_channel_id,
            "agent_id": self.agent_id,
            "version": self.version,
        }
        return llm_resp, parsed
