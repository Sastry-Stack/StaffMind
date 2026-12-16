"""Live-Postgres tests — org provisioning (never-empty catalogs).

A fresh org / fresh database must not dead-end: regions (global) are required
for login, and lead sources / statuses / service offerings drive capture and
opportunity flows. `org_provisioning_service` lazily + idempotently seeds the
minimal defaults; these tests pin the seed sets, the idempotency, and that the
orchestrator fills every catalog.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import func, select, update

from src.models.lead_source import LeadSource
from src.models.organization import Organization
from src.models.lead_status_display import LeadStatusDisplay
from src.models.region import Region
from src.models.service_offering import ServiceOffering
from src.services.org_provisioning_service import (
    DEFAULT_REGIONS,
    DEFAULT_SERVICE_OFFERINGS,
    ensure_default_regions,
    ensure_default_service_offerings,
    ensure_org_bootstrap,
)

pytestmark = pytest.mark.integration


async def _count(session, model, *where) -> int:
    stmt = select(func.count()).select_from(model)
    for w in where:
        stmt = stmt.where(w)
    return (await session.execute(stmt)).scalar_one()


async def _count_for_org(session, model, org_id) -> int:
    """Count rows of a tenant-scoped model for ONE org.

    Regions became org-scoped in Phase 11a, so a whole-table count no longer
    answers any question a test actually has — it conflates this org's rows
    with every other tenant's.
    """
    return await _count(session, model, model.org_id == org_id)


@pytest.mark.asyncio
async def test_seeds_default_regions_when_the_ORG_has_none(session, seeded_world):
    """Phase 11a: the emptiness probe is per-ORG, not per-table.

    These assertions used to count the whole `regions` table, which only
    worked while there was one tenant. They now scope to an org — and that is
    not a cosmetic test edit, it is the defect: the old probe counted globally,
    so once org #1 had seeded, EVERY org created afterwards got zero regions
    and silently inherited org #1's territories.
    """
    org_id = seeded_world.org_b.id
    before = await _count_for_org(session, Region, org_id)
    assert before > 0, "seeded_world gives org_b a region of its own"

    # An org that already has regions is left alone...
    assert await ensure_default_regions(session, org_id) == 0

    # ...while a brand-new org gets the full default set, even though the
    # table is very much not empty.
    fresh = Organization(name="Fresh Co", slug=f"fresh-{uuid.uuid4().hex[:8]}")
    session.add(fresh)
    await session.flush()

    inserted = await ensure_default_regions(session, fresh.id)
    await session.flush()
    assert inserted == len(DEFAULT_REGIONS)

    codes = {
        c for (c,) in (
            await session.execute(
                select(Region.code).where(Region.org_id == fresh.id)
            )
        ).all()
    }
    assert codes == {d["code"] for d in DEFAULT_REGIONS}
    # "US" MUST exist — the SSO auth path defaults new users to it.
    assert "US" in codes


@pytest.mark.asyncio
async def test_two_orgs_may_each_own_a_region_with_the_same_code(session):
    """`code` is unique PER ORG now. Two customers both operating a "US" is
    the normal case, and the old global unique made it impossible."""
    a = Organization(name="Org One", slug=f"one-{uuid.uuid4().hex[:8]}")
    b = Organization(name="Org Two", slug=f"two-{uuid.uuid4().hex[:8]}")
    session.add_all([a, b])
    await session.flush()

    assert await ensure_default_regions(session, a.id) == len(DEFAULT_REGIONS)
    assert await ensure_default_regions(session, b.id) == len(DEFAULT_REGIONS)
    await session.flush()

    for org in (a, b):
        got = {
            c for (c,) in (
                await session.execute(
                    select(Region.code).where(Region.org_id == org.id)
                )
            ).all()
        }
        assert "US" in got


@pytest.mark.asyncio
async def test_regions_seed_idempotent(session):
    org = Organization(name="Idem Co", slug=f"idem-{uuid.uuid4().hex[:8]}")
    session.add(org)
    await session.flush()

    first = await ensure_default_regions(session, org.id)
    await session.flush()
    second = await ensure_default_regions(session, org.id)  # no-op
    await session.flush()
    assert first == len(DEFAULT_REGIONS)
    assert second == 0
    assert await _count_for_org(session, Region, org.id) == len(DEFAULT_REGIONS)


async def _make_platform(session, org) -> None:
    """Move platform authority onto `org` for the duration of a test.

    The unique index allows exactly one holder, so the current one must be
    released first. This is the realistic shape: migration 0079 backfilled the
    flag onto the vendor's own org, and it is never vacant in practice.
    """

    await session.execute(
        update(Organization).where(Organization.is_platform.is_(True)).values(is_platform=False)
    )
    await session.flush()
    org.is_platform = True
    await session.flush()


@pytest.mark.asyncio
async def test_seeds_default_service_offerings_for_the_PLATFORM_org(session, seeded_world):
    """DEFAULT_SERVICE_OFFERINGS is INT / ART / CLD — Integration, Artchestra,
    Cloud. Those are the VENDOR's product lines, and this test used to assert
    they were seeded into any org at all.

    That was correct while one org existed and is wrong the moment a customer
    has a tenant: it fills their pickers with services they do not sell and
    discloses the vendor's portfolio to them. So the defaults now follow the
    platform org, and this test asserts the narrower contract.
    """
    org = seeded_world.org_a
    await _make_platform(session, org)
    assert await _count(session, ServiceOffering, ServiceOffering.org_id == org.id) == 0

    inserted = await ensure_default_service_offerings(session, org.id)
    await session.flush()

    assert inserted == len(DEFAULT_SERVICE_OFFERINGS)
    rows = (
        await session.execute(
            select(ServiceOffering).where(ServiceOffering.org_id == org.id)
        )
    ).scalars().all()
    assert {r.code for r in rows} == {d["code"] for d in DEFAULT_SERVICE_OFFERINGS}
    assert all(r.is_active for r in rows)


@pytest.mark.asyncio
async def test_a_customer_org_gets_NO_default_service_offerings(session, seeded_world):
    """The other half, and the one that matters for AppsTek."""
    org = seeded_world.org_b
    assert org.is_platform is False

    inserted = await ensure_default_service_offerings(session, org.id)
    await session.flush()

    assert inserted == 0
    assert await _count(session, ServiceOffering, ServiceOffering.org_id == org.id) == 0


@pytest.mark.asyncio
async def test_service_offerings_idempotent(session, seeded_world):
    org = seeded_world.org_a
    await _make_platform(session, org)
    await ensure_default_service_offerings(session, org.id)
    await session.flush()
    second = await ensure_default_service_offerings(session, org.id)
    await session.flush()
    assert second == 0
    assert await _count(session, ServiceOffering, ServiceOffering.org_id == org.id) == len(
        DEFAULT_SERVICE_OFFERINGS
    )


@pytest.mark.asyncio
async def test_ensure_org_bootstrap_fills_every_catalog(session, seeded_world):
    org = seeded_world.org_a
    # Platform org: this test covers the FULL catalogue set, and service
    # offerings are now seeded for the platform org only.
    await _make_platform(session, org)
    # seeded_world already created regions, so the orchestrator seeds only the
    # org-scoped catalogs; regions reports 0 inserted but is non-empty.
    result = await ensure_org_bootstrap(session, org.id)
    await session.flush()

    assert set(result) == {"regions", "lead_sources", "lead_statuses", "service_offerings"}
    assert result["lead_sources"] > 0
    assert result["lead_statuses"] > 0
    assert result["service_offerings"] == len(DEFAULT_SERVICE_OFFERINGS)

    # Every operational catalog is now non-empty for this org.
    assert await _count(session, Region) > 0
    assert await _count(session, LeadSource, LeadSource.org_id == org.id) > 0
    assert await _count(session, LeadStatusDisplay, LeadStatusDisplay.org_id == org.id) > 0
    assert await _count(session, ServiceOffering, ServiceOffering.org_id == org.id) > 0

    # Second run is a full no-op.
    again = await ensure_org_bootstrap(session, org.id)
    await session.flush()
    assert all(v == 0 for v in again.values())
