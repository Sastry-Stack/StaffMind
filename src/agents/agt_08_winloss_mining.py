"""AGT-08 — Win/loss pattern mining.

Spec: §06.09 winloss-pattern-mining, FR-R-08.

Aggregates closed_won + closed_lost opportunities across a window and
asks the LLM to surface themes by reason / competitor / service offering
/ heat at close. The agent does NOT mutate anything — it produces a
narrative brief plus structured groupings the QBR view consumes.

Iron Rule 4 enforced: reads route through OpportunityService.list which
applies region + restricted-partner scope. A sales_rep gets a brief
limited to their region; an exec gets the whole org.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from src.agents.base import AgentBase, extract_json_object
from src.integrations.llm.base import LLMMessage, LLMResponse


class WinLossMiningAgent(AgentBase):
    agent_id = "AGT-08"
    version = "0.1.0-phase3"
    requires_hitl = False  # read-only narrative
    informational = True  # provenance-only — never a pending gate

    SYSTEM_PROMPT = (
        "You are a sales-leader analytics agent for a B2B seller. Given a set "
        "of closed-won + closed-lost opportunities, return JSON with: "
        "  - `themes_won`: list of {theme, opportunity_short_ids, "
        "    n_opps, why}\n"
        "  - `themes_lost`: list of {theme, opportunity_short_ids, "
        "    closed_lost_reasons, competitors, why}\n"
        "  - `recommended_actions`: list of {action, evidence}\n"
        "  - `narrative_md`: a 4-5-sentence executive paragraph in "
        "    markdown.\n"
        "Cite specific opportunity short_ids in each theme. "
        "NEVER invent short_ids that aren't in the input. If the input "
        "is sparse (< 5 closed opportunities), say so in `narrative_md` "
        "and return short lists."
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
        from datetime import timedelta

        from src.models.opportunity import CloseOutcome
        from src.services.booked_amount import booked_amount as _booked
        from src.services.opportunity_service import OpportunityService

        cutoff = datetime.now(UTC) - timedelta(days=window_days)
        opp_svc = OpportunityService(self.session, self.actor)
        all_items, _ = await opp_svc.list(limit=2000)
        # Filter to closed-in-window
        closed = [
            o for o in all_items
            if o.close_outcome is not None
            and o.close_outcome_at is not None
            and o.close_outcome_at >= cutoff
        ]
        won = [o for o in closed if o.close_outcome in (CloseOutcome.WON, CloseOutcome.WON_PROVISIONAL)]
        lost = [o for o in closed if o.close_outcome == CloseOutcome.LOST]

        def _row(o: Any) -> dict[str, Any]:
            # Closed deals only. A win contributes what it booked; a loss has
            # no captured amount and contributes its estimate, which is the
            # right input to "what size of deal do we lose".
            booked = _booked(o)
            return {
                "short_id": o.short_id,
                "name": o.name,
                "tcv": str(booked.amount) if booked.amount is not None else None,
                "currency": booked.currency,
                "amount_basis": booked.basis,
                "heat_at_close": o.heat.value,
                "stage": o.stage.value,
                "outcome": o.close_outcome.value if o.close_outcome else None,
                "closed_at": o.close_outcome_at.isoformat() if o.close_outcome_at else None,
                "closed_lost_reason": (
                    o.closed_lost_reason.value if o.closed_lost_reason else None
                ),
                "closed_lost_competitor": o.closed_lost_competitor,
            }

        input_payload = {
            "window_days": window_days,
            "won_count": len(won),
            "lost_count": len(lost),
            "won": [_row(o) for o in won[:50]],
            "lost": [_row(o) for o in lost[:50]],
        }
        llm_resp = await self._llm.complete(
            system=self.SYSTEM_PROMPT,
            messages=[LLMMessage(role="user", content=json.dumps(input_payload))],
            # 1000 was being truncated mid-JSON for any non-trivial win/loss
            # set (multiple themes + recommended_actions + narrative_md).
            # Bumped to 2500 so a typical 4-theme report fits with headroom.
            max_tokens=2500,
            temperature=0.2,
        )
        parsed = extract_json_object(llm_resp.content)
        parsed["_meta"] = {
            "window_days": window_days,
            "won_count": len(won),
            "lost_count": len(lost),
            "agent_id": self.agent_id,
        }
        return llm_resp, parsed
