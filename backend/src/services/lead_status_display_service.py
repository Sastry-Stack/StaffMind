
from __future__ import annotations

import uuid

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from src.models.lead_status_display import LeadStatusDisplay

DEFAULT_LEAD_STATUSES: list[dict[str, object]] = [
    {"code": "new",                "label": "New",          "color": "info",        "sort_order": 1},
    {"code": "attempting_contact", "label": "Contacting",   "color": "warning",     "sort_order": 2},
    {"code": "engaged",            "label": "Engaged",      "color": "warning",     "sort_order": 3},
    {"code": "qualified",          "label": "Qualified",    "color": "success",     "sort_order": 4},
    {"code": "converted",          "label": "Promoted",     "color": "primary",     "sort_order": 5},
    {"code": "disqualified",       "label": "Disqualified", "color": "destructive", "sort_order": 6},
]


async def ensure_default_lead_statuses(session: AsyncSession, org_id: uuid.UUID) -> int:
    existing = (
        await session.execute(
            select(func.count())
            .select_from(LeadStatusDisplay)
            .where(LeadStatusDisplay.org_id == org_id)
        )
    ).scalar_one()
    if existing:
        return 0

    stmt = (
        pg_insert(LeadStatusDisplay)
        .values([
            {
                "org_id": org_id,
                "code": d["code"],
                "label": d["label"],
                "color": d["color"],
                "icon": None,
                "sort_order": d["sort_order"],
                "show_as_kpi_card": False,
                "is_active": True,
            }
            for d in DEFAULT_LEAD_STATUSES
        ])
        .on_conflict_do_nothing(index_elements=["org_id", "code"])
    )
    await session.execute(stmt)
    return len(DEFAULT_LEAD_STATUSES)
