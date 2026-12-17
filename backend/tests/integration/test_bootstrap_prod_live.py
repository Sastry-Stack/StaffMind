
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import func, select

from src.models.audit_log import AuditLog
from src.models.organization import Organization
from src.models.region import Region
from src.models.user import User, UserRole
from src.services.org_provisioning_service import (
    provision_org_with_admin,
)

pytestmark = pytest.mark.integration

ADMIN = dict(
    org_slug="pinacca",
    admin_email="First.Admin@ExampleCorp.com",
    admin_first_name="Ada",
    admin_last_name="Lovelace",
    org_name="Example Corp",
    org_domain="examplecorp.com",
)


async def _org(session):
    return (
        await session.execute(
            select(Organization).where(Organization.slug == "pinacca")
        )
    ).scalar_one_or_none()


@pytest.mark.asyncio
async def test_it_creates_the_org_the_sso_path_looks_up_by_name(session):
    report = await provision_org_with_admin(session, **ADMIN)

    org = await _org(session)
    assert org is not None, "SSO would refuse every login without this row"
    assert org.name == "Example Corp"
    assert str(org.id) == report["org_id"]


@pytest.mark.asyncio
async def test_the_admin_has_no_password_because_sso_links_the_row(session):
    await provision_org_with_admin(session, **ADMIN)
    org = await _org(session)

    admin = (
        await session.execute(
            select(User)
            .where(User.org_id == org.id)
            .where(User.email == "first.admin@examplecorp.com")
        )
    ).scalar_one()

    assert admin.role == UserRole.ORG_ADMIN
    assert admin.password_hash is None
    assert admin.entra_object_id is None, (
        "Must be NULL so the first SSO login can link the real identity to it."
    )
    assert admin.is_active and not admin.is_locked
    assert admin.approval_status == "approved", (
        "A pending admin cannot log in, and there is nobody to approve them."
    )
    assert admin.region_id is not None, (
        "A user with no region is invisible under Iron Rule 4."
    )


@pytest.mark.asyncio
async def test_the_email_is_normalised_so_sso_can_match_it(session):
    await provision_org_with_admin(session, **ADMIN)
    org = await _org(session)

    n = (
        await session.execute(
            select(func.count()).select_from(User)
            .where(User.org_id == org.id)
            .where(User.email == "first.admin@examplecorp.com")
        )
    ).scalar_one()
    assert n == 1


@pytest.mark.asyncio
async def test_exactly_one_user_is_created(session):
    await provision_org_with_admin(session, **ADMIN)
    org = await _org(session)

    users = (
        await session.execute(select(User.email).where(User.org_id == org.id))
    ).scalars().all()
    assert users == ["first.admin@examplecorp.com"], users


@pytest.mark.asyncio
async def test_every_catalog_login_and_capture_need_is_populated(session):
    report = await provision_org_with_admin(session, **ADMIN)

    assert set(report["catalogs"]) == {
        "regions", "lead_sources", "lead_statuses", "service_offerings",
    }
    assert (
        await session.execute(select(func.count()).select_from(Region))
    ).scalar_one() > 0


@pytest.mark.asyncio
async def test_running_it_twice_reports_and_changes_nothing(session):
    first = await provision_org_with_admin(session, **ADMIN)
    assert first["org_created"] and first["admin_created"]

    second = await provision_org_with_admin(session, **ADMIN)
    assert second["org_created"] is False
    assert second["admin_created"] is False
    assert second["org_id"] == first["org_id"]
    assert second["admin_id"] == first["admin_id"]
    org = await _org(session)
    assert (
        await session.execute(
            select(func.count()).select_from(User).where(User.org_id == org.id)
        )
    ).scalar_one() == 1


@pytest.mark.asyncio
async def test_it_refuses_to_promote_an_account_that_already_exists(
    session, seeded_world
):
    w = seeded_world
    rep = w.user_rep_a1
    prior_role = rep.role

    org = (
        await session.execute(
            select(Organization).where(Organization.id == w.org_a.id)
        )
    ).scalar_one()
    org.slug = "pinacca"
    await session.flush()

    report = await provision_org_with_admin(
        session, **{**ADMIN, "admin_email": rep.email}
    )

    assert report["admin_created"] is False
    assert report["admin_existing_role"] == prior_role.value
    await session.refresh(rep)
    assert rep.role == prior_role, "An existing rep was promoted to org_admin."


