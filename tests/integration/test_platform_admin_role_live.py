"""`platform_admin` — the vendor's operator, who belongs to no tenant.

WHY THIS ROLE EXISTS SEPARATELY
-------------------------------
Platform authority originally keyed on `super_admin` plus a flag on the org.
That worked, and it carried a compromise written into the docstring: "platform
admin" was really a role inside a tenant — the vendor's own — because Pinacca
was simultaneously the operator and a customer of its own product. The
practical consequence was that the account operating the platform was also a
member of an org full of leads and revenue, so it saw a customer's business
data by default. ADM-02 says the opposite.

Repurposing `super_admin` was the obvious alternative and the wrong one: it
appears ~196 times in the backend and ~111 in the frontend meaning "org_admin
or above, INSIDE a tenant". Changing its meaning would have required getting
all 307 right, and a miss in either direction is silent.

So `platform_admin` is additive, and the isolation is structural rather than
regulatory: an operator belongs to the `platform` organization, which holds no
accounts, contacts, leads or opportunities. They see no customer's pipeline
because there is none in their org — not because a rule stops them.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select, update

from src.core.exceptions import PermissionDenied
from src.core.platform_deps import PLATFORM_CAPABLE_ROLES, require_platform_admin
from src.models.account import Account
from src.models.lead import Lead
from src.models.opportunity import Opportunity
from src.models.organization import Organization
from src.models.user import User, UserRole
from src.services.base import ActorContext

pytestmark = pytest.mark.integration


def _actor(org_id, region_id, role: str) -> ActorContext:
    return ActorContext(
        org_id=org_id, user_id=uuid.uuid4(), role=role,
        region_id=region_id, is_restricted_partner=False,
    )


# ------------------------------------------------------------- the role itself


def test_platform_authority_no_longer_keys_on_super_admin() -> None:
    """The compromise is gone, and this pins it.

    If someone re-adds `super_admin` here to "make things work", a customer's
    own super_admin — a role they can grant themselves inside their own tenant
    — regains the control plane for every other customer (IAM-04).
    """
    assert PLATFORM_CAPABLE_ROLES == frozenset({"platform_admin"})
    assert "super_admin" not in PLATFORM_CAPABLE_ROLES


def test_the_role_cannot_be_granted_from_inside_a_tenant() -> None:
    """IAM-04, at the two paths that hand out roles.

    Self-registration is the widest (anyone with an allowed email domain), and
    admin user-create is the privileged one. Both must refuse, because a tenant
    that can mint a platform operator can operate every other tenant.
    """
    from src.routers.auth import _SELF_REGISTRATION_FORBIDDEN_ROLES
    from src.services.user_management_service import _TENANT_UNGRANTABLE_ROLES

    assert "platform_admin" in _SELF_REGISTRATION_FORBIDDEN_ROLES
    assert "platform_admin" in _TENANT_UNGRANTABLE_ROLES


@pytest.mark.asyncio
async def test_a_tenant_admin_cannot_create_a_platform_operator(session, seeded_world):
    """The guard, driven rather than asserted on a constant."""
    from src.services.user_management_service import UserManagementService

    actor = _actor(seeded_world.org_a.id, seeded_world.region_a1.id, "super_admin")
    svc = UserManagementService(session, actor)

    with pytest.raises(PermissionDenied) as exc:
        await svc.create(
            email=f"sneaky-{uuid.uuid4().hex[:6]}@a.test",
            first_name="S", last_name="Neaky",
            role=UserRole.PLATFORM_ADMIN,
            region_id=seeded_world.region_a1.id,
            password=None,
        )
    assert "cannot be granted from inside an organization" in str(exc.value)


def test_platform_admin_is_outside_the_mfa_required_set() -> None:
    """A DATED waiver, not an oversight.

    Multi-tenant SSO does not exist until Phase 8, so an operator has to be
    able to sign in with a password until then. The alternative — the
    DEV_ALLOW_PASSWORDLESS_LOGIN flag — is worse twice over: it is refused at
    boot when APP_ENV=production (so it does nothing where it matters), and it
    is global, weakening password policy for every org_admin and manager in
    the deployment rather than one account.

    When Phase 8 lands, `platform_admin` joins this set and this test inverts.
    """
    from src.routers.auth import _MFA_REQUIRED_ROLES

    assert "platform_admin" not in _MFA_REQUIRED_ROLES
    # The roles that DO require SSO are unchanged — this waiver widened nothing.
    # `exec` left the set on 2026-12-08 by a separate, deliberate decision; see
    # tests/test_mfa_required_roles.py, which is the one home for that fact.
    assert {"org_admin", "super_admin", "sales_manager"} <= _MFA_REQUIRED_ROLES


# -------------------------------------------------- the platform org is empty


@pytest.mark.asyncio
async def test_the_platform_org_holds_no_business_data(session):
    """The whole design in one assertion.

    Isolation here is a property of the DATA, not a gate. An operator sees no
    customer pipeline because their organization contains none — so there is no
    rule to forget to apply, and no endpoint that needs a special case.
    """
    org_id = (
        await session.execute(
            select(Organization.id).where(Organization.slug == "platform")
        )
    ).scalar_one_or_none()
    if org_id is None:
        pytest.skip("platform org not present in this database")

    for model in (Account, Lead, Opportunity):
        rows = (
            await session.execute(select(model.id).where(model.org_id == org_id).limit(1))
        ).scalars().all()
        assert rows == [], f"the platform org holds {model.__name__} rows — it must hold none"


@pytest.mark.asyncio
async def test_pinacca_is_now_an_ordinary_tenant(session):
    """`is_platform` moved off it, so it is a customer like any other."""
    row = (
        await session.execute(
            select(Organization.is_platform).where(Organization.slug == "pinacca")
        )
    ).scalar_one_or_none()
    if row is None:
        pytest.skip("pinacca not present in this database")
    assert row is False


# ------------------------------------------------------------- the boundary


@pytest.mark.asyncio
async def test_an_operator_outside_the_platform_org_is_refused(session, seeded_world):
    """Holding the role is not enough — the org must carry the flag too.

    Otherwise a tenant that somehow acquired the role string (a bad import, a
    hand-written SQL update) would gain the control plane.
    """
    await session.execute(
        update(Organization).where(Organization.is_platform.is_(True)).values(is_platform=False)
    )
    await session.flush()

    actor = _actor(seeded_world.org_b.id, seeded_world.region_b1.id, "platform_admin")
    with pytest.raises(PermissionDenied):
        await require_platform_admin(actor, session)


@pytest.mark.asyncio
async def test_a_real_operator_is_admitted(session, seeded_world):
    await session.execute(
        update(Organization).where(Organization.is_platform.is_(True)).values(is_platform=False)
    )
    await session.flush()
    seeded_world.org_a.is_platform = True
    await session.flush()

    actor = _actor(seeded_world.org_a.id, seeded_world.region_a1.id, "platform_admin")
    assert (await require_platform_admin(actor, session)).org_id == seeded_world.org_a.id


@pytest.mark.asyncio
async def test_business_reads_return_nothing_for_an_operator(session, seeded_world):
    """Not a refusal — an honest emptiness.

    The org filter already does the work, so business endpoints return zero
    rows rather than 403. That is deliberate: a new refusal path is a new thing
    to get wrong, whereas "their org has no data" cannot be got wrong. The UI
    keeps operators off those pages entirely; this is the backstop underneath.

    Driven against the REAL platform org rather than a fixture org promoted for
    the test — a seeded org has accounts in it, so promoting one would have
    proved the opposite of the design.
    """
    from src.services.account_service import AccountService

    platform_org_id = (
        await session.execute(
            select(Organization.id).where(Organization.slug == "platform")
        )
    ).scalar_one_or_none()
    if platform_org_id is None:
        pytest.skip("platform org not present in this database")

    operator = _actor(platform_org_id, seeded_world.region_a1.id, "platform_admin")
    op_items, op_total = await AccountService(session, operator).list(limit=50)
    assert op_total == 0
    assert op_items == []

    # The comparison is what makes this mean anything: a tenant actor in an org
    # that HAS accounts must see them, proving the zero above is the org filter
    # working rather than an empty database.
    tenant = _actor(seeded_world.org_a.id, seeded_world.region_a1.id, "org_admin")
    _, tenant_total = await AccountService(session, tenant).list(limit=50)
    assert tenant_total > 0, "fixture has no accounts — the comparison proves nothing"


@pytest.mark.asyncio
async def test_only_one_org_can_be_the_platform(session, seeded_world):
    """Store-enforced, because two platform orgs means two control planes."""
    import sqlalchemy.exc

    holder = (
        await session.execute(
            select(Organization.slug).where(Organization.is_platform.is_(True))
        )
    ).scalar_one_or_none()
    assert holder is not None

    with pytest.raises(sqlalchemy.exc.IntegrityError):
        async with session.begin_nested():
            seeded_world.org_a.is_platform = True
            await session.flush()


@pytest.mark.asyncio
async def test_the_enum_accepts_the_new_role(session):
    """`role_enum` is a Postgres type — the Python enum alone is not enough.

    Adding PLATFORM_ADMIN to `UserRole` without the ALTER TYPE produced
    `invalid input value for enum role_enum` at the first insert. This pins
    that the migration did both halves.
    """
    values = (
        await session.execute(
            select(User.role).where(User.role == UserRole.PLATFORM_ADMIN).limit(1)
        )
    ).scalars().all()
    # The query itself is the test: it binds the enum literal, which raises if
    # the database type does not know it. An empty result is a pass.
    assert values == [] or values[0] == UserRole.PLATFORM_ADMIN
