"""AI model configuration routes — ADR-010 Phase 2.

Admin-only (org_admin / super_admin), enforced in the service so the rule
holds no matter who calls it. The API key is write-only by construction:
every read returns `api_key_masked`, and no endpoint here can return the
plaintext.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, Field

from src.core.deps import CurrentActor, DbSession
from src.services.llm_config_service import LlmConfigService

router = APIRouter(prefix="/api/v1/llm-config", tags=["llm-config"])


class LlmConfigSaveRequest(BaseModel):
    provider_kind: str = Field(description="default | claude | openai_compat")
    base_url: str = ""
    #: Omit to keep the stored key; "" to clear it. Never echoed back.
    api_key: str | None = None
    default_model: str = ""
    embedding_model: str = ""
    routes: dict[str, str] = Field(default_factory=dict)
    enabled: bool | None = None


@router.get("", response_model=dict)
async def get_config(actor: CurrentActor, session: DbSession) -> dict[str, Any]:
    """Current configuration, with the key masked."""
    return await LlmConfigService(session, actor).get()


@router.get("/catalog", response_model=dict)
async def get_catalog(actor: CurrentActor, session: DbSession) -> dict[str, Any]:
    """The models an admin may choose, and the routing classes.

    Curated deliberately: with no behavioural evals in place, free-text model
    entry would let one setting silently degrade every agent.
    """
    LlmConfigService(session, actor)._require_admin("view")
    return LlmConfigService.catalog()


@router.put("", response_model=dict)
async def save_config(
    actor: CurrentActor, session: DbSession, body: LlmConfigSaveRequest
) -> dict[str, Any]:
    svc = LlmConfigService(session, actor)
    out = await svc.save(
        provider_kind=body.provider_kind,
        base_url=body.base_url,
        api_key=body.api_key,
        default_model=body.default_model,
        embedding_model=body.embedding_model,
        routes=body.routes,
        enabled=body.enabled,
    )
    await session.commit()
    return out


@router.post("/test", response_model=dict)
async def test_connection(actor: CurrentActor, session: DbSession) -> dict[str, Any]:
    """Really call the configured endpoint and report what happened.

    Returns `{ok, message}` rather than raising: a failed connection is a
    result the admin needs to read, not a stack trace.
    """
    svc = LlmConfigService(session, actor)
    out = await svc.test_connection()
    await session.commit()
    return out
