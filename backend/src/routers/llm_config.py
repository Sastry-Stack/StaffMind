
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
    api_key: str | None = None
    default_model: str = ""
    embedding_model: str = ""
    routes: dict[str, str] = Field(default_factory=dict)
    enabled: bool | None = None


@router.get("", response_model=dict)
async def get_config(actor: CurrentActor, session: DbSession) -> dict[str, Any]:
    return await LlmConfigService(session, actor).get()


@router.get("/catalog", response_model=dict)
async def get_catalog(actor: CurrentActor, session: DbSession) -> dict[str, Any]:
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
    svc = LlmConfigService(session, actor)
    out = await svc.test_connection()
    await session.commit()
    return out
