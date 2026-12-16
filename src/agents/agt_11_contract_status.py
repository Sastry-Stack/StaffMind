"""AGT-11 — Contract Status Surfacing.

Spec: §06.11 claim-status-surfacing, FR-OC-02, IR-2 (Claim is SoT).

Read-only narrative for the opportunity detail page: "MSA signed
2026-03-15; SOW in redline with 2 outstanding comments since 2026-04-22;
expected resolution by Friday based on usual cycle." Reads
ClaimStatusService.for_opportunity which inherits scope from
OpportunityService.get.
"""

from __future__ import annotations

import uuid
from typing import Any

from src.agents.base import AgentBase, extract_json_object
from src.integrations.llm.base import LLMMessage, LLMResponse


class ContractStatusAgent(AgentBase):
    agent_id = "AGT-11"
    version = "0.1.0-phase4"
    requires_hitl = False  # surface only — no autonomous mutation
    informational = True  # provenance-only — never a pending gate

    SYSTEM_PROMPT = (
        "You produce a one-paragraph contract-status narrative for a "
        "sales opportunity. Given the NDA/MSA/SOW state from "
        "Claim, output: "
        "  - `narrative_md` (markdown, ≤80 words)\n"
        "  - `risks` (list of {risk, severity 'low'|'med'|'high'})\n"
        "  - `expected_next_milestone` (free-text date hint)\n"
        "Be terse and factual. Never invent dates. If a status is "
        "'in_redline' AND outstanding_redlines > 0, surface as a high "
        "risk."
    )

    async def _run(
        self,
        *,
        opportunity_id: uuid.UUID,
        linked_entity_type: str = "opportunities",
        linked_entity_id: uuid.UUID | None = None,
        **_kwargs: Any,
    ) -> tuple[LLMResponse, dict[str, Any]]:
        import json

        from src.services.claim_status_service import ClaimStatusService
        from src.services.opportunity_service import OpportunityService

        opp = await OpportunityService(self.session, self.actor).get(opportunity_id)
        surface = await ClaimStatusService(self.session, self.actor).for_opportunity(opp.id)
        if surface is None:
            payload: dict[str, Any] = {
                "opportunity_short_id": opp.short_id,
                "note": "no_claim_link",
            }
        else:
            payload = {
                "opportunity_short_id": opp.short_id,
                "nda": surface.nda_status.value if surface.nda_status else None,
                "msa": surface.msa_status.value if surface.msa_status else None,
                "sow": surface.sow_status.value if surface.sow_status else None,
                "redline_state": surface.redline_state.value if surface.redline_state else None,
                "last_synced_at": surface.last_synced_at.isoformat(),
                "claim_object_ids": surface.claim_object_ids or {},
            }
        llm_resp = await self._llm.complete(
            system=self.SYSTEM_PROMPT,
            messages=[LLMMessage(role="user", content=json.dumps(payload))],
            max_tokens=400,
            temperature=0.2,
        )
        parsed = extract_json_object(llm_resp.content)
        if not parsed:
            # No JSON recoverable — keep behaviour: surface the raw text as
            # narrative so it's still useful to the consumer.
            parsed = {"narrative_md": llm_resp.content}
        parsed["_meta"] = {
            "opportunity_short_id": opp.short_id,
            "has_claim_link": surface is not None,
            "agent_id": self.agent_id,
        }
        return llm_resp, parsed
