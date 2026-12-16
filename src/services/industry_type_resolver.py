"""Industry-type resolution — the ONE place a name becomes a catalog row,
and the ONE place an id becomes a display name (UAT fix 2026-08-25).

`Account.industry` used to be a free-text column, so half a dozen call sites
just read or wrote a string. It is now `Account.industry_type_id` (a catalog
FK), which means every one of those sites needs the same two operations:
resolve a NAME to an id (imports, migrations, AI enrichment), and resolve an
id back to a NAME (API responses, search subtitles, workspace payloads).

Both live here exactly once (CLAUDE.md rule 12). A second find-or-create
would be able to drift on the dedup rule — and the dedup rule is the whole
reason this catalog exists instead of the old free-text field.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.models.industry_type import IndustryType

#: The model column is String(100); every writer truncates to it here so no
#: caller has to remember the bound.
_MAX_NAME = 100


async def resolve_industry_type_id(
    session: AsyncSession, named: str | None
) -> uuid.UUID | None:
    """Find-or-create the industry type for `named`, case-insensitively.

    Returns None for a blank/absent name — an industry nobody stated is NULL,
    never an invented value.

    Find-or-CREATE (not find-or-fail) because the catalog is explicitly
    user-extensible and industry is an optional descriptive attribute: an
    unrecognised name must not fail an imported account row or discard an
    approved enrichment run. Case-insensitive so "Healthcare" and
    "healthcare" can never coexist as two rows a user has to choose between.
    """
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
    """Resolve one industry-type id to its display name (None when unset)."""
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
    """Batch-resolve industry-type ids to names (no N+1). Unset ids are
    skipped; the caller `.get()`s what it needs."""
    wanted = {i for i in ids if i}
    if not wanted:
        return {}
    rows = (
        await session.execute(
            select(IndustryType.id, IndustryType.name).where(IndustryType.id.in_(wanted))
        )
    ).all()
    return {r[0]: r[1] for r in rows}
