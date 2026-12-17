
from __future__ import annotations

from typing import Any

import structlog

from src.core.exceptions import DegradedMode
from src.services.llm_config_service import load_org_llm_settings
from src.services.llm_routing import parse_routes, resolve_model

log = structlog.get_logger(__name__)


async def resolve_llm_settings(session, actor) -> dict[str, Any] | None:
    org_id = getattr(actor, "org_id", None)
    if org_id is None:
        return None
    try:
        return await load_org_llm_settings(session, org_id)
    except Exception as exc:
        log.warning("llm_resolver.load_failed", error=str(exc))
        return None


async def resolve_model_for(session, actor, agent_id: str | None) -> str | None:
    settings = await resolve_llm_settings(session, actor)
    if not settings:
        return None
    routes = settings.get("routes") or {}
    if isinstance(routes, str):
        routes = parse_routes(routes)
    return resolve_model(agent_id, routes, settings.get("default_model") or "") or None


async def resolve_llm_client(session, actor, agent_id: str | None = None):
    from src.integrations.llm import get_llm_client

    settings = await resolve_llm_settings(session, actor)
    provider = (settings or {}).get("provider_kind") or "default"

    if not settings or provider == "default":
        return get_llm_client()

    api_key = (settings.get("api_key") or "").strip()
    if not api_key:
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
