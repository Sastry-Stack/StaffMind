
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


def test_platform_authority_no_longer_keys_on_super_admin() -> None:
    assert PLATFORM_CAPABLE_ROLES == frozenset({"platform_admin"})
    assert "super_admin" not in PLATFORM_CAPABLE_ROLES


def test_the_role_cannot_be_granted_from_inside_a_tenant() -> None:
    from src.routers.auth import _SELF_REGISTRATION_FORBIDDEN_ROLES
    from src.services.user_management_service import _TENANT_UNGRANTABLE_ROLES

    assert "platform_admin" in _SELF_REGISTRATION_FORBIDDEN_ROLES
    assert "platform_admin" in _TENANT_UNGRANTABLE_ROLES


@pytest.mark.asyncio
async def test_a_tenant_admin_cannot_create_a_platform_operator(session, seeded_world):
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
    from src.routers.auth import _MFA_REQUIRED_ROLES

    assert "platform_admin" not in _MFA_REQUIRED_ROLES
    assert {"org_admin", "super_admin", "sales_manager"} <= _MFA_REQUIRED_ROLES


@pytest.mark.asyncio
async def test_the_platform_org_holds_no_business_data(session):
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
    row = (
        await session.execute(
            select(Organization.is_platform).where(Organization.slug == "pinacca")
        )
    ).scalar_one_or_none()
    if row is None:
        pytest.skip("pinacca not present in this database")
    assert row is False


@pytest.mark.asyncio
async def test_an_operator_outside_the_platform_org_is_refused(session, seeded_world):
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

    tenant = _actor(seeded_world.org_a.id, seeded_world.region_a1.id, "org_admin")
    _, tenant_total = await AccountService(session, tenant).list(limit=50)
    assert tenant_total > 0, "fixture has no accounts — the comparison proves nothing"


@pytest.mark.asyncio
async def test_only_one_org_can_be_the_platform(session, seeded_world):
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
    values = (
        await session.execute(
            select(User.role).where(User.role == UserRole.PLATFORM_ADMIN).limit(1)
        )
    ).scalars().all()
    assert values == [] or values[0] == UserRole.PLATFORM_ADMIN
