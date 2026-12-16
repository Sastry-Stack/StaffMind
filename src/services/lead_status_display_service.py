"""Lead status display defaults — lazy bootstrap.

Mirrors `lead_source_service.ensure_default_lead_sources`. Migration 0010
seeds the six display rows for orgs that existed WHEN it ran, but a NEW org
(created after that migration, or via a future provisioning path) starts with
an EMPTY `lead_statuses_display` table — which left the Settings → Lead
Statuses tab blank and, worse, told the admin to "re-run a seed migration"
(which they can't). This self-heals the same way lead sources do: the first
read provisions the standard six statuses so the Leads page + Settings tab
work out of the box. Admins can then relabel / recolor / reorder / toggle.

The `code` set is locked to the `LeadStatus` enum (RD lead lifecycle) — these
rows are display config over enum values, never new statuses. Icons are left
blank on purpose: the app is de-emojified and renders status via the color
chip, not a glyph.
"""

from __future__ import annotations

import uuid

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from src.models.lead_status_display import LeadStatusDisplay

# Order is sort_order. Matches migration 0010 (labels + colors) MINUS the
# emoji icons, which are intentionally dropped (de-emojify). show_as_kpi_card
# stays False — the Leads page leads with the qualification funnel, and the
# per-status deck is opt-in from Settings.
DEFAULT_LEAD_STATUSES: list[dict[str, object]] = [
    {"code": "new",                "label": "New",          "color": "info",        "sort_order": 1},
    {"code": "attempting_contact", "label": "Contacting",   "color": "warning",     "sort_order": 2},
    {"code": "engaged",            "label": "Engaged",      "color": "warning",     "sort_order": 3},
    {"code": "qualified",          "label": "Qualified",    "color": "success",     "sort_order": 4},
    {"code": "converted",          "label": "Promoted",     "color": "primary",     "sort_order": 5},
    {"code": "disqualified",       "label": "Disqualified", "color": "destructive", "sort_order": 6},
]


async def ensure_default_lead_statuses(session: AsyncSession, org_id: uuid.UUID) -> int:
    """Seed the six standard lead status display rows for `org_id` iff it has
    none. Returns the number of rows inserted (0 when the org already had
    rows). Safe to call on every /lead-statuses read.
    """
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
        # Race-safe: a concurrent first-read on the same empty org can't
        # create duplicates (unique on org_id+code).
        .on_conflict_do_nothing(index_elements=["org_id", "code"])
    )
    await session.execute(stmt)
    return len(DEFAULT_LEAD_STATUSES)
