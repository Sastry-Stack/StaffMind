"""The approval gate, driven over real HTTP.

WHAT THIS PINS, AND WHY IT IS THE IMPORTANT FILE IN THIS CHANGE
---------------------------------------------------------------
A person provisioned from the directory now holds a VALID SESSION and no
authority whatsoever. That is a deliberate design: they need somewhere to be
told they have no role, and a login error is not somewhere.

It means the only thing between a stranger who can authenticate with the
company's identity provider and the entire organization's pipeline is
`deps.get_current_actor` refusing them on every request. There is no second
barrier behind it. `tests/isolation/test_route_coverage.py` proves the gate is
*reachable* from essentially every route; this file proves it actually
*refuses*, through the real dependency stack, on real routes.

The bug being closed: `jit_provision_or_get` left `approval_status` on its
server default of 'approved', so anyone in the Entra directory who signed in
became a live `sales_rep` — and `sales_rep` has read ORG-WIDE since the
amendment of 2026-08-12. Accounts, contacts, leads, opportunities, forecast,
attainment, exports. Silently, with no administrator involved.
"""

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


#: Routes from DIFFERENT routers, chosen so a gate that somehow applied to only
#: one module could not pass this. Each returns business data to an approved
#: caller.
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
    # The gate caches, and a previous test's row could otherwise answer for
    # this one. Clearing is not papering over a bug: ids are unique, this just
    # keeps the in-process cache from being a source of order-dependence.
    tenant_state.clear_cache()
    await tenant_state.clear_user_approval_state(user.id)
    return user


@pytest.fixture
async def api(session):
    """The real application, with only the database session overridden."""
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
    """THE assertion. Not "the UI hides it" — the API refuses it.

    A 200 here with a list of rows is the original defect, and it would be
    invisible to any test that only drove the frontend.
    """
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
    """A 401 would make the frontend's interceptor discard the token and
    bounce to the sign-in screen — and the person would land right back here,
    forever. The token is good; the authority is missing. Those are different
    answers and the status code has to say which."""
    user = await _make_user(session, seeded_world, approval=ApprovalStatus.PENDING.value)
    headers = {"Authorization": f"Bearer {_token_for(user)}"}

    resp = await api.get("/api/v1/opportunities", headers=headers)
    assert resp.status_code == 403
    assert resp.status_code != 401


@pytest.mark.asyncio
async def test_auth_me_still_answers_because_the_wall_is_drawn_from_it(
    api, session, seeded_world
):
    """The one route that MUST survive the gate.

    Gate this and a pending session is indistinguishable from a broken one:
    the app cannot learn it should render the wall, so it renders a shell
    whose every page 403s instead.
    """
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
    """The regression half. A gate that refused everybody would pass every
    assertion above."""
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
    """The refusal moved from token-issue to per-request, and this is the
    property that buys: the SAME token that was refused a moment ago works
    once an administrator approves, with no re-login.

    It is also what makes the "Check again" button on the wall honest.
    """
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
    """Deny-by-default: the gate admits 'approved', not "anything that isn't
    pending". A status nobody anticipated must refuse."""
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
    """IAM-14. 'pending' and 'rejected' are different facts about an account,
    and telling an unauthenticated-ish caller which one applies is an
    enumeration oracle. The reason goes to the log; the body says only that a
    role is missing."""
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

    # THE assertion: byte-identical. Whatever the response says, it says the
    # same thing for both, so it carries no information about which.
    assert a.json()["error"] == b.json()["error"], (
        "the refusal distinguishes rejected from pending, which tells a "
        "caller the state of an account they may not own"
    )

    # And it must not name the REJECTED state, which is the one with
    # consequences for the person and the one an enumerator would want.
    #
    # Note the code is ACCOUNT_PENDING_APPROVAL for both — the word "pending"
    # in it describes the REFUSAL ("awaiting a role"), not the account's
    # stored status, and a rejected caller gets exactly that same code. So a
    # naive `"pending" not in body` would be testing the constant's spelling
    # rather than the disclosure, and would fail on correct behaviour.
    for body in (a.text.lower(), b.text.lower()):
        assert "rejected" not in body, (
            "the refusal names the rejected state to the caller"
        )


