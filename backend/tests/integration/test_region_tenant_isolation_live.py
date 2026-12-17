
from __future__ import annotations

import uuid

import pytest
import pytest_asyncio
from sqlalchemy import select

from src.core.exceptions import Conflict, NotFound
from src.models.region import Region
from src.models.user import User, UserRole
from src.schemas.region import RegionCreate, RegionUpdate

pytestmark = pytest.mark.integration


@pytest_asyncio.fixture
async def admins(session, seeded_world):
    from src.services.base import ActorContext

    made = {}
    for org_attr, region in (
        ("org_a", seeded_world.region_a1),
        ("org_b", seeded_world.region_b1),
    ):
        org = getattr(seeded_world, org_attr)
        u = User(
            org_id=org.id,
            email=f"admin-{uuid.uuid4().hex[:8]}@example.test",
            first_name="Org",
            last_name="Admin",
            role=UserRole.ORG_ADMIN,
            region_id=region.id,
            is_active=True,
        )
        session.add(u)
        made[org_attr] = u
    await session.flush()

    return {
        k: ActorContext(
            org_id=u.org_id, user_id=u.id, role="org_admin",
            region_id=u.region_id, is_restricted_partner=False,
        )
        for k, u in made.items()
    }


@pytest.mark.asyncio
async def test_an_admin_cannot_rename_another_orgs_region(session, seeded_world, admins):
    from src.routers.regions import update_region

    actor_a = admins["org_a"]

    with pytest.raises(NotFound):
        await update_region(
            actor_a, session, seeded_world.region_b1.id,
            RegionUpdate(name="Renamed by the wrong tenant"),
        )

    await session.refresh(seeded_world.region_b1)
    assert seeded_world.region_b1.name == "B-Region-1", (
        "org B's region was renamed by org A's admin"
    )


@pytest.mark.asyncio
async def test_an_admin_cannot_deactivate_another_orgs_region(session, seeded_world, admins):
    from src.routers.regions import update_region

    actor_a = admins["org_a"]

    with pytest.raises(NotFound):
        await update_region(
            actor_a, session, seeded_world.region_b1.id, RegionUpdate(is_active=False)
        )

    await session.refresh(seeded_world.region_b1)
    assert seeded_world.region_b1.is_active is True


@pytest.mark.asyncio
async def test_an_admin_cannot_delete_another_orgs_region(session, seeded_world, admins):
    from src.routers.regions import delete_region

    actor_a = admins["org_a"]

    with pytest.raises(NotFound):
        await delete_region(actor_a, session, seeded_world.region_b1.id)

    still_there = (
        await session.execute(
            select(Region.id).where(Region.id == seeded_world.region_b1.id)
        )
    ).scalar_one_or_none()
    assert still_there is not None


@pytest.mark.asyncio
async def test_the_in_use_guard_does_not_count_or_name_another_orgs_records(
    session, seeded_world, admins
):
    from src.routers.regions import delete_region

    actor_a = admins["org_a"]

    with pytest.raises(Conflict) as exc:
        await delete_region(actor_a, session, seeded_world.region_a1.id)

    details = getattr(exc.value, "details", {}) or {}
    samples = details.get("affected_samples", {})
    labels = {
        s["label"] for per_entity in samples.values() for s in per_entity
    }
    assert labels, "the guard returned no samples, so this proves nothing"
    assert "B1 Inc" not in labels, "another org's account name leaked into the 409"


@pytest.mark.asyncio
async def test_the_region_list_shows_only_this_orgs_regions(session, seeded_world, admins):
    from src.routers.regions import list_regions

    rows_a = await list_regions(admins["org_a"], session)
    ids_a = {r.id for r in rows_a}

    assert seeded_world.region_a1.id in ids_a
    assert seeded_world.region_a2.id in ids_a
    assert seeded_world.region_b1.id not in ids_a, (
        "org B's region appeared in org A's picker"
    )


@pytest.mark.asyncio
async def test_two_orgs_may_each_create_a_region_with_the_same_code(
    session, seeded_world, admins
):
    from src.routers.regions import create_region

    code = f"Z{uuid.uuid4().hex[:3].upper()}"

    made_a = await create_region(
        admins["org_a"], session,
        RegionCreate(name="A's territory", code=code, default_currency="USD"),
    )
    made_b = await create_region(
        admins["org_b"], session,
        RegionCreate(name="B's territory", code=code, default_currency="USD"),
    )
    await session.flush()

    assert made_a.id != made_b.id
    assert made_a.code == made_b.code == code


@pytest.mark.asyncio
async def test_a_duplicate_code_within_ONE_org_is_still_refused(
    session, seeded_world, admins
):
    from src.routers.regions import create_region

    code = f"Z{uuid.uuid4().hex[:3].upper()}"
    actor_a = admins["org_a"]

    await create_region(
        actor_a, session,
        RegionCreate(name="First", code=code, default_currency="USD"),
    )
    await session.flush()

    with pytest.raises(Conflict):
        await create_region(
            actor_a, session,
            RegionCreate(name="Second", code=code, default_currency="USD"),
        )


@pytest.mark.asyncio
async def test_a_created_region_belongs_to_its_creators_org(session, seeded_world, admins):
    from src.routers.regions import create_region

    made = await create_region(
        admins["org_b"], session,
        RegionCreate(name="B only", code=f"Z{uuid.uuid4().hex[:3].upper()}",
                     default_currency="USD"),
    )
    await session.flush()

    row = (
        await session.execute(select(Region).where(Region.id == made.id))
    ).scalar_one()
    assert row.org_id == seeded_world.org_b.id


@pytest.mark.asyncio
async def test_the_DATABASE_refuses_a_cross_tenant_region_reference(
    session, seeded_world
):
    from sqlalchemy.exc import IntegrityError

    from src.models.account import Account

    async with session.begin_nested():
        bad = Account(
            org_id=seeded_world.org_a.id,
            name="Cross tenant probe",
            normalized_name=f"probe{uuid.uuid4().hex[:8]}",
            region_id=seeded_world.region_b1.id,
            owner_user_id=seeded_world.user_rep_a1.id,
        )
        session.add(bad)
        with pytest.raises(IntegrityError) as exc:
            await session.flush()

    assert "fk_accounts_region_same_org" in str(exc.value), (
        f"refused, but not by the tenant FK: {exc.value}"
    )


@pytest.mark.asyncio
async def test_a_region_less_record_is_still_permitted(session, seeded_world, admins):
    from src.models.account import Account

    ok = Account(
        org_id=seeded_world.org_a.id,
        name="No region probe",
        normalized_name=f"probe{uuid.uuid4().hex[:8]}",
        region_id=None,
        owner_user_id=seeded_world.user_rep_a1.id,
    )
    session.add(ok)
    await session.flush()
    assert ok.id is not None
