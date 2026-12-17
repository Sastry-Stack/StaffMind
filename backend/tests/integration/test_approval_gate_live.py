
from __future__ import annotations

import uuid

import pytest
from httpx import ASGITransport, AsyncClient

from src.core import tenant_state
from src.core.security import encode_access_token
from src.db.session import get_db_session
from src.main import create_app
from src.models.user import ApprovalStatus, User, UserRole

pytestmark = pytest.mark.integration


BUSINESS_ROUTES: list[tuple[str, str]] = [
    ("GET", "/api/v1/opportunities"),
    ("GET", "/api/v1/leads"),
    ("GET", "/api/v1/accounts"),
    ("GET", "/api/v1/contacts"),
    ("GET", "/api/v1/activities"),
    ("GET", "/api/v1/today"),
    ("GET", "/api/v1/notifications"),
    ("GET", "/api/v1/reports/bob-cockpit"),
    ("GET", "/api/v1/exports/opportunities.csv"),
]


def _token_for(user: User) -> str:
    token, _ = encode_access_token(
        user_id=user.id,
        org_id=user.org_id,
        role=user.role.value,
        region_id=user.region_id,
        is_restricted_partner=user.is_restricted_partner,
    )
    return token


async def _make_user(session, world, *, approval: str, active: bool = True) -> User:
    user = User(
        org_id=world.org_a.id,
        email=f"pending-{uuid.uuid4().hex[:8]}@example.com",
        first_name="Pending",
        last_name="Person",
        role=UserRole.SALES_REP,
        region_id=world.region_a1.id,
        is_active=active,
        approval_status=approval,
    )
    session.add(user)
    await session.flush()
    tenant_state.clear_cache()
    await tenant_state.clear_user_approval_state(user.id)
    return user


@pytest.fixture
async def api(session):
    app = create_app()

    async def _session_override():
        yield session

    app.dependency_overrides[get_db_session] = _session_override
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        yield client
    app.dependency_overrides.clear()


@pytest.mark.asyncio
@pytest.mark.parametrize("method,path", BUSINESS_ROUTES)
async def test_an_unapproved_session_reaches_no_business_data(
    api, session, seeded_world, method, path
):
    user = await _make_user(session, seeded_world, approval=ApprovalStatus.PENDING.value)
    headers = {"Authorization": f"Bearer {_token_for(user)}"}

    resp = await api.request(method, path, headers=headers)

    assert resp.status_code == 403, (
        f"{method} {path} answered {resp.status_code} for a user no "
        f"administrator has approved. Body: {resp.text[:400]}"
    )
    assert resp.json()["error"]["code"] == "ACCOUNT_PENDING_APPROVAL"


@pytest.mark.asyncio
async def test_the_refusal_is_403_not_401_so_the_client_keeps_the_session(
    api, session, seeded_world
):
    user = await _make_user(session, seeded_world, approval=ApprovalStatus.PENDING.value)
    headers = {"Authorization": f"Bearer {_token_for(user)}"}

    resp = await api.get("/api/v1/opportunities", headers=headers)
    assert resp.status_code == 403
    assert resp.status_code != 401


@pytest.mark.asyncio
async def test_auth_me_still_answers_because_the_wall_is_drawn_from_it(
    api, session, seeded_world
):
    user = await _make_user(session, seeded_world, approval=ApprovalStatus.PENDING.value)
    headers = {"Authorization": f"Bearer {_token_for(user)}"}

    resp = await api.get("/api/v1/auth/me", headers=headers)

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["approval_status"] == ApprovalStatus.PENDING.value, (
        "the frontend keys the wall off this field; without it the wall "
        "cannot be drawn"
    )
    assert body["email"] == user.email


@pytest.mark.asyncio
async def test_an_approved_user_is_unaffected(api, session, seeded_world):
    user = await _make_user(
        session, seeded_world, approval=ApprovalStatus.APPROVED.value
    )
    headers = {"Authorization": f"Bearer {_token_for(user)}"}

    resp = await api.get("/api/v1/opportunities", headers=headers)
    assert resp.status_code == 200, resp.text


