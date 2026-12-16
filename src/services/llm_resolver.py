"""Resolve which model/provider an agent actually uses — ADR-010 Phase 2.

This module is the difference between a settings screen that *works* and one
that merely *looks* like it works. A prior audit found agent-governance knobs
in this product that were display-only; the acceptance test for Phase 2 is
that changing a setting changes the model an agent runs on, provably.

Resolution order:

    per-agent route  →  class route  →  org default model
                     →  platform default (env)  →  the built-in default

An org with no ENABLED configuration resolves to `None`, which means "behave
exactly as you did before this table existed". That is the safe default and
the rollback.
"""

from __future__ import annotations

from typing import Any

import structlog

from src.core.exceptions import DegradedMode
from src.services.llm_config_service import load_org_llm_settings
from src.services.llm_routing import parse_routes, resolve_model

log = structlog.get_logger(__name__)


async def resolve_llm_settings(session, actor) -> dict[str, Any] | None:
    """The org's enabled AI configuration, or None to use the platform default.

    Never raises: a broken row must not take an agent down mid-run. If the
    lookup fails for any reason we log and fall back to the platform default,
    which is the behaviour the platform had before Phase 2.
    """
    org_id = getattr(actor, "org_id", None)
    if org_id is None:
        return None
    try:
        return await load_org_llm_settings(session, org_id)
    except Exception as exc:  # never break an agent over a config row
        log.warning("llm_resolver.load_failed", error=str(exc))
        return None


async def resolve_model_for(session, actor, agent_id: str | None) -> str | None:
    """The model this agent should use, honouring org routes.

    Returns None when the org has no enabled configuration — the caller then
    leaves the adapter's own default in place.
    """
    settings = await resolve_llm_settings(session, actor)
    if not settings:
        return None
    routes = settings.get("routes") or {}
    if isinstance(routes, str):  # tolerate a string form, same as env config
        routes = parse_routes(routes)
    return resolve_model(agent_id, routes, settings.get("default_model") or "") or None


async def resolve_llm_client(session, actor, agent_id: str | None = None):
    """An LLM client configured for THIS org, or the platform client.

    THREE DEFECTS THIS FUNCTION USED TO HAVE
    ----------------------------------------
    1. It returned the org's client ONLY for `provider_kind == "openai_compat"`.
       An org that chose **claude** — a declared, supported kind, offered in the
       settings screen — and typed in its own API key was silently run on the
       PLATFORM's key. The screen said one thing and the code did another, which
       is exactly what this module's docstring says it exists to prevent
       (AI-05).

    2. An incomplete configuration fell THROUGH to the platform key rather than
       failing. The reasoning — "better than failing every agent with a cryptic
       error" — is right single-tenant and wrong pooled: it means a tenant whose
       key is wrong quietly spends the vendor's budget under the vendor's
       vendor relationship.

    3. The client it returned was never wrapped in `ObservedLLMClient`, so
       precisely the orgs that supplied their own key produced NO per-tenant
       spend records. OBS-07 metering depends on that wrap.
    """
    from src.integrations.llm import get_llm_client

    settings = await resolve_llm_settings(session, actor)
    provider = (settings or {}).get("provider_kind") or "default"

    # An org that has not chosen a provider uses the platform's — explicitly,
    # and recorded as such. This is the one legitimate "use the shared key"
    # path, and it is a decision the org made rather than a fallthrough.
    if not settings or provider == "default":
        return get_llm_client()

    api_key = (settings.get("api_key") or "").strip()
    if not api_key:
        # Fail closed. Previously this fell back to the platform key, which
        # turned "your credential is wrong" into "somebody else is paying".
        log.warning(
            "llm_resolver.incomplete_org_config",
            org_id=str(getattr(actor, "org_id", "")), provider_kind=provider,
        )
        raise DegradedMode(
            "Your organization's AI provider is configured but its API key is "
            "missing or unusable. AI features are unavailable until it is fixed."
        )

    routes = settings.get("routes") or {}
    if isinstance(routes, str):
        routes = parse_routes(routes)
    model = resolve_model(agent_id, routes, settings.get("default_model") or "")

    if provider == "claude":
        from src.integrations.llm.claude_adapter import ClaudeLLMClient

        client = ClaudeLLMClient(
            api_key=api_key,
            model=model or settings.get("default_model") or None,
        )
    elif provider == "openai_compat":
        base_url = (settings.get("base_url") or "").strip()
        if not base_url:
            log.warning(
                "llm_resolver.incomplete_org_config",
                org_id=str(getattr(actor, "org_id", "")), provider_kind=provider,
            )
            raise DegradedMode(
                "Your organization's AI gateway is configured but its base URL "
                "is missing. AI features are unavailable until it is fixed."
            )
        from src.integrations.llm.openai_compat_adapter import OpenAICompatLLMClient

        client = OpenAICompatLLMClient(
            base_url=base_url,
            api_key=api_key,
            model=model or settings.get("default_model") or "gpt-4o-mini",
            embedding_model=settings.get("embedding_model") or "text-embedding-3-small",
        )
    else:
        log.warning("llm_resolver.unknown_provider_kind", provider_kind=provider)
        return get_llm_client()

    return client
