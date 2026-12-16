"""An admin can correct a user's sign-in address from inside the app.

`PATCH /users/{id}` accepted every profile field EXCEPT `email`, so a typo'd or
outdated address had no in-app remedy — the only way to fix one was a direct
database UPDATE, which is ungoverned and unaudited. This adds the field through
the same service the rest of the form uses, so it inherits the role gate and the
audit row instead of getting its own.

What this pins:
  * the change applies, is normalised, and is audited with before/after.
  * a duplicate inside the org is REFUSED (the (org_id, email) unique index would
    otherwise surface as a 500) and the refusal names the clashing user.
  * a PLACEHOLDER entra_object_id is cleared, because
    `jit_provision_or_get` refuses to bind a real Microsoft identity to a row
    that already carries one — leaving it would lock the person out of SSO.
  * a REAL entra_object_id survives: SSO matches on that, not on the address.
  * non-admins cannot do it, and the actor's own role gate is unchanged.
"""

from __future__ import annotations

import uuid

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from src.core.config import get_settings
from src.core.security import encode_access_token
from src.main import create_app

from src.core.exceptions import Conflict, PermissionDenied
from src.models.audit_log import AuditLog
from src.models.user import User, UserRole
from src.services.base import ActorContext
from src.services.user_management_service import UserManagementService

pytestmark = pytest.mark.integration


def _actor(u) -> ActorContext:
    return ActorContext(
        org_id=u.org_id, user_id=u.id, role=u.role.value,
        region_id=u.region_id, is_restricted_partner=False,
    )


async def _mk(session, w, *, role=UserRole.SALES_REP, entra: str | None = None) -> User:
    u = User(
        org_id=w.org_a.id,
        email=f"before-{uuid.uuid4().hex[:8]}@example.com",
        first_name="Before", last_name="Rename",
        role=role, region_id=w.region_a1.id,
        entra_object_id=entra,
    )
    session.add(u)
    await session.flush()
    return u


async def _admin(session, w) -> User:
    u = User(
        org_id=w.org_a.id,
        email=f"admin-{uuid.uuid4().hex[:6]}@example.com",
        first_name="Org", last_name="Admin",
        role=UserRole.ORG_ADMIN, region_id=w.region_a1.id,
    )
    session.add(u)
    await session.flush()
    return u


@pytest.mark.asyncio
async def test_an_admin_can_change_the_address_and_it_is_audited(session, seeded_world):
    w = seeded_world
    admin = await _admin(session, w)
    target = await _mk(session, w)
    old = target.email

    updated = await UserManagementService(session, _actor(admin)).update(
        target.id, email="RVaddadi@Pinacca.com",
    )
    # Normalised to match how the login path normalises typed input — otherwise
    # an admin could create an address nobody can sign in with.
    assert updated.email == "rvaddadi@pinacca.com"

    await session.flush()
    rows = (await session.execute(
        select(AuditLog).where(AuditLog.entity_id == target.id)
    )).scalars().all()
    ctx = {}
    for r in rows:
        ctx.update((r.context or {}).get("changes") or r.context or {})
    assert any(
        old in str(v) and "rvaddadi@pinacca.com" in str(v)
        for v in ctx.values()
    ) or any(
        old in str(r.context) and "rvaddadi@pinacca.com" in str(r.context)
        for r in rows
    ), f"the before/after was not recorded: {[r.context for r in rows]}"


@pytest.mark.asyncio
async def test_a_duplicate_address_is_refused_not_a_500(session, seeded_world):
    """The (org_id, email) unique index would otherwise surface as an unhandled
    integrity error at commit."""
    w = seeded_world
    admin = await _admin(session, w)
    a = await _mk(session, w)
    b = await _mk(session, w)

    with pytest.raises(Conflict) as ei:
        await UserManagementService(session, _actor(admin)).update(b.id, email=a.email)
    assert ei.value.details.get("code") == "email_taken"
    assert ei.value.details.get("existing_user_id") == str(a.id)


@pytest.mark.asyncio
async def test_setting_the_same_address_is_a_no_op(session, seeded_world):
    """Re-saving the form unchanged must not trip the duplicate guard against the
    user's own row."""
    w = seeded_world
    admin = await _admin(session, w)
    target = await _mk(session, w)

    updated = await UserManagementService(session, _actor(admin)).update(
        target.id, email=target.email.upper(),
    )
    assert updated.email == target.email


@pytest.mark.asyncio
async def test_a_placeholder_entra_id_is_cleared_so_sso_can_still_bind(
    session, seeded_world
):
    """Seed scripts write `local-<email>`. jit_provision_or_get refuses to bind a
    real Microsoft identity to a row that already carries an entra_object_id, so a
    stale placeholder would lock this person out of SSO for good."""
    w = seeded_world
    admin = await _admin(session, w)
    # Unique per run: uq_users_entra_object_id is GLOBAL, not per-org, and a
    # seeded database already holds local-hema@pinacca.com.
    target = await _mk(session, w, entra=f"local-seeded-{uuid.uuid4().hex[:8]}@pinacca.com")

    updated = await UserManagementService(session, _actor(admin)).update(
        target.id, email="hattibele@pinacca.com",
    )
    assert updated.email == "hattibele@pinacca.com"
    assert updated.entra_object_id is None