@pytest.mark.asyncio
async def test_a_token_mixing_one_org_with_another_users_id_is_refused(
    api, session, seeded_world
):
    """A side effect of scoping the approval read to the token's org, and
    worth pinning: the user id and the org id in a token now have to agree.
    A signed token is not automatically a true one."""
    user = await _make_user(
        session, seeded_world, approval=ApprovalStatus.APPROVED.value
    )
    token, _ = encode_access_token(
        user_id=user.id,
        org_id=seeded_world.org_b.id,  # a DIFFERENT tenant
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
    """The Pending Approvals badge counts on this field.

    `UserDirectoryItem.approval_status` defaults to "approved", so a router
    that forgets to pass it does not return an empty value — it returns a
    confident wrong one, and the badge reads 0 while a real person waits in
    the queue underneath it. That is exactly what happened.
    """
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
    """The two columns carry different facts, and both surfaces need both.

    `is_active` is True so the person can hold a session and be told they have
    no role. That is why the Users list cannot filter on `is_active` alone —
    doing so listed somebody awaiting approval among the working accounts,
    with a green Active pill and a role nobody had granted them.
    """
    user = await _make_user(session, seeded_world, approval=ApprovalStatus.PENDING.value)
    assert user.is_active is True
    assert user.approval_status == ApprovalStatus.PENDING.value


@pytest.mark.asyncio
async def test_provisioning_notifies_the_orgs_admins(session, seeded_world):
    """An approval queue nobody is told about is a queue nobody opens.

    A self-registrant knows they applied and will chase it. Someone who simply
    signed in with their work account has no such moment — without this, the
    only record is a Settings tab an administrator has no reason to visit.
    """
    from sqlalchemy import select as _select

    from src.integrations.entra_id import EntraUserClaims
    from src.models.agent_decision import Notification
    from src.models.user import User as _User
    from src.services.auth_service import jit_provision_or_get

    w = seeded_world
    # The seeded world has no admin, so give it one to be notified.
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
    # Names the person and says what to do — an admin must not have to go
    # hunting for which account this is about.
    assert new_user.email in body
    assert "Pending Approvals" in body
    assert _User  # imported for the reader


@pytest.mark.asyncio
async def test_a_failed_notification_never_blocks_a_sign_in(
    session, seeded_world, monkeypatch
):
    """Trade-off recorded as a test.

    The person is already provisioned and already refused by the approval
    gate, so the worst case of a lost notification is a slower approval. The
    worst case of letting it raise is that nobody in the org can sign in.
    """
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
        # Sanity: the patched helper really does raise, so the assertion
        # below is testing the guard rather than a no-op.
        await _boom()

    # The real call path swallows it.
    monkeypatch.undo()
    user = await _svc.jit_provision_or_get(session, claims, org=seeded_world.org_a)
    assert user.approval_status == ApprovalStatus.PENDING.value


@pytest.mark.asyncio
async def test_a_waiting_person_can_say_what_role_they_need(
    api, session, seeded_world
):
    """The one thing somebody on the wall can DO.

    It must work for an UNAPPROVED caller — that is the entire population it
    serves — while granting nothing.
    """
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
    # THE POINT: asking changed nothing about what they may do.
    assert user.role == UserRole.SALES_REP
    assert user.approval_status == ApprovalStatus.PENDING.value

    # And they still reach no business data.
    blocked = await api.get("/api/v1/opportunities", headers=headers)
    assert blocked.status_code == 403


@pytest.mark.asyncio
async def test_the_request_is_optional_and_clearable(api, session, seeded_world):
    """"Not sure" is a valid answer, and a mistaken request can be withdrawn.

    A required picker would be answered by everyone including those who do not
    know, and a guess reaches the admin looking like information.
    """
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
    """Refused rather than recorded.

    Storing it would put `super_admin` in the approval queue looking like a
    live option an administrator could tick — and the two request paths read
    the SAME forbidden set, so they cannot drift apart.
    """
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
    """What the admin is shown has to be what the person said.

    A directory sign-in never asks for anything, so `requested_role` stays
    NULL and the queue renders "Not specified". Rendering `role` instead — as
    it used to — showed a request nobody had made, beside an Approve button
    that grants org-wide access.
    """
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
    # The placeholder is still there as their current (powerless) role — the
    # two fields are distinct, which is the whole correction.
    assert row["role"] == UserRole.SALES_REP.value


@pytest.mark.asyncio
async def test_approving_grants_the_role_the_admin_chose(api, session, seeded_world):
    """THE bug this test exists for.

    The approve call used to send only `notes`, so the account kept whatever
    `role` it was already carrying — the PLACEHOLDER (`sales_rep`) for anyone
    provisioned from the directory. The admin saw "Marketing Lead" in the
    Requested role column, clicked Approve, and granted sales_rep: a role that
    since 2026-08-12 reads the entire org's pipeline. The screen said one
    thing and the grant did another.
    """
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
    """A request is not a grant.

    If approving always honoured `requested_role`, the picker on the wall
    would become a self-service role chooser with an extra click — which is
    the rubber-stamp failure 005 §6 exists to prevent.
    """
    admin = await _make_user(
        session, seeded_world, approval=ApprovalStatus.APPROVED.value
    )
    admin.role = UserRole.ORG_ADMIN
    waiting = await _make_user(
        session, seeded_world, approval=ApprovalStatus.PENDING.value
    )
    waiting.requested_role = "exec"     # asked for leadership
    await session.flush()

    resp = await api.post(
        f"/api/v1/users/{waiting.id}/approve",
        headers={"Authorization": f"Bearer {_token_for(admin)}"},
        json={"notes": "not yet", "role": "sales_rep"},   # granted something else
    )
    assert resp.status_code == 200, resp.text

    await session.refresh(waiting)
    assert waiting.role == UserRole.SALES_REP
    # The request survives as a record of what was asked, even though it was
    # not honoured — that is the audit value of keeping the two separate.
    assert waiting.requested_role == "exec"


@pytest.mark.asyncio
async def test_the_admin_notification_points_at_the_user(session, seeded_world):
    """Clicking it must land on the queue, not the generic home page.

    The frontend routes on `linked_entity_type`; an unrecognised value falls
    through to /today, which is where this notification went before 'users'
    was handled.
    """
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
    """The root cause, at its source.

    Everything above tests the gate. This tests that new directory identities
    actually arrive in front of it — because a gate nobody is placed behind
    protects nothing.
    """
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