@pytest.mark.asyncio
async def test_provisioning_the_admin_is_audited(session):
    report = await provision_org_with_admin(session, **ADMIN)

    row = (
        await session.execute(
            select(AuditLog)
            .where(AuditLog.action == "org.bootstrap_admin_provisioned")
            .where(AuditLog.org_id == uuid.UUID(str(report["org_id"])))
        )
    ).scalars().one()
    assert row.user_id is None, "There is no actor — claiming one would be false."
    assert row.context["email"] == "first.admin@examplecorp.com"
    assert row.context["role"] == "org_admin"
    assert "no local password" in row.context["sign_in"]


@pytest.mark.asyncio
async def test_a_missing_or_malformed_admin_email_is_refused(session):
    for bad in ("", "   ", "not-an-email"):
        with pytest.raises(ValueError) as err:
            await provision_org_with_admin(session, **{**ADMIN, "admin_email": bad})
        assert "admin_email" in str(err.value)
    assert await _org(session) is None, "Nothing may be created on a refusal."

@pytest.mark.asyncio
async def test_the_first_sso_login_LINKS_to_the_bootstrapped_admin(session):
    from src.services.auth_service import jit_provision_or_get
    from src.integrations.entra_id import EntraUserClaims

    await provision_org_with_admin(session, **ADMIN)
    org = await _org(session)

    claims = EntraUserClaims(
        entra_object_id="entra-oid-abc123",
        email="First.Admin@ExampleCorp.com",
        first_name="Ada",
        last_name="Lovelace",
        region_code="US",
        is_restricted_partner=False,
    )
    user = await jit_provision_or_get(session, claims)

    assert user.org_id == org.id
    assert user.role == UserRole.ORG_ADMIN, (
        f"Signed in as {user.role} — the bootstrapped row was not linked, so "
        "the first administrator has no admin rights."
    )
    assert user.entra_object_id == "entra-oid-abc123", "Identity not linked."

    n = (
        await session.execute(
            select(func.count()).select_from(User).where(User.org_id == org.id)
        )
    ).scalar_one()
    assert n == 1, f"{n} users — SSO created a duplicate instead of linking."

    linked = (
        await session.execute(
            select(AuditLog).where(AuditLog.action == "auth.sso_identity_linked")
        )
    ).scalars().all()
    assert len(linked) == 1, "The identity link must leave a record."

@pytest.mark.asyncio
async def test_sso_links_a_self_registered_account_whatever_the_casing(
    session, seeded_world
):
    from src.services.auth_service import jit_provision_or_get
    from src.integrations.entra_id import EntraUserClaims

    w = seeded_world
    org = (
        await session.execute(
            select(Organization).where(Organization.id == w.org_a.id)
        )
    ).scalar_one()
    org.slug = "pinacca"
    await session.flush()

    invited = User(
        org_id=org.id,
        email="grace.hopper@examplecorp.com",
        first_name="Grace",
        last_name="Hopper",
        role=UserRole.SALES_MANAGER,
        region_id=w.region_a1.id,
        is_active=True,
        is_locked=False,
        is_restricted_partner=False,
    )
    session.add(invited)
    await session.flush()

    before = (
        await session.execute(
            select(func.count()).select_from(User).where(User.org_id == org.id)
        )
    ).scalar_one()

    user = await jit_provision_or_get(session, EntraUserClaims(
        entra_object_id="entra-oid-grace",
        email="Grace.Hopper@ExampleCorp.com",
        first_name="Grace",
        last_name="Hopper",
        region_code="US",
        is_restricted_partner=False,
    ))

    assert user.id == invited.id, "A second account was created for one person."
    assert user.role == UserRole.SALES_MANAGER, "Their real role was lost."
    after = (
        await session.execute(
            select(func.count()).select_from(User).where(User.org_id == org.id)
        )
    ).scalar_one()
    assert after == before, f"{after - before} extra user row(s) created."
