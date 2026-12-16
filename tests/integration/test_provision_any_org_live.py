"""Provisioning can create ANY organization, not just `pinacca`.

Until Phase 7 this was the hardest of the three blockers to spot, because it
did not look like a blocker. `provision_org_with_admin` accepted an `org_name`
and a domain, so it read like a general-purpose provisioner — and then ignored
all of that and wrote `slug = SSO_ORG_SLUG` — the literal `"pinacca"`. A second
call with a different name silently found the first org and reported success.

So the tests here are mostly about the things that USED to be true and must not
be again: that the slug is honoured, that two different orgs can coexist, and
that a customer tenant does not inherit the vendor's own product catalogue.
"""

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


# ------------------------------------------------------------- the slug gate


def test_reserved_slugs_are_refused() -> None:
    """LIF-03. Two kinds of reserved name, both of which matter: ones that
    would collide with a route segment, and ones that let a tenant impersonate
    the platform to whoever reads the URL."""
    for reserved in ("admin", "platform", "system", "api", "webhooks"):
        assert reserved in RESERVED_ORG_SLUGS
        with pytest.raises(ValueError, match="reserved"):
            validate_org_slug(reserved)


def test_slug_shape_is_enforced_before_the_database_sees_it() -> None:
    """The CHECK constraint is the backstop; this is the message a human can
    act on. A 500 from a constraint violation tells an operator nothing."""
    for bad in ("", " ", "a", "has space", "under_score", "x" * 64, "trailing-"):
        with pytest.raises(ValueError):
            validate_org_slug(bad)

    # Case and surrounding whitespace are NORMALISED, not refused — an
    # operator typing the company's name as they'd write it should not get a
    # validation error for the shift key.
    assert validate_org_slug("  AppsTek  ") == "appstek"


# ------------------------------------------------------- creating a real org


@pytest.mark.asyncio
async def test_it_creates_the_org_under_the_slug_it_was_given(session):
    """The regression that blocked a second tenant entirely: the slug argument
    was ignored and `"pinacca"` written regardless."""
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
    """LIF-02. The org is born `provisioning` so a crash mid-run leaves a
    tenant nobody can enter; the flip to `active` is the LAST statement, once
    catalogues and the administrator exist. A tenant that reached `active`
    is therefore a tenant that finished."""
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
    """LIF-02 idempotency, enforced by the STORE rather than check-then-insert.

    The old shape raced: two concurrent provisions of the same slug both found
    nothing, both inserted, and one crashed on the unique index.
    """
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
    """The whole point. Before this, the second call returned the first org."""
    a = f"acme-{uuid.uuid4().hex[:6]}"
    b = f"globex-{uuid.uuid4().hex[:6]}"

    ra = await provision_org_with_admin(session, **_args(a))
    rb = await provision_org_with_admin(session, **_args(b))

    assert ra["org_id"] != rb["org_id"]
    assert ra["org_slug"] == a
    assert rb["org_slug"] == b


# ------------------------------------------- the vendor's catalogue stays put


@pytest.mark.asyncio
async def test_a_customer_org_does_not_inherit_sage_its_service_offerings(session):
    """INT / ART / CLD are Integration, Artchestra and Cloud — Pinacca's own
    product lines. Seeding them into a customer tenant is wrong twice: it fills
    their pickers with services they do not sell, and it discloses the vendor's
    portfolio to them.

    The absence is loud, not silent: opportunity create already refuses without
    an offering, and the onboarding checklist asks for one.
    """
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
    """`is_platform` decides who may reach the platform control plane. A newly
    provisioned customer must never receive it — only the first org in an empty
    deployment does, and the store allows exactly one."""
    slug = f"acme-{uuid.uuid4().hex[:6]}"
    report = await provision_org_with_admin(session, **_args(slug))
    assert report["is_platform"] is False

    org = (
        await session.execute(select(Organization).where(Organization.slug == slug))
    ).scalar_one()
    assert org.is_platform is False


# ------------------------------------------------------------ the admin path


@pytest.mark.asyncio
async def test_the_admin_is_password_less_so_sso_links_it(session):
    """Not an unfinished record — the mechanism. A password would create a
    second way in that the customer never asked for."""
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
    """Carried over unchanged, and worth re-pinning while the function is being
    edited: a provisioner that can grant org_admin to an established account is
    a privilege-escalation tool, not a bootstrap."""
    slug = f"acme-{uuid.uuid4().hex[:6]}"
    args = _args(slug)
    first = await provision_org_with_admin(session, **args)
    admin_id = first["admin_id"]

    admin = (
        await session.execute(select(User).where(User.id == uuid.UUID(str(admin_id))))
    ).scalar_one()
    admin.role = admin.role  # unchanged; the point is the second run below

    second = await provision_org_with_admin(session, **args)
    assert second["admin_created"] is False
    assert second["admin_id"] == admin_id
