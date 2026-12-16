"""LLM provider abstraction — D-11 closure via config, not by hard pick.

Spec: ADR-0004 LLM provider choice, §06.19 LLM abstraction.

Public API:
    from src.integrations.llm import get_llm_client, LLMResponse

    client = get_llm_client()    # reads LLM_PROVIDER env
    resp: LLMResponse = await client.complete(
        system="You are…",
        messages=[{"role": "user", "content": "…"}],
        max_tokens=512,
        temperature=0.2,
    )

Iron Rule 8: every adapter raises DegradedMode on failure.
Iron Rule 5: every call returns a confidence + rationale where the
provider exposes one, so HITL gates can use them.
"""

from src.integrations.llm.base import LLMClient, LLMMessage, LLMResponse
from src.integrations.llm.factory import get_llm_client

__all__ = ["LLMClient", "LLMMessage", "LLMResponse", "get_llm_client"]