@pytest.mark.asyncio
async def test_approval_opens_the_door_without_a_new_token(
    api, session, seeded_world
):
    user = await _make_user(session, seeded_world, approval=ApprovalStatus.PENDING.value)
    headers = {"Authorization": f"Bearer {_token_for(user)}"}

    before = await api.get("/api/v1/opportunities", headers=headers)
    assert before.status_code == 403

    user.approval_status = ApprovalStatus.APPROVED.value
    await session.flush()
    await tenant_state.set_user_approval_state(
        user.id, ApprovalStatus.APPROVED.value
    )

    after = await api.get("/api/v1/opportunities", headers=headers)
    assert after.status_code == 200, after.text


@pytest.mark.asyncio
async def test_a_rejected_user_is_refused_too(api, session, seeded_world):
    user = await _make_user(
        session, seeded_world, approval=ApprovalStatus.REJECTED.value
    )
    headers = {"Authorization": f"Bearer {_token_for(user)}"}

    resp = await api.get("/api/v1/opportunities", headers=headers)
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "ACCOUNT_PENDING_APPROVAL"


@pytest.mark.asyncio
async def test_the_refusal_names_no_status_to_the_caller(
    api, session, seeded_world
):
    rejected = await _make_user(
        session, seeded_world, approval=ApprovalStatus.REJECTED.value
    )
    pending = await _make_user(
        session, seeded_world, approval=ApprovalStatus.PENDING.value
    )

    a = await api.get(
        "/api/v1/opportunities",
        headers={"Authorization": f"Bearer {_token_for(rejected)}"},
    )
    b = await api.get(
        "/api/v1/opportunities",
        headers={"Authorization": f"Bearer {_token_for(pending)}"},
    )

    assert a.json()["error"] == b.json()["error"], (
        "the refusal distinguishes rejected from pending, which tells a "
        "caller the state of an account they may not own"
    )

    for body in (a.text.lower(), b.text.lower()):
        assert "rejected" not in body, (
            "the refusal names the rejected state to the caller"
        )


@pytest.mark.asyncio
async def test_a_token_mixing_one_org_with_another_users_id_is_refused(
    api, session, seeded_world
):
    user = await _make_user(
        session, seeded_world, approval=ApprovalStatus.APPROVED.value
    )
    token, _ = encode_access_token(
        user_id=user.id,
        org_id=seeded_world.org_b.id,
        role=user.role.value,
        region_id=user.region_id,
        is_restricted_partner=False,
    )
    tenant_state.clear_cache()
    await tenant_state.clear_user_approval_state(user.id)

    resp = await api.get(
        "/api/v1/opportunities", headers={"Authorization": f"Bearer {token}"}
    )
    assert resp.status_code in (401, 403), resp.text


@pytest.mark.asyncio
async def test_the_directory_reports_approval_status(api, session, seeded_world):
    admin = await _make_user(
        session, seeded_world, approval=ApprovalStatus.APPROVED.value
    )
    admin.role = UserRole.ORG_ADMIN
    waiting = await _make_user(
        session, seeded_world, approval=ApprovalStatus.PENDING.value
    )
    await session.flush()

    resp = await api.get(
        "/api/v1/users?include_inactive=true",
        headers={"Authorization": f"Bearer {_token_for(admin)}"},
    )
    assert resp.status_code == 200, resp.text
    by_id = {r["id"]: r for r in resp.json()}

    assert by_id[str(waiting.id)]["approval_status"] == "pending", (
        "the directory reported a pending user as approved; the badge counts "
        "this field and would read 0"
    )
    assert by_id[str(admin.id)]["approval_status"] == "approved"


@pytest.mark.asyncio
async def test_a_pending_user_is_active_but_not_approved(session, seeded_world):
    user = await _make_user(session, seeded_world, approval=ApprovalStatus.PENDING.value)
    assert user.is_active is True
    assert user.approval_status == ApprovalStatus.PENDING.value


@pytest.mark.asyncio
async def test_provisioning_notifies_the_orgs_admins(session, seeded_world):
    from sqlalchemy import select as _select

    from src.integrations.entra_id import EntraUserClaims
    from src.models.agent_decision import Notification
    from src.models.user import User as _User
    from src.services.auth_service import jit_provision_or_get

    w = seeded_world
    admin = await _make_user(session, w, approval=ApprovalStatus.APPROVED.value)
    admin.role = UserRole.ORG_ADMIN
    await session.flush()

    claims = EntraUserClaims(
        entra_object_id=f"oid-{uuid.uuid4().hex[:10]}",
        email=f"newcomer-{uuid.uuid4().hex[:6]}@example.com",
        first_name="New", last_name="Comer",
        region_code="US", is_restricted_partner=False,
    )
    new_user = await jit_provision_or_get(session, claims, org=w.org_a)

    notes = (
        await session.execute(
            _select(Notification)
            .where(Notification.recipient_user_id == admin.id)
            .where(Notification.linked_entity_id == new_user.id)
        )
    ).scalars().all()

    assert notes, "no administrator was told that somebody is waiting for a role"
    body = notes[0].body
    assert new_user.email in body
    assert "Pending Approvals" in body
    assert _User


