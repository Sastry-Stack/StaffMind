"""Email template routes (Email Hub)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Query, status
from sqlalchemy import select

from src.core.deps import CurrentActor, DbSession
from src.models.email_template import EmailTemplate
from src.models.user import User
from src.schemas.email_template import (
    EmailTemplateCreate,
    EmailTemplateResponse,
    EmailTemplateUpdate,
)
from src.services.email_template_service import EmailTemplateService

router = APIRouter(prefix="/api/v1/email-templates", tags=["email-templates"])


async def _to_response(session, templates: list[EmailTemplate]) -> list[EmailTemplateResponse]:
    author_ids = {t.author_user_id for t in templates if t.author_user_id}
    names: dict[uuid.UUID, str] = {}
    if author_ids:
        rows = (
            await session.execute(
                select(User.id, User.first_name, User.last_name).where(User.id.in_(author_ids))
            )
        ).all()
        names = {r[0]: f"{r[1]} {r[2]}".strip() for r in rows}
    out: list[EmailTemplateResponse] = []
    for t in templates:
        resp = EmailTemplateResponse.model_validate(t, from_attributes=True)
        resp.author_name = names.get(t.author_user_id) if t.author_user_id else None
        out.append(resp)
    return out


@router.get("", response_model=list[EmailTemplateResponse])
async def list_templates(
    actor: CurrentActor, session: DbSession,
    category: str | None = Query(default=None), search: str | None = Query(default=None),
) -> list[EmailTemplateResponse]:
    svc = EmailTemplateService(session, actor)
    return await _to_response(session, await svc.list(category=category, search=search))


@router.get("/{template_id}", response_model=EmailTemplateResponse)
async def get_template(actor: CurrentActor, session: DbSession, template_id: uuid.UUID) -> EmailTemplateResponse:
    svc = EmailTemplateService(session, actor)
    return (await _to_response(session, [await svc.get(template_id)]))[0]


@router.post("", response_model=EmailTemplateResponse, status_code=status.HTTP_201_CREATED)
async def create_template(actor: CurrentActor, session: DbSession, body: EmailTemplateCreate) -> EmailTemplateResponse:
    svc = EmailTemplateService(session, actor)
    tpl = await svc.create(name=body.name, category=body.category, subject=body.subject, body=body.body, is_shared=body.is_shared)
    return (await _to_response(session, [tpl]))[0]


@router.patch("/{template_id}", response_model=EmailTemplateResponse)
async def update_template(actor: CurrentActor, session: DbSession, template_id: uuid.UUID, body: EmailTemplateUpdate) -> EmailTemplateResponse:
    svc = EmailTemplateService(session, actor)
    tpl = await svc.update(template_id, name=body.name, category=body.category, subject=body.subject, body=body.body, is_shared=body.is_shared)
    return (await _to_response(session, [tpl]))[0]


@router.delete("/{template_id}", status_code=status.HTTP_204_NO_CONTENT, response_model=None)
async def delete_template(actor: CurrentActor, session: DbSession, template_id: uuid.UUID) -> None:
    svc = EmailTemplateService(session, actor)
    await svc.delete(template_id)
