
from __future__ import annotations

import pytest
from sqlalchemy import select

from src.models.lead import LeadStatus
from src.models.lead_status_display import LeadStatusDisplay
from src.services.lead_status_display_service import (
    DEFAULT_LEAD_STATUSES,
    ensure_default_lead_statuses,
)

pytestmark = pytest.mark.integration


async def _codes(session, org_id) -> set[str]:
    rows = (
        await session.execute(
            select(LeadStatusDisplay).where(LeadStatusDisplay.org_id == org_id)
        )
    ).scalars().all()
    return {r.code for r in rows}


@pytest.mark.asyncio
async def test_seeds_all_standard_statuses(session, seeded_world):
    org = seeded_world.org_a
    assert await _codes(session, org.id) == set()

    inserted = await ensure_default_lead_statuses(session, org.id)
    await session.flush()
    assert inserted == len(DEFAULT_LEAD_STATUSES)

    rows = (
        await session.execute(
            select(LeadStatusDisplay).where(LeadStatusDisplay.org_id == org.id)
        )
    ).scalars().all()
    assert {r.code for r in rows} == {s.value for s in LeadStatus}
    assert len(rows) == len(LeadStatus)
    assert all(r.is_active for r in rows)
    assert all(r.label for r in rows)
    assert all(not r.icon for r in rows)


@pytest.mark.asyncio
async def test_idempotent_no_duplicates(session, seeded_world):
    org = seeded_world.org_a
    await ensure_default_lead_statuses(session, org.id)
    await session.flush()
    second = await ensure_default_lead_statuses(session, org.id)
    await session.flush()
    assert second == 0
    assert await _codes(session, org.id) == {s.value for s in LeadStatus}


@pytest.mark.asyncio
async def test_does_not_clobber_manual_statuses(session, seeded_world):
    org = seeded_world.org_a
    session.add(LeadStatusDisplay(
        org_id=org.id, code=LeadStatus.NEW.value, label="Brand New",
        color="primary", icon=None, sort_order=1,
        show_as_kpi_card=False, is_active=True,
    ))
    await session.flush()

    inserted = await ensure_default_lead_statuses(session, org.id)
    await session.flush()

    rows = (
        await session.execute(
            select(LeadStatusDisplay).where(LeadStatusDisplay.org_id == org.id)
        )
    ).scalars().all()
    assert inserted == 0
    assert len(rows) == 1
    assert rows[0].label == "Brand New"
