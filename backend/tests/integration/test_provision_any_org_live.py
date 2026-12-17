
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import func, select

from src.models.organization import Organization
from src.models.service_offering import ServiceOffering
from src.models.user import User
from src.services.org_provisioning_service import (
    RESERVED_ORG_SLUGS,
    provision_org_with_admin,
    validate_org_slug,
)

pytestmark = pytest.mark.integration


def _args(slug: str, **over):
    base = dict(
        org_slug=slug,
        admin_email=f"admin@{slug}.test",
        admin_first_name="Ada",
        admin_last_name="Lovelace",
        org_name=slug.title(),
        org_domain=f"{slug}.test",
    )
    base.update(over)
    return base


def test_reserved_slugs_are_refused() -> None:
    for reserved in ("admin", "platform", "system", "api", "webhooks"):
        assert reserved in RESERVED_ORG_SLUGS
        with pytest.raises(ValueError, match="reserved"):
            validate_org_slug(reserved)


def test_slug_shape_is_enforced_before_the_database_sees_it() -> None:
    for bad in ("", " ", "a", "has space", "under_score", "x" * 64, "trailing-"):
        with pytest.raises(ValueError):
            validate_org_slug(bad)

    assert validate_org_slug("  AppsTek  ") == "appstek"


@pytest.mark.asyncio
async def test_it_creates_the_org_under_the_slug_it_was_given(session):
    slug = f"acme-{uuid.uuid4().hex[:6]}"
    report = await provision_org_with_admin(session, **_args(slug))

    assert report["org_created"] is True
    assert report["org_slug"] == slug

    org = (
        await session.execute(select(Organization).where(Organization.slug == slug))
    ).scalar_one()
    assert org.name == slug.title()


@pytest.mark.asyncio
async def test_the_org_ends_up_active_not_half_provisioned(session):
    slug = f"acme-{uuid.uuid4().hex[:6]}"
    report = await provision_org_with_admin(session, **_args(slug))

    assert report["status"] == "active"
    org = (
        await session.execute(select(Organization).where(Organization.slug == slug))
    ).scalar_one()
    assert org.status == "active"
    assert org.admits_users is True


@pytest.mark.asyncio
async def test_running_it_twice_creates_one_org_and_one_admin(session):
    slug = f"acme-{uuid.uuid4().hex[:6]}"
    args = _args(slug)

    first = await provision_org_with_admin(session, **args)
    second = await provision_org_with_admin(session, **args)

    assert first["org_created"] is True
    assert second["org_created"] is False
    assert first["org_id"] == second["org_id"]

    orgs = (
        await session.execute(
            select(func.count()).select_from(Organization).where(Organization.slug == slug)
        )
    ).scalar_one()
    assert orgs == 1

    admins = (
        await session.execute(
            select(func.count())
            .select_from(User)
            .where(User.org_id == uuid.UUID(str(first["org_id"])))
            .where(User.email == args["admin_email"])
        )
    ).scalar_one()
    assert admins == 1


@pytest.mark.asyncio
async def test_two_different_orgs_can_coexist(session):
    a = f"acme-{uuid.uuid4().hex[:6]}"
    b = f"globex-{uuid.uuid4().hex[:6]}"

    ra = await provision_org_with_admin(session, **_args(a))
    rb = await provision_org_with_admin(session, **_args(b))

    assert ra["org_id"] != rb["org_id"]
    assert ra["org_slug"] == a
    assert rb["org_slug"] == b


@pytest.mark.asyncio
async def test_a_customer_org_does_not_inherit_sage_its_service_offerings(session):
    slug = f"acme-{uuid.uuid4().hex[:6]}"
    report = await provision_org_with_admin(session, **_args(slug))
    org_id = uuid.UUID(str(report["org_id"]))

    codes = set(
        (
            await session.execute(
                select(ServiceOffering.code).where(ServiceOffering.org_id == org_id)
            )
        ).scalars().all()
    )
    assert codes == set(), (
        f"a customer org was seeded with the vendor's offerings: {sorted(codes)}"
    )


@pytest.mark.asyncio
async def test_platform_authority_is_not_handed_to_a_customer(session):
    slug = f"acme-{uuid.uuid4().hex[:6]}"
    report = await provision_org_with_admin(session, **_args(slug))
    assert report["is_platform"] is False

    org = (
        await session.execute(select(Organization).where(Organization.slug == slug))
    ).scalar_one()
    assert org.is_platform is False


@pytest.mark.asyncio
async def test_the_admin_is_password_less_so_sso_links_it(session):
    slug = f"acme-{uuid.uuid4().hex[:6]}"
    args = _args(slug)
    report = await provision_org_with_admin(session, **args)

    admin = (
        await session.execute(
            select(User).where(User.id == uuid.UUID(str(report["admin_id"])))
        )
    ).scalar_one()
    assert admin.password_hash is None
    assert admin.entra_object_id is None
    assert admin.is_active is True


@pytest.mark.asyncio
async def test_it_still_refuses_to_promote_an_existing_user(session):
    slug = f"acme-{uuid.uuid4().hex[:6]}"
    args = _args(slug)
    first = await provision_org_with_admin(session, **args)
    admin_id = first["admin_id"]

    admin = (
        await session.execute(select(User).where(User.id == uuid.UUID(str(admin_id))))
    ).scalar_one()
    admin.role = admin.role

    second = await provision_org_with_admin(session, **args)
    assert second["admin_created"] is False
    assert second["admin_id"] == admin_id
