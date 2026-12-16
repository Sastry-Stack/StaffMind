"""AGT-03 — Agentic MQL scoring.

Spec: §06.04 mql-scoring-agent, FR-L-04, FR-L-08, IR-5 HITL.

Signals consumed (all read via SCOPED services — IR-4 inherits):
  * Lead.source_channel + source_sub_channel
  * Lead.account_id → Account.revenue_band + industry
  * Recent activity count + first_contact_at
  * Has-promise flag

LLM produces:
  * mql_score 0..100
  * recommended_action: "approve" | "reject" | "needs_more_signal"
  * rationale

HITL required by default — the marketing reviewer accepts via
`AgentDecisionService.approve`, which the queue UI surfaces. AGT-03
NEVER auto-flips Lead.mql_status; that mutation only happens after
human approve in AgentDecisionService.
"""

from __future__ import annotations

import uuid
from datetime import UTC
from typing import Any

from src.agents.base import AgentBase, extract_json_object
from src.integrations.llm.base import LLMMessage, LLMResponse


class MqlScoringAgent(AgentBase):
    agent_id = "AGT-03"
    version = "0.1.0-phase3"
    requires_hitl = True

    SYSTEM_PROMPT = (
        "You score B2B sales leads. Return JSON ONLY with: "
        "`mql_score` (integer 0-100), `recommended_action` "
        "(one of: 'approve', 'reject', 'needs_more_signal' — these three "
        "exact machine values, unchanged), `rationale` (one paragraph "
        "citing the strongest signals, written in plain natural English "
        "for a human reviewer — never snake_case, never a raw field name "
        "or code value; say 'partner referral' not 'partner_referral', "
        "'no buying-intent signal detected' not 'has_promise=False'), "
        "`confidence_self_assessment` (0-1). Signals: source channel "
        "(inbound marketing > RFP/RFI inbound > partner referral > "
        "outbound marketing > internal referral > salesperson contacts > "
        "sister-company referral > account farming), account revenue "
        "band, recent activity count, whether a buying-intent signal has "
        "been detected. Penalise hard if there's been no first contact "
        "after 7 days. NEVER recommend 'approve' below score 65; NEVER "
        "recommend 'reject' above score 30 — flag those as "
        "'needs_more_signal' instead."
    )

    async def _run(
        self,
        *,
        lead_id: uuid.UUID,
        linked_entity_type: str = "leads",
        linked_entity_id: uuid.UUID | None = None,
        **_kwargs: Any,
    ) -> tuple[LLMResponse, dict[str, Any]]:
        from datetime import datetime

        from src.services.activity_service import ActivityService
        from src.services.lead_service import LeadService

        lead_svc = LeadService(self.session, self.actor)
        lead = await lead_svc.get(lead_id)

        # Pull activities
        act_svc = ActivityService(self.session, self.actor)
        activities, _ = await act_svc.list(lead_id=lead.id, limit=10)
        activity_count = len(activities)
        first_contact = lead.first_contact_at

        # Account context (optional). Humanized before it ever reaches the
        # LLM — feeding it plain English (not snake_case/enum values) is
        # what actually stops the rationale from echoing raw field names
        # back at the reviewer; the system prompt is only a backstop.
        def _humanize(value: str | None) -> str:
            return value.replace("_", " ") if value else "unknown"

        account_ctx = "(no account attached yet)"
        if lead.account_id:
            from src.services.account_service import AccountService
            from src.services.industry_type_resolver import industry_name
            acct = await AccountService(self.session, self.actor).get(lead.account_id)
            # Industry is a catalog FK since the UAT fix (2026-08-25) — the
            # NAME is what the model can reason about; a UUID is noise.
            acct_industry = await industry_name(self.session, acct.industry_type_id)
            account_ctx = (
                f"{acct.name}, industry {_humanize(acct_industry)}, "
                f"revenue band {_humanize(acct.revenue_band.value if acct.revenue_band else None)}"
            )

        days_open = (
            datetime.now(UTC) - lead.created_at
        ).days

        user_msg = (
            f"Lead: {lead.subject!r}\n"
            f"Source channel: {_humanize(lead.source_channel)}"
            + (f" ({_humanize(lead.source_sub_channel)})" if lead.source_sub_channel else "")
            + "\n"
            f"Account: {account_ctx}\n"
            f"Activity count so far: {activity_count}\n"
            f"First contact made: "
            + (f"yes, on {first_contact.date().isoformat()}" if first_contact else "no, not yet contacted")
            + "\n"
            f"Buying-intent signal detected: {'yes' if lead.has_promise else 'no'}\n"
            f"Lead age: {days_open} day{'s' if days_open != 1 else ''} since created\n"
            f"\nReturn the JSON now."
        )

        llm_resp = await self._llm.complete(
            system=self.SYSTEM_PROMPT,
            messages=[LLMMessage(role="user", content=user_msg)],
            max_tokens=400,
            temperature=0.1,
        )
        parsed = extract_json_object(llm_resp.content)
        if not isinstance(parsed, dict):
            parsed = {}
        parsed.setdefault("mql_score", 0)
        parsed.setdefault("recommended_action", "needs_more_signal")
        parsed.setdefault("rationale", "(no rationale from LLM)")
        parsed["_meta"] = {
            "lead_id": str(lead.id),
            "subject": lead.subject,
            "agent_id": self.agent_id,
            "version": self.version,
        }
        return llm_resp, parsed
