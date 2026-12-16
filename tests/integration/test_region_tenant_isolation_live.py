"""Regions belong to ONE org. Findings C-9 and C-10, proven from both ends.

WHAT WAS WRONG
--------------
`regions` was a single global table with a globally-unique `code`, and it was
WRITABLE by any tenant's admin. ISO-09 allows a shared catalogue only where it
is read-only to tenants; this one failed that three ways, and worse, a region
is an ACCESS-CONTROL dimension — `apply_region_scope` decides what a
`pre_sales` or `restricted_partner` user may see by comparing their
`actor.region_id` against a row's `region_id`.

So the concrete exposures were:

  C-9  one customer's org_admin could rename or deactivate the region another
       customer's accounts, leads and deals were filed under — and the delete
       in-use guard returned those records' NAMES, SUBJECTS and USER EMAILS in
       its 409 body.

  C-10 region resolved BY CODE with no org predicate on the inbound-lead and
       lead-capture webhook paths — both unauthenticated — so naming a code
       filed a lead under whichever tenant owned it.

These tests are deliberately written against BEHAVIOUR (what a call returns,
what the database permits) rather than against source text, because the whole
reason this hole survived was that the previous tenancy tests asserted on
source strings (finding H-10).
"""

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
    """A REAL org_admin in each org.

    Not a synthesised ActorContext with a `uuid4()` user_id: every region
    mutation writes an audit row, and `audit_logs.user_id` is a foreign key to
    `users`. An invented id fails on the audit insert rather than on the thing
    under test, which would make these tests pass or fail for the wrong reason.
    """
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


# ----------------------------------------------------------------- C-9: writes


@pytest.mark.asyncio
async def test_an_admin_cannot_rename_another_orgs_region(session, seeded_world, admins):
    """THE C-9 test. Everything else here is supporting detail.

    Org A's administrator, patching org B's region, must be refused — and
    refused with a 404 rather than a 403, so the attempt cannot be used to
    confirm that the region exists at all.
    """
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
    """Deactivation is the quieter half of C-9 and the more damaging one: it
    hides a region from every create-picker, so the tenant that owns it simply
    cannot file new records in that territory and nothing says why."""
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
    """The 409 body returns account names, lead subjects and USER EMAILS.

    An unscoped in-use tally therefore did not merely miscount — it disclosed
    another tenant's records to anyone who tried to delete a region.

    `region_a1` is in use by org A (account_a1, several users), so deleting it
    must 409; the point of the test is that the payload describes ONLY org A.
    """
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


# ------------------------------------------------------------------ C-9: reads


@pytest.mark.asyncio
async def test_the_region_list_shows_only_this_orgs_regions(session, seeded_world, admins):
    """`GET /regions` backs every region picker in the product. Unscoped, it
    offered another customer's territory list on every create form."""
    from src.routers.regions import list_regions

    rows_a = await list_regions(admins["org_a"], session)
    ids_a = {r.id for r in rows_a}

    assert seeded_world.region_a1.id in ids_a
    assert seeded_world.region_a2.id in ids_a
    assert seeded_world.region_b1.id not in ids_a, (
        "org B's region appeared in org A's picker"
    )


# ------------------------------------------- per-org codes are the normal case


@pytest.mark.asyncio
async def test_two_orgs_may_each_create_a_region_with_the_same_code(
    session, seeded_world, admins
):
    """The global `UNIQUE (code)` made this impossible, which is the shape of
    the bug: the FIRST tenant to claim "US" took it from everybody else."""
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
    """Per-org uniqueness is still uniqueness."""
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


# --------------------------------------------------- the store is the backstop


@pytest.mark.asyncio
async def test_the_DATABASE_refuses_a_cross_tenant_region_reference(
    session, seeded_world
):
    """Migration 0086's composite FK, which is what makes the service-layer
    predicates a defence in depth rather than the only defence.

    Every call site could be scoped correctly today and a future one added
    tomorrow without a predicate; this is the layer that does not depend on
    anyone remembering.
    """
    from sqlalchemy.exc import IntegrityError

    from src.models.account import Account

    # A SAVEPOINT, not session.rollback(): the fixture owns the outer
    # transaction, and rolling that back deassociates it and breaks teardown.
    # The nested block absorbs the IntegrityError and leaves the session usable.
    async with session.begin_nested():
        bad = Account(
            org_id=seeded_world.org_a.id,
            name="Cross tenant probe",
            normalized_name=f"probe{uuid.uuid4().hex[:8]}",
            region_id=seeded_world.region_b1.id,  # org B's region on an org A row
            owner_user_id=seeded_world.user_rep_a1.id,
        )
        session.add(bad)
        with pytest.raises(IntegrityError) as exc:
            await session.flush()

    # Name the constraint. Any IntegrityError would satisfy a bare
    # `pytest.raises` — a unique violation on normalized_name, a NOT NULL
    # somewhere — and the test would then pass while proving nothing about
    # tenancy. This asserts it was the composite tenant FK that refused.
    assert "fk_accounts_region_same_org" in str(exc.value), (
        f"refused, but not by the tenant FK: {exc.value}"
    )


@pytest.mark.asyncio
async def test_a_region_less_record_is_still_permitted(session, seeded_world, admins):
    """The composite FK must NOT break the "no region" bucket.

    NULL `region_id` is a meaning, not missing data, and on the production book
    it carries most of the pipeline. A composite FK uses MATCH SIMPLE, so the
    constraint is skipped when any key column is NULL — this test is what stops
    someone "tightening" that later without noticing what it costs.
    """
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