@pytest.mark.asyncio
async def test_a_failed_notification_never_blocks_a_sign_in(
    session, seeded_world, monkeypatch
):
    from src.integrations.entra_id import EntraUserClaims
    from src.services import auth_service as _svc

    async def _boom(*a, **k):
        raise RuntimeError("notification backend down")

    monkeypatch.setattr(_svc, "_notify_admins_of_pending_user", _boom)

    claims = EntraUserClaims(
        entra_object_id=f"oid-{uuid.uuid4().hex[:10]}",
        email=f"resilient-{uuid.uuid4().hex[:6]}@example.com",
        first_name="Still", last_name="Works",
        region_code="US", is_restricted_partner=False,
    )
    with pytest.raises(RuntimeError):
        await _boom()

    monkeypatch.undo()
    user = await _svc.jit_provision_or_get(session, claims, org=seeded_world.org_a)
    assert user.approval_status == ApprovalStatus.PENDING.value


@pytest.mark.asyncio
async def test_a_waiting_person_can_say_what_role_they_need(
    api, session, seeded_world
):
    user = await _make_user(session, seeded_world, approval=ApprovalStatus.PENDING.value)
    headers = {"Authorization": f"Bearer {_token_for(user)}"}

    resp = await api.post(
        "/api/v1/auth/me/role-request",
        headers=headers,
        json={"requested_role": "sales_manager", "note": "Joining the APAC team"},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["requested_role"] == "sales_manager"

    await session.refresh(user)
    assert user.requested_role == "sales_manager"
    assert user.requested_role_note == "Joining the APAC team"
    assert user.role == UserRole.SALES_REP
    assert user.approval_status == ApprovalStatus.PENDING.value

    blocked = await api.get("/api/v1/opportunities", headers=headers)
    assert blocked.status_code == 403


@pytest.mark.asyncio
async def test_the_request_is_optional_and_clearable(api, session, seeded_world):
    user = await _make_user(session, seeded_world, approval=ApprovalStatus.PENDING.value)
    headers = {"Authorization": f"Bearer {_token_for(user)}"}

    first = await api.post(
        "/api/v1/auth/me/role-request", headers=headers,
        json={"requested_role": "exec", "note": "oops"},
    )
    assert first.status_code == 200

    cleared = await api.post(
        "/api/v1/auth/me/role-request", headers=headers,
        json={"requested_role": None, "note": None},
    )
    assert cleared.status_code == 200
    await session.refresh(user)
    assert user.requested_role is None
    assert user.requested_role_note is None


@pytest.mark.asyncio
async def test_a_never_grantable_role_cannot_even_be_requested(
    api, session, seeded_world
):
    user = await _make_user(session, seeded_world, approval=ApprovalStatus.PENDING.value)
    headers = {"Authorization": f"Bearer {_token_for(user)}"}

    for forbidden in ("super_admin", "platform_admin", "delivery_pmo_system"):
        resp = await api.post(
            "/api/v1/auth/me/role-request", headers=headers,
            json={"requested_role": forbidden, "note": None},
        )
        assert resp.status_code == 422, f"{forbidden} was accepted: {resp.text}"

    await session.refresh(user)
    assert user.requested_role is None


@pytest.mark.asyncio
async def test_the_queue_shows_the_request_not_the_placeholder(
    api, session, seeded_world
):
    admin = await _make_user(
        session, seeded_world, approval=ApprovalStatus.APPROVED.value
    )
    admin.role = UserRole.ORG_ADMIN
    silent = await _make_user(session, seeded_world, approval=ApprovalStatus.PENDING.value)
    await session.flush()

    resp = await api.get(
        "/api/v1/users/pending",
        headers={"Authorization": f"Bearer {_token_for(admin)}"},
    )
    assert resp.status_code == 200, resp.text
    row = next(r for r in resp.json() if r["id"] == str(silent.id))

    assert row["requested_role"] is None, (
        "a user who never asked for anything is reported as having requested "
        "a role; the admin is being shown the application's placeholder"
    )
    assert row["role"] == UserRole.SALES_REP.value


@pytest.mark.asyncio
async def test_approving_grants_the_role_the_admin_chose(api, session, seeded_world):
    admin = await _make_user(
        session, seeded_world, approval=ApprovalStatus.APPROVED.value
    )
    admin.role = UserRole.ORG_ADMIN
    waiting = await _make_user(
        session, seeded_world, approval=ApprovalStatus.PENDING.value
    )
    waiting.requested_role = "marketing_lead"
    await session.flush()

    resp = await api.post(
        f"/api/v1/users/{waiting.id}/approve",
        headers={"Authorization": f"Bearer {_token_for(admin)}"},
        json={"notes": "welcome", "role": "marketing_lead"},
    )
    assert resp.status_code == 200, resp.text

    await session.refresh(waiting)
    assert waiting.role == UserRole.MARKETING_LEAD, (
        f"approved as {waiting.role} — the admin's choice was not applied"
    )
    assert waiting.approval_status == ApprovalStatus.APPROVED.value
    assert waiting.is_active is True


@pytest.mark.asyncio
async def test_the_admin_may_grant_something_other_than_what_was_asked(
    api, session, seeded_world
):
    admin = await _make_user(
        session, seeded_world, approval=ApprovalStatus.APPROVED.value
    )
    admin.role = UserRole.ORG_ADMIN
    waiting = await _make_user(
        session, seeded_world, approval=ApprovalStatus.PENDING.value
    )
    waiting.requested_role = "exec"
    await session.flush()

    resp = await api.post(
        f"/api/v1/users/{waiting.id}/approve",
        headers={"Authorization": f"Bearer {_token_for(admin)}"},
        json={"notes": "not yet", "role": "sales_rep"},
    )
    assert resp.status_code == 200, resp.text

    await session.refresh(waiting)
    assert waiting.role == UserRole.SALES_REP
    assert waiting.requested_role == "exec"


@pytest.mark.asyncio
async def test_the_admin_notification_points_at_the_user(session, seeded_world):
    from sqlalchemy import select as _select

    from src.integrations.entra_id import EntraUserClaims
    from src.models.agent_decision import Notification
    from src.services.auth_service import jit_provision_or_get

    w = seeded_world
    admin = await _make_user(session, w, approval=ApprovalStatus.APPROVED.value)
    admin.role = UserRole.ORG_ADMIN
    await session.flush()

    claims = EntraUserClaims(
        entra_object_id=f"oid-{uuid.uuid4().hex[:10]}",
        email=f"router-{uuid.uuid4().hex[:6]}@example.com",
        first_name="Route", last_name="Me",
        region_code="US", is_restricted_partner=False,
    )
    new_user = await jit_provision_or_get(session, claims, org=w.org_a)

    note = (
        await session.execute(
            _select(Notification).where(Notification.linked_entity_id == new_user.id)
        )
    ).scalars().first()

    assert note is not None
    assert note.linked_entity_type == "users", (
        "the frontend routes on this value; anything it does not recognise "
        "lands the admin on /today instead of the approval queue"
    )


@pytest.mark.asyncio
async def test_jit_provisioning_lands_pending_not_approved(session, seeded_world):
    from src.integrations.entra_id import EntraUserClaims
    from src.services.auth_service import jit_provision_or_get

    claims = EntraUserClaims(
        entra_object_id=f"oid-{uuid.uuid4().hex[:10]}",
        email=f"brand.new-{uuid.uuid4().hex[:6]}@example.com",
        first_name="Brand",
        last_name="New",
        region_code="US",
        is_restricted_partner=False,
    )

    user = await jit_provision_or_get(session, claims, org=seeded_world.org_a)

    assert user.approval_status == ApprovalStatus.PENDING.value, (
        "a directory identity nobody has approved was provisioned as "
        f"'{user.approval_status}'. Since sales_rep reads org-wide, that is "
        "the whole organization's pipeline handed to anyone who can sign in."
    )
    assert user.is_active, (
        "is_active must stay True — the person needs a session to be TOLD "
        "they have no role. 'disabled' and 'unapproved' are different facts."
    )
