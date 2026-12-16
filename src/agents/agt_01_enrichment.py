"""AGT-01 — Account / Contact enrichment.

Spec: §06.01 enrichment, FR-AGT-01.

Given an account or contact id, the agent:
  1. Reads the entity through the SCOPED service (Iron Rule 4).
  2. Builds a prompt with the entity's name + domain + known fields.
  3. Calls the LLM to extract: industry, revenue band, employee count,
     decision-makers, recent news, technographics.
  4. Returns a structured payload + persists an `AgentDecision` with
     `hitl_status=PENDING` (Iron Rule 5 — enrichment may write to the
     account, so the human gates it).

External enrichment APIs (ZoomInfo, LinkedIn Sales Navigator) land as
side adapters in `src/integrations/zoominfo.py` etc. Phase 2a starts
with an LLM-only enrichment (web research style); Phase 2b adds the
paid API connectors.

Iron Rule 8: any LLM or downstream failure raises DegradedMode.
"""

from __future__ import annotations

import uuid
from typing import Any

from src.agents.base import AgentBase, extract_json_object
from src.core.exceptions import DegradedMode
from src.integrations.llm.base import LLMMessage, LLMResponse
from src.services.account_service import AccountService


class EnrichmentAgent(AgentBase):
    agent_id = "AGT-01"
    version = "0.1.0-phase2a"
    requires_hitl = True  # Enrichment writes to account fields → HITL gate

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

    # Anthropic web_search tool spec. The agent decides per-call whether
    # to invoke it; max_uses caps the search budget. Pass-through to the
    # Claude adapter via the new `tools` arg. If the org's Anthropic
    # account doesn't have web_search enabled, the API returns a clear
    # error which surfaces as DegradedMode at the agent layer — caller
    # sees an honest failure rather than a silent quality drop.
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
        # Iron Rule 4 — scope-aware read.
        acct_svc = AccountService(self.session, self.actor)
        account = await acct_svc.get(account_id)

        # Industry is a catalog FK since the UAT fix (2026-08-25) — resolve it
        # to its NAME for the prompt. Handing the model a UUID would make it
        # guess an industry from nothing.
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

        # Try web-search enrichment first. If the org's Anthropic account
        # doesn't have web_search enabled, the API returns a clear error
        # and we fall back to LLM-only — the user gets a result either
        # way, just with lower confidence on the fallback path.
        try:
            llm_resp = await self._llm.complete(
                system=self.SYSTEM_PROMPT,
                messages=[LLMMessage(role="user", content=user_msg)],
                # Tool calls + tool RESULTS + the final JSON all come out of
                # this budget, and a thorough multi-search run spends most of it
                # on search results before it gets to answer. At 2500 those runs
                # were being cut off mid-answer, which is why the long ones came
                # back empty. Raised so a genuinely thorough search can still
                # afford to reply; truncation is now also DETECTED below rather
                # than silently returned as an empty result.
                max_tokens=4000,
                temperature=0.1,
                tools=[self.WEB_SEARCH_TOOL],
            )
            web_search_used = True
        except DegradedMode as exc:
            # Fall back to LLM-only when web_search isn't available. The
            # downstream consumer still gets a result; we tag _meta so
            # the UI can show "training-data only" honestly if it cares.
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

        # Parse the JSON the LLM produced — resilient to markdown fences
        # and leading prose (Claude sometimes wraps the object).
        output = extract_json_object(llm_resp.content)

        # A run that produced NO PARSEABLE ANSWER is a failed run, not an empty
        # one, and must say so.
        #
        # `extract_json_object` returns {} when it cannot recover an object, and
        # this used to be handed straight back as a successful result. The UI
        # then rendered a green "Live web search · sources cited below" badge
        # over "No industry suggested / No revenue band suggested", an empty
        # intelligence section, and an enabled "Accept & apply" — a claim with
        # nothing behind it (rule 3), and a decision row persisted as though the
        # agent had genuinely looked and found nothing.
        #
        # It correlates with SLOW runs for a mechanical reason: `max_tokens`
        # covers the tool calls, the tool RESULTS and the final answer, so the
        # runs that search hardest are exactly the ones that exhaust the budget
        # before emitting their JSON. `stop_reason == "max_tokens"` is the
        # adapter's own signal for that and was simply never read.
        #
        # DegradedMode → 503, which the client already shows as a retryable
        # "Service unavailable", and raising here means NO decision row is
        # written — nothing to mistake later for a real result.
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
            # Surface to the UI whether the response used real web search
            # (high-quality, real-time data + citations) or fell back to
            # training-data-only (stale + no citations).
            "web_search_used": web_search_used,
        }
        return llm_resp, output
