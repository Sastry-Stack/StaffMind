
from __future__ import annotations

import uuid
from typing import Any

from src.agents.base import AgentBase, extract_json_object
from src.core.exceptions import DegradedMode
from src.integrations.llm.base import LLMMessage, LLMResponse
from src.services.account_service import AccountService


class EnrichmentAgent(AgentBase):
    agent_id = "AGT-01"
    version = "0.1.0"
    requires_hitl = True

    SYSTEM_PROMPT = (
        "You are a sales-intelligence agent for a B2B technology services firm. "
        "You have a web_search tool. USE IT — search the company's website, "
        "LinkedIn, Crunchbase, and recent news to find CURRENT data. "
        "Search at least once for the company, plus once for 'recent news' "
        "from the last 6 months. Cite the source URL for each fact.\n\n"
        "After searching, return a JSON object with these fields:\n"
        "  • `industry` (free-text)\n"
        "  • `revenue_band` (one of: unknown, under_50m, from_50m_to_250m, "
        "    from_250m_to_1b, over_1b)\n"
        "  • `employee_count` (integer or null)\n"
        "  • `decision_makers` (list of {name, title, source_url})\n"
        "  • `recent_news` (list of {headline, source, date, url}; only "
        "    items from search results — do NOT recall from training data)\n"
        "  • `confidence_self_assessment` (0..1; raise it when results come "
        "    from searches, lower it for training-data recall)\n"
        "  • `sources` (list of URLs you searched/cited)\n\n"
        "Rules:\n"
        "  • NEVER invent dollar figures, employee numbers, names, dates — "
        "    use null/empty if not found in search.\n"
        "  • If a name comes from search results, include the source URL.\n"
        "  • Always return valid JSON only (no prose around it).\n"
        "  • If web_search fails, fall back to training-data and lower "
        "    confidence accordingly."
    )

    WEB_SEARCH_TOOL = {
        "type": "web_search_20250305",
        "name": "web_search",
        "max_uses": 5,
    }

    async def _run(
        self,
        *,
        account_id: uuid.UUID,
        linked_entity_type: str = "accounts",
        linked_entity_id: uuid.UUID | None = None,
        **_kwargs: Any,
    ) -> tuple[LLMResponse, dict[str, Any]]:
        acct_svc = AccountService(self.session, self.actor)
        account = await acct_svc.get(account_id)

        from src.services.industry_type_resolver import industry_name

        on_file_industry = await industry_name(self.session, account.industry_type_id)

        user_msg = (
            f"Company name: {account.name}\n"
            f"Domain: {account.domain or '(unknown)'}\n"
            f"Country: {account.country or '(unknown)'}\n"
            f"Industry on file: {on_file_industry or '(unknown)'}\n"
            f"Revenue band on file: "
            f"{account.revenue_band.value if account.revenue_band else '(unknown)'}\n"
            f"\nReturn the JSON object as specified."
        )

        try:
            llm_resp = await self._llm.complete(
                system=self.SYSTEM_PROMPT,
                messages=[LLMMessage(role="user", content=user_msg)],
                max_tokens=4000,
                temperature=0.1,
                tools=[self.WEB_SEARCH_TOOL],
            )
            web_search_used = True
        except DegradedMode as exc:
            log = __import__("src.core.logging", fromlist=["get_logger"]).get_logger(__name__)
            log.warning(
                "agt_01.web_search_unavailable_fallback",
                error=str(exc),
            )
            llm_resp = await self._llm.complete(
                system=(
                    "You are a sales-intelligence agent for a B2B "
                    "technology services firm. Given a "
                    "company name + domain, return JSON with industry / "
                    "revenue_band / employee_count / decision_makers / "
                    "recent_news / confidence_self_assessment. NEVER invent "
                    "specific figures — use null when guessing. NOTE: web "
                    "search is unavailable — base answers on training data "
                    "only and lower confidence accordingly. Valid JSON only."
                ),
                messages=[LLMMessage(role="user", content=user_msg)],
                max_tokens=900,
                temperature=0.1,
            )
            web_search_used = False

        output = extract_json_object(llm_resp.content)

        truncated = (llm_resp.stop_reason or "") == "max_tokens"
        has_any_field = any(
            output.get(k) not in (None, "", [], {})
            for k in ("industry", "revenue_band", "employee_count",
                      "decision_makers", "recent_news", "sources")
        )
        if not output or (truncated and not has_any_field):
            log = __import__(
                "src.core.logging", fromlist=["get_logger"]
            ).get_logger(__name__)
            log.warning(
                "agt_01.unusable_response",
                account_id=str(account.id),
                stop_reason=llm_resp.stop_reason,
                output_tokens=llm_resp.output_tokens,
                parsed_keys=sorted(output)[:10],
            )
            raise DegradedMode(
                "The research run did not return a usable answer"
                + (" — it ran out of response budget mid-search" if truncated else "")
                + ". Nothing was saved. Try again."
            )

        output["_meta"] = {
            "account_id": str(account.id),
            "account_name": account.name,
            "agent_id": self.agent_id,
            "version": self.version,
            "web_search_used": web_search_used,
        }
        return llm_resp, output
