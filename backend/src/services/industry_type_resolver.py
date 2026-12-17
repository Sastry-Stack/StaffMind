
from __future__ import annotations

import uuid
from collections.abc import Iterable

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.models.industry_type import IndustryType

_MAX_NAME = 100


async def resolve_industry_type_id(
    session: AsyncSession, named: str | None
) -> uuid.UUID | None:
    wanted = (named or "").strip()[:_MAX_NAME]
    if not wanted:
        return None
    found = (
        await session.execute(
            select(IndustryType)
            .where(func.lower(IndustryType.name) == wanted.lower())
            .limit(1)
        )
    ).scalar_one_or_none()
    if found is not None:
        return found.id
    row = IndustryType(name=wanted, is_active=True)
    session.add(row)
    await session.flush()
    return row.id


async def industry_name(
    session: AsyncSession, industry_type_id: uuid.UUID | None
) -> str | None:
    if not industry_type_id:
        return None
    return (
        await session.execute(
            select(IndustryType.name).where(IndustryType.id == industry_type_id)
        )
    ).scalar_one_or_none()


async def industry_names(
    session: AsyncSession, ids: Iterable[uuid.UUID | None]
) -> dict[uuid.UUID, str]:
    wanted = {i for i in ids if i}
    if not wanted:
        return {}
    rows = (
        await session.execute(
            select(IndustryType.id, IndustryType.name).where(IndustryType.id.in_(wanted))
        )
    ).all()
    return {r[0]: r[1] for r in rows}
