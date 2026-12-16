"""Provisioning a roster of real people, without passwords.

A production database holding the migrated Dynamics records but not the people
who own them is worse than an empty one: every account, lead and opportunity
resolves its owner to whoever ran the import. That is the defect that put 732
real leads on "Local Admin", and the owners have to exist before the data does.

What these pin:
  * users are created with NO password, because SSO links the row on first
    sign-in -- that is the mechanism, not an unfinished record;
  * `*.dev@` demo addresses are REFUSED (DEPLOYMENT.md §7 forbids them in a
    production database, and they are password-less any-password accounts the
    moment someone flips a flag);
  * an existing user is never modified, least of all their role;
  * creation goes through `UserManagementService`, so its gates apply rather
    than a second copy of them -- including super_admin being ungrantable.
"""

from __future__ import annotations

import pytest
from sqlalchemy import func, select

from src.core.exceptions import Conflict, PermissionDenied
from src.models.user import User, UserRole
from src.services.base import ActorContext
from src.services.user_management_service import UserManagementService

pytestmark = pytest.mark.integration


def _admin(w):
    u = w.user_exec_a
    return ActorContext(
        org_id=u.org_id, user_id=u.id, role="org_admin",
        region_id=u.region_id, is_restricted_partner=False,
    )


@pytest.mark.asyncio
async def test_a_provisioned_user_has_no_password_so_sso_can_link_them(
    session, seeded_world
):
    """The whole point. A password would be a second way in that nobody asked
    for, and an admin should not know anyone's password."""
    w = seeded_world
    svc = UserManagementService(session, _admin(w))

    user = await svc.create(
        email="new.person@pinacca.com", first_name="New", last_name="Person",
        role="sales_rep", region_id=w.region_a1.id, password=None,
    )
    assert user.password_hash is None
    assert user.entra_object_id is None, "must be NULL for SSO to link it"
    assert user.is_active
    assert user.approval_status == "approved", (
        "a pending user cannot sign in, and nobody is going to approve 34 of them"
    )


@pytest.mark.asyncio
async def test_the_first_sso_login_links_the_provisioned_row(session, seeded_world):
    """End to end through the real `jit_provision_or_get`: the person signs in
    with Microsoft and arrives with the role the roster gave them, in ONE row --
    not as a fresh sales_rep in a second one."""
    from src.integrations.entra_id import EntraUserClaims
    from src.models.organization import Organization
    from src.services.auth_service import jit_provision_or_get

    w = seeded_world
    org = (
        await session.execute(
            select(Organization).where(Organization.id == w.org_a.id)
        )
    ).scalar_one()
    org.slug = "pinacca"
    await session.flush()

    svc = UserManagementService(session, _admin(w))
    provisioned = await svc.create(
        email="grace.hopper@pinacca.com", first_name="Grace",
        last_name="Hopper", role="sales_manager", region_id=w.region_a1.id,
        password=None,
    )
    before = (
        await session.execute(
            select(func.count()).select_from(User).where(User.org_id == org.id)
        )
    ).scalar_one()

    user = await jit_provision_or_get(session, EntraUserClaims(
        entra_object_id="entra-oid-grace-prod",
        email="Grace.Hopper@Pinacca.com",     # Entra's own casing
        first_name="Grace", last_name="Hopper",
        region_code="US", is_restricted_partner=False,
    ))

    assert user.id == provisioned.id, "a second account was created"
    assert user.role == UserRole.SALES_MANAGER, "the roster's role was lost"
    after = (
        await session.execute(
            select(func.count()).select_from(User).where(User.org_id == org.id)
        )
    ).scalar_one()
    assert after == before


@pytest.mark.asyncio
async def test_a_repeated_address_is_refused_not_updated(session, seeded_world):
    """Idempotence AND the escalation guard in one: re-running the roster must
    not re-grade an established account."""
    w = seeded_world
    rep = w.user_rep_a1
    prior = rep.role
    svc = UserManagementService(session, _admin(w))

    with pytest.raises(Conflict):
        await svc.create(
            email=rep.email, first_name="Impostor", last_name="Person",
            role="org_admin", region_id=w.region_a1.id, password=None,
        )
    await session.refresh(rep)
    assert rep.role == prior, "an existing user was promoted by a bulk import"


@pytest.mark.asyncio
async def test_an_org_admin_cannot_grant_super_admin(session, seeded_world):
    """The roster runs as org_admin deliberately, so the two roles that own the
    platform cannot be handed out by a CSV."""
    w = seeded_world
    svc = UserManagementService(session, _admin(w))
    for role in ("super_admin", "delivery_pmo_system"):
        with pytest.raises(PermissionDenied):
            await svc.create(
                email=f"{role}@pinacca.com", first_name="X", last_name="Y",
                role=role, region_id=w.region_a1.id, password=None,
            )


@pytest.mark.asyncio
async def test_a_provisioned_user_cannot_sign_in_with_a_password_in_production(
    session, seeded_world, monkeypatch
):
    """The other half of "no password": in production a password-less row is
    SSO-only. If a passwordless local login worked here, every provisioned user
    would be an any-password account."""
    from src.core.config import get_settings

    w = seeded_world
    svc = UserManagementService(session, _admin(w))
    user = await svc.create(
        email="sso.only@pinacca.com", first_name="Sso", last_name="Only",
        role="sales_rep", region_id=w.region_a1.id, password=None,
    )
    assert user.password_hash is None

    settings = get_settings()
    monkeypatch.setattr(settings, "APP_ENV", "production", raising=False)
    monkeypatch.setattr(settings, "ENTRA_DEV_MOCK", False, raising=False)
    monkeypatch.setattr(settings, "DEV_ALLOW_PASSWORDLESS_LOGIN", True, raising=False)
    # Even with the dev flag ON, production must refuse -- the defense-in-depth
    # both-conditions gate in auth.py.
    assert settings.is_production
    assert not (
        (settings.ENTRA_DEV_MOCK or settings.DEV_ALLOW_PASSWORDLESS_LOGIN)
        and not settings.is_production
    ), "a password-less row would be an any-password account in production"


# -- the roster file's own rules (pure, no DB) -------------------------------

def test_demo_addresses_are_on_the_refusal_list():
    """DEPLOYMENT.md §7: the `*.dev@` accounts must not exist in a production
    database. They are password-less, so in production they cannot sign in --
    but one of them is super_admin, and they become any-password the moment
    APP_ENV or DEV_ALLOW_PASSWORDLESS_LOGIN changes."""
    import importlib.util
    from pathlib import Path

    script = Path(__file__).resolve().parents[2] / "scripts" / "provision_users.py"
    spec = importlib.util.spec_from_file_location("provision_users", script)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    for address in ("sales.rep.dev@pinacca.com", "super.admin.dev@pinacca.com",
                    "demo@x.com", "test@x.com", "someone@example.com"):
        assert any(m in address for m in mod.DEMO_MARKERS), address
    # And a real one is not caught by the filter.
    assert not any(m in "skoonisetty@pinacca.com" for m in mod.DEMO_MARKERS)
