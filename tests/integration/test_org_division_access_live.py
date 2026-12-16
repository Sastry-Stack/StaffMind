"""Which divisions an organisation has — Services, Talent Solutions, or both.

Tombstone for migration 0112 (2026-12-04): the Platform Admin turns each StaffMind on
or off per organisation, so an org that bought one cannot see or reach the
other — its administrators' division switcher included.

Pinned here, over real HTTP where the request path decides the division:
  * every org starts with BOTH (today's behaviour, nothing breaks);
  * a StaffMind people still use cannot be turned off (nobody is stranded);
  * a StaffMind that is off is refused on every route, and an administrator lands in
    the one that is on;
  * nobody can be placed in a StaffMind that is off;
  * the Services fleet skips an org without Services;
  * the change is audited and the last StaffMind can never be removed.

The CONTROL runs first: with both on, a Services user works as always.
"""

from __future__ import annotations

import uuid

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError
from sqlalchemy import select, update

from src.core import tenant_state
from src.core.exceptions import Conflict, Validation
from src.core.security import encode_access_token
from src.db.division_scope import DIVISION_KEY, set_session_division
from src.db.session import get_db_session
from src.main import create_app
from src.models.account import Account
from src.models.audit_log import AuditLog
from src.models.organization import Organization
from src.models.user import User, UserRole
from src.routers import platform_orgs as platform
from src.schemas.platform_orgs import PlatformOrgUpdate
from src.services.base import ActorContext
from src.services.system_actor import active_org_ids
from src.services.user_management_service import UserManagementService

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def _clear_state_cache():
    tenant_state.clear_cache()
    yield
    tenant_state.clear_cache()


def _h(user: User, division: str | None = None) -> dict[str, str]:
    token, _ = encode_access_token(
        user_id=user.id, org_id=user.org_id, role=user.role.value,
        region_id=user.region_id, is_restricted_partner=user.is_restricted_partner,
    )
    h = {"Authorization": f"Bearer {token}"}
    if division:
        h["X-StaffMind-Division"] = division
    return h


def _actor(user: User, role: str | None = None) -> ActorContext:
    return ActorContext(
        org_id=user.org_id, user_id=user.id, role=role or user.role.value,
        region_id=user.region_id, is_restricted_partner=False,
    )


@pytest.fixture
async def api(session):
    app = create_app()

    async def _override():
        yield session

    app.dependency_overrides[get_db_session] = _override
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client
    app.dependency_overrides.clear()


@pytest.fixture
async def platform_actor(session, seeded_world):
    """A Platform Admin: the `platform_admin` role in the org carrying `is_platform`."""
    await session.execute(
        update(Organization).where(Organization.is_platform.is_(True)).values(is_platform=False)
    )
    await session.flush()
    seeded_world.org_a.is_platform = True
    await session.flush()
    return _actor(seeded_world.user_exec_a, "platform_admin")


@pytest.fixture
async def world(session, seeded_world):
    """seeded_world + an org admin, a Staffing account manager and a Staffing
    account in org A (whose other users and accounts are Services)."""
    w = seeded_world
    sfx = uuid.uuid4().hex[:6]

    def mk(role: UserRole, name: str, division: str) -> User:
        return User(
            org_id=w.org_a.id, email=f"{name}-{sfx}@example.com", first_name=name.title(),
            last_name="Test", role=role, region_id=w.region_a1.id, division=division,
            approval_status="approved",
        )

    w.admin = mk(UserRole.ORG_ADMIN, "admin", "services")
    w.am = mk(UserRole.ACCOUNT_MANAGER, "am", "staffing")
    session.add_all([w.admin, w.am])
    await session.flush()
    w.st_account = Account(
        org_id=w.org_a.id, division="staffing", name=f"Staffing Co {sfx}",
        normalized_name=f"staffing co {sfx}", region_id=w.region_a1.id,
    )
    session.add(w.st_account)
    await session.flush()
    for u in (w.admin, w.am, w.user_rep_a1):
        await tenant_state.clear_user_access_policy(u.id)
    return w


async def _set_divisions(session, org: Organization, divisions: list[str]) -> None:
    """Change an org's divisions the way the Platform Admin route does, minus the
    route — for tests that are about the REQUEST path, not the admin path."""
    org.enabled_divisions = divisions
    await session.flush()
    await tenant_state.set_org_divisions(org.id, divisions)
    tenant_state.clear_cache()


def _names(resp) -> set[str]:
    assert resp.status_code == 200, resp.text[:400]
    return {row["name"] for row in resp.json()["items"]}


# ---------------------------------------------------------------- the control


@pytest.mark.asyncio
async def test_every_org_starts_with_both_divisions(api, world) -> None:
    me = await api.get("/api/v1/auth/me", headers=_h(world.user_rep_a1))
    assert me.status_code == 200, me.text[:300]
    assert me.json()["enabled_divisions"] == ["services", "staffing"]
    assert "A1 Inc" in _names(await api.get("/api/v1/accounts?page_size=200", headers=_h(world.user_rep_a1)))


