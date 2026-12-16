"""Knowledge Base routes."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Query, status
from sqlalchemy import select

from src.core.deps import CurrentActor, DbSession
from src.models.knowledge_article import KnowledgeArticle
from src.models.user import User
from src.schemas.knowledge import (
    KnowledgeArticleCreate,
    KnowledgeArticleResponse,
    KnowledgeArticleUpdate,
)
from src.services.knowledge_service import KnowledgeService

router = APIRouter(prefix="/api/v1/knowledge", tags=["knowledge"])


async def _to_response(session, articles: list[KnowledgeArticle]) -> list[KnowledgeArticleResponse]:
    """Batch-resolve author names (one query) and build responses."""
    author_ids = {a.author_user_id for a in articles if a.author_user_id}
    names: dict[uuid.UUID, str] = {}
    if author_ids:
        rows = (
            await session.execute(
                select(User.id, User.first_name, User.last_name).where(User.id.in_(author_ids))
            )
        ).all()
        names = {r[0]: f"{r[1]} {r[2]}".strip() for r in rows}
    out: list[KnowledgeArticleResponse] = []
    for a in articles:
        resp = KnowledgeArticleResponse.model_validate(a, from_attributes=True)
        resp.author_name = names.get(a.author_user_id) if a.author_user_id else None
        out.append(resp)
    return out


@router.get("", response_model=list[KnowledgeArticleResponse])
async def list_articles(
    actor: CurrentActor,
    session: DbSession,
    category: str | None = Query(default=None),
    search: str | None = Query(default=None),
) -> list[KnowledgeArticleResponse]:
    svc = KnowledgeService(session, actor)
    return await _to_response(session, await svc.list(category=category, search=search))


@router.get("/{article_id}", response_model=KnowledgeArticleResponse)
async def get_article(actor: CurrentActor, session: DbSession, article_id: uuid.UUID) -> KnowledgeArticleResponse:
    svc = KnowledgeService(session, actor)
    return (await _to_response(session, [await svc.get(article_id)]))[0]


@router.post("", response_model=KnowledgeArticleResponse, status_code=status.HTTP_201_CREATED)
async def create_article(
    actor: CurrentActor, session: DbSession, body: KnowledgeArticleCreate
) -> KnowledgeArticleResponse:
    svc = KnowledgeService(session, actor)
    art = await svc.create(
        title=body.title, category=body.category, body=body.body,
        tags=body.tags, is_published=body.is_published,
    )
    return (await _to_response(session, [art]))[0]


@router.patch("/{article_id}", response_model=KnowledgeArticleResponse)
async def update_article(
    actor: CurrentActor, session: DbSession, article_id: uuid.UUID, body: KnowledgeArticleUpdate
) -> KnowledgeArticleResponse:
    svc = KnowledgeService(session, actor)
    art = await svc.update(
        article_id,
        title=body.title, category=body.category, body=body.body,
        tags=body.tags, is_published=body.is_published,
    )
    return (await _to_response(session, [art]))[0]


@router.delete("/{article_id}", status_code=status.HTTP_204_NO_CONTENT, response_model=None)
async def delete_article(actor: CurrentActor, session: DbSession, article_id: uuid.UUID) -> None:
    svc = KnowledgeService(session, actor)
    await svc.delete(article_id)