@pytest.mark.asyncio
async def test_a_real_entra_identity_is_preserved(session, seeded_world):
    """SSO matches on the object id, not the address — changing the address must
    not sever a working identity link."""
    w = seeded_world
    admin = await _admin(session, w)
    real = "aad-" + uuid.uuid4().hex
    target = await _mk(session, w, entra=real)

    updated = await UserManagementService(session, _actor(admin)).update(
        target.id, email="new.address@pinacca.com",
    )
    assert updated.email == "new.address@pinacca.com"
    assert updated.entra_object_id == real


@pytest.mark.asyncio
async def test_a_rep_cannot_change_anyones_address(session, seeded_world):
    """It rides the same _assert_can_write gate as every other field on this
    form — no separate authority to get wrong."""
    w = seeded_world
    target = await _mk(session, w)
    with pytest.raises(PermissionDenied):
        await UserManagementService(session, _actor(w.user_rep_a1)).update(
            target.id, email="hijack@example.com",
        )


@pytest.mark.asyncio
async def test_omitting_email_leaves_it_alone(session, seeded_world):
    """None means "leave alone" for every other field on this endpoint; email is
    no different, so an admin editing a job title cannot blank an address."""
    w = seeded_world
    admin = await _admin(session, w)
    target = await _mk(session, w)
    before = target.email

    updated = await UserManagementService(session, _actor(admin)).update(
        target.id, job_title="Regional Director",
    )
    assert updated.email == before
    assert updated.job_title == "Regional Director"


# ── HTTP contract ────────────────────────────────────────────────────────────
# The service tests above would all pass while the ROUTER quietly dropped the
# field — `email=payload.email` is one line, and forgetting it fails silently
# (the save "succeeds", the address just never changes). These go over HTTP.


@pytest_asyncio.fixture
async def _api_engine():
    """Bind the app's cached engine to this test's loop (mirrors
    test_documents_api_live.py — asyncpg connections bind to their creating
    loop)."""
    import src.db.session as dbs

    await dbs.close_engine()
    eng = create_async_engine(get_settings().DATABASE_URL, poolclass=NullPool, echo=False)
    dbs._engine = eng
    dbs._session_factory = async_sessionmaker(
        bind=eng, class_=AsyncSession, expire_on_commit=False, autoflush=False
    )
    yield
    await eng.dispose()
    dbs._engine = None
    dbs._session_factory = None


@pytest_asyncio.fixture
async def http(_api_engine, seeded_world):
    """Pinned actor: these tests are about the ROUTE, not authentication.

    `seeded_world` builds its organization inside a transaction that is rolled
    back, so the application's own connection never sees it. Until Phase 14
    that did not matter — a token naming an invisible org was accepted,
    because `org_denied_reason` read a cache MISS as "no denial on file".

    Now an organization the server cannot find is refused, which is correct and
    is the point of that change. So the actor is pinned here, which is what
    these tests always meant: assume an authenticated admin, then assert the
    route's validation order. The 404s below still mean what their docstrings
    say — the app cannot see the test's rows — they just no longer arrive via
    an accident in the auth layer.
    """
    from src.core.deps import get_current_actor
    from src.services.base import ActorContext

    app = create_app()
    w = seeded_world
    app.dependency_overrides[get_current_actor] = lambda: ActorContext(
        org_id=w.org_a.id, user_id=w.user_rep_a1.id, role="org_admin",
        region_id=w.region_a1.id, is_restricted_partner=False,
    )
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c
    app.dependency_overrides.clear()


def _admin_token(org_id, user_id, region_id) -> dict[str, str]:
    tok, _ = encode_access_token(
        user_id=user_id, org_id=org_id, role="org_admin",
        region_id=region_id, is_restricted_partner=False,
    )
    return {"Authorization": f"Bearer {tok}"}


def test_the_router_forwards_email_to_the_service():
    """The silent-drop guard.

    `email=payload.email` is one line in the router. Omit it and every service
    test above still passes, the PATCH still returns 200, and the address simply
    never changes — the worst kind of regression. An HTTP test cannot cover this
    cheaply: the `session` fixture holds its rows in a transaction that is rolled
    back, so the app's own connection cannot see a user created here (that is why
    the 404 below is expected rather than a bug). So this asserts the wiring
    directly, in the same spirit as the repo's other structural guards.
    """
    import inspect

    from src.routers import users as users_router

    src = inspect.getsource(users_router.update_user)
    assert "email=payload.email" in src, (
        "update_user must forward the email field to UserManagementService.update"
    )


@pytest.mark.asyncio
async def test_patch_on_an_unknown_user_is_404_not_422(http, seeded_world):
    """Proves the body VALIDATED and reached the service: a rejected shape would
    be 422 before any lookup, so a 404 means email passed schema validation."""
    w = seeded_world
    r = await http.patch(
        f"/api/v1/users/{uuid.uuid4()}",
        headers=_admin_token(w.org_a.id, uuid.uuid4(), w.region_a1.id),
        json={"email": "someone.valid@pinacca.com"},
    )
    assert r.status_code == 404, r.text


@pytest.mark.asyncio
async def test_patch_rejects_a_malformed_address_before_the_service(
    http, session, seeded_world
):
    """EmailStr does the shape check, so a typo is a 422 rather than a stored
    address nobody can sign in with."""
    w = seeded_world
    admin = await _admin(session, w)
    target = await _mk(session, w)
    await session.commit()

    r = await http.patch(
        f"/api/v1/users/{target.id}",
        headers=_admin_token(w.org_a.id, admin.id, w.region_a1.id),
        json={"email": "not-an-email"},
    )
    assert r.status_code == 422