# ---------------------------------------------------------------- the request path


@pytest.mark.asyncio
async def test_a_staffmind_that_is_off_is_refused_on_every_route(api, session, world) -> None:
    await _set_divisions(session, world.org_a, ["staffing"])
    for path in ("/api/v1/auth/me", "/api/v1/accounts"):
        r = await api.get(path, headers=_h(world.user_rep_a1))
        assert r.status_code == 403, (path, r.text[:300])
        assert r.json()["error"]["details"]["code"] == "division_disabled"
    # The StaffMind that is on still works for its people.
    names = _names(await api.get("/api/v1/accounts?page_size=200", headers=_h(world.am)))
    assert world.st_account.name in names


@pytest.mark.asyncio
async def test_an_admin_lands_in_the_staffmind_that_is_on_whatever_they_ask_for(api, session, world) -> None:
    await _set_divisions(session, world.org_a, ["staffing"])
    # Home division Services (off) and asking for Services: still Staffing.
    names = _names(await api.get(
        "/api/v1/accounts?page_size=200", headers=_h(world.admin, division="services"),
    ))
    assert world.st_account.name in names and "A1 Inc" not in names
    me = (await api.get("/api/v1/auth/me", headers=_h(world.admin))).json()
    assert me["enabled_divisions"] == ["staffing"]


# ---------------------------------------------------------------- placing people


@pytest.mark.asyncio
async def test_nobody_can_be_placed_in_a_staffmind_that_is_off(session, world) -> None:
    await _set_divisions(session, world.org_a, ["staffing"])
    svc = UserManagementService(session, _actor(world.admin))
    with pytest.raises(Validation) as refused:
        await svc.create(
            email=f"new-{uuid.uuid4().hex[:6]}@example.com", first_name="New", last_name="Rep",
            role="sales_rep", region_id=world.region_a1.id, division="services",
        )
    assert refused.value.details["code"] == "division_disabled"
    # The StaffMind that is on takes them.
    made = await svc.create(
        email=f"new-{uuid.uuid4().hex[:6]}@example.com", first_name="New", last_name="Recruiter",
        role="recruiter", region_id=world.region_a1.id, division="staffing",
    )
    assert made.division == "staffing"


# ---------------------------------------------------------------- the Platform Admin


@pytest.mark.asyncio
async def test_a_staffmind_people_still_use_cannot_be_turned_off(session, seeded_world, platform_actor) -> None:
    # Org A's users (the reps, the exec) work in Services.
    with pytest.raises(Conflict) as refused:
        await platform.update_org(
            platform_actor, session, seeded_world.org_a.id,
            PlatformOrgUpdate(enabled_divisions=["staffing"]),
        )
    assert refused.value.details["code"] == "division_in_use"
    assert refused.value.details["users"] >= 1
    await session.refresh(seeded_world.org_a)
    assert sorted(seeded_world.org_a.enabled_divisions) == ["services", "staffing"]


@pytest.mark.asyncio
async def test_turning_off_an_unused_staffmind_is_saved_and_audited(session, seeded_world, platform_actor) -> None:
    # Org B has nobody in Talent Solutions (nobody at all), so it may go.
    out = await platform.update_org(
        platform_actor, session, seeded_world.org_b.id,
        PlatformOrgUpdate(enabled_divisions=["services"]),
    )
    assert out.enabled_divisions == ["services"]
    trail = (await session.execute(
        select(AuditLog).where(AuditLog.org_id == seeded_world.org_b.id)
        .where(AuditLog.action == "org.divisions_changed")
    )).scalar_one()
    assert trail.context["previous"] == ["services", "staffing"]
    assert trail.context["new"] == ["services"]
    assert await tenant_state.org_divisions(seeded_world.org_b.id, session) == {"services"}


@pytest.mark.asyncio
async def test_an_org_always_keeps_at_least_one_known_staffmind(session, seeded_world, platform_actor) -> None:
    with pytest.raises(ValidationError):
        PlatformOrgUpdate(enabled_divisions=[])
    with pytest.raises(Validation):
        await platform.update_org(
            platform_actor, session, seeded_world.org_b.id,
            PlatformOrgUpdate(enabled_divisions=["talent"]),
        )


# ---------------------------------------------------------------- background jobs


@pytest.mark.asyncio
async def test_the_services_fleet_skips_an_org_without_services(session, world) -> None:
    await _set_divisions(session, world.org_a, ["staffing"])
    set_session_division(session, "services")
    try:
        services_orgs = await active_org_ids(session)
    finally:
        session.sync_session.info.pop(DIVISION_KEY, None)
    assert world.org_a.id not in services_orgs
    assert world.org_b.id in services_orgs
    # An unpinned job (notifications) still serves every org.
    assert world.org_a.id in await active_org_ids(session)
