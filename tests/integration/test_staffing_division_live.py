"""Staffing division — the partition and the Staffing workflow, over real HTTP.

Tombstone for the Staffing division (2026-11-25, CLAUDE.md hard rule: a
Staffing user must see nothing of Services and vice versa — "like a separate
org"). Driven through the real application with only the DB session swapped,
so the request path that decides the division (`core/deps.py`) is the one
under test, not a hand-built actor.

The CONTROL runs first: a Services user still sees their Services rows. Every
absence asserted after it would pass vacuously if the partition hid everything.
"""

from __future__ import annotations

import uuid

import pytest
from httpx import ASGITransport, AsyncClient

from src.core import tenant_state
from src.core.security import encode_access_token
from src.db.division_scope import set_session_division
from src.db.session import get_db_session
from src.main import create_app
from src.models.account import Account
from src.models.contact import Contact
from src.models.user import User, UserRole

pytestmark = pytest.mark.integration


def _token(user: User) -> str:
    token, _ = encode_access_token(
        user_id=user.id,
        org_id=user.org_id,
        role=user.role.value,
        region_id=user.region_id,
        is_restricted_partner=user.is_restricted_partner,
    )
    return token


def _h(user: User, division: str | None = None) -> dict[str, str]:
    h = {"Authorization": f"Bearer {_token(user)}"}
    if division:
        h["X-StaffMind-Division"] = division
    return h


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
async def world(session, seeded_world):
    """seeded_world + a Staffing team and a Staffing account with a hiring
    manager. seeded_world's accounts (A1 Inc / A2 Inc) are Services rows."""
    w = seeded_world
    sfx = uuid.uuid4().hex[:6]

    def mk(role: UserRole, name: str, division: str) -> User:
        return User(
            org_id=w.org_a.id,
            email=f"{name}-{sfx}@example.com",
            first_name=name.title(),
            last_name="Test",
            role=role,
            region_id=w.region_a1.id,
            division=division,
            approval_status="approved",
        )

    w.head = mk(UserRole.STAFFING_HEAD, "head", "staffing")
    w.am = mk(UserRole.ACCOUNT_MANAGER, "am", "staffing")
    w.recruiter = mk(UserRole.RECRUITER, "recruiter", "staffing")
    w.admin = mk(UserRole.ORG_ADMIN, "admin", "services")
    session.add_all([w.head, w.am, w.recruiter, w.admin])
    await session.flush()

    w.st_account = Account(
        org_id=w.org_a.id,
        division="staffing",
        name=f"Staffing Client {sfx}",
        normalized_name=f"staffing client {sfx}",
        region_id=w.region_a1.id,
        agreement_status="msa_active",
    )
    session.add(w.st_account)
    await session.flush()
    w.hm = Contact(
        org_id=w.org_a.id,
        division="staffing",
        account_id=w.st_account.id,
        first_name="Dana",
        last_name="Brooks",
        email=f"dana-{sfx}@client.com",
        is_hiring_manager=True,
        contact_department="Mainframe",
    )
    w.plain = Contact(
        org_id=w.org_a.id,
        division="staffing",
        account_id=w.st_account.id,
        first_name="Kevin",
        last_name="Shaw",
        email=f"kevin-{sfx}@client.com",
    )
    session.add_all([w.hm, w.plain])
    await session.flush()
    tenant_state.clear_cache()
    for u in (w.head, w.am, w.recruiter, w.admin, w.user_rep_a1):
        await tenant_state.clear_user_access_policy(u.id)
    return w


def _names(resp) -> set[str]:
    assert resp.status_code == 200, resp.text[:400]
    return {row["name"] for row in resp.json()["items"]}


# ---------------------------------------------------------------- the control


@pytest.mark.asyncio
async def test_a_services_user_still_sees_services_accounts(api, world) -> None:
    names = _names(await api.get("/api/v1/accounts?page_size=200", headers=_h(world.user_rep_a1)))
    assert "A1 Inc" in names and "A2 Inc" in names


# ---------------------------------------------------------------- the partition


# These two probe the DIVISION partition, and they used to do it with
# `world.recruiter`. Since 0105 a recruiter cannot reach /accounts at all
# (RECRUITER_ROUTE_PREFIXES — the persona, not the partition), so that actor
# can no longer express the rule: it would 403 before any division filter ran,
# and the test would pass for the wrong reason.
#
# Re-pointed at `world.am`, the account manager — still Staffing, still inside
# the partition, and still able to open the screen the assertion is about.
# Same move the 2026-08-12 region amendment made when `sales_rep` stopped
# being able to demonstrate region scope.


@pytest.mark.asyncio
async def test_services_never_sees_staffing_and_staffing_never_sees_services(api, world) -> None:
    services = _names(
        await api.get("/api/v1/accounts?page_size=200", headers=_h(world.user_rep_a1))
    )
    staffing = _names(await api.get("/api/v1/accounts?page_size=200", headers=_h(world.am)))
    assert world.st_account.name not in services
    assert world.st_account.name in staffing
    assert "A1 Inc" not in staffing and "A2 Inc" not in staffing


@pytest.mark.asyncio
async def test_a_record_of_the_other_division_is_a_404_not_a_403(api, world) -> None:
    r = await api.get(f"/api/v1/accounts/{world.account_a1.id}", headers=_h(world.am))
    assert r.status_code == 404
    r = await api.get(f"/api/v1/accounts/{world.st_account.id}", headers=_h(world.user_rep_a1))
    assert r.status_code == 404


@pytest.mark.asyncio
async def test_a_staffing_user_creates_staffing_rows(api, world, session) -> None:
    r = await api.post(
        "/api/v1/accounts",
        headers=_h(world.am),
        json={
            "name": f"New Client {uuid.uuid4().hex[:5]}",
            "region_id": str(world.region_a1.id),
            "agreement_status": "none",
        },
    )
    assert r.status_code == 201, r.text
    assert r.json()["division"] == "staffing"
    # …which the Services rep cannot see.
    names = _names(await api.get("/api/v1/accounts?page_size=200", headers=_h(world.user_rep_a1)))
    assert r.json()["name"] not in names


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "path",
    [
        "/api/v1/opportunities",
        "/api/v1/leads",
        "/api/v1/today",
        "/api/v1/reports/bob-cockpit",
        "/api/v1/targets",
    ],
)
async def test_staffing_is_denied_every_services_surface(api, world, path) -> None:
    r = await api.get(path, headers=_h(world.recruiter))
    assert r.status_code == 403, f"{path} -> {r.status_code}"


@pytest.mark.asyncio
async def test_a_services_user_cannot_reach_staffing_even_with_the_header(api, world) -> None:
    r = await api.get("/api/v1/staffing/leads", headers=_h(world.user_rep_a1, "staffing"))
    assert r.status_code == 403
    # …and their Services data is unchanged by sending it.
    names = _names(
        await api.get("/api/v1/accounts?page_size=200", headers=_h(world.user_rep_a1, "staffing"))
    )
    assert "A1 Inc" in names and world.st_account.name not in names


@pytest.mark.asyncio
async def test_an_admin_switches_division_by_header(api, world) -> None:
    services = _names(await api.get("/api/v1/accounts?page_size=200", headers=_h(world.admin)))
    staffing = _names(
        await api.get("/api/v1/accounts?page_size=200", headers=_h(world.admin, "staffing"))
    )
    assert "A1 Inc" in services and world.st_account.name not in services
    assert world.st_account.name in staffing and "A1 Inc" not in staffing


# ---------------------------------------------------------------- users


@pytest.mark.asyncio
async def test_admin_creates_a_staffing_user_and_role_must_fit(api, world) -> None:
    base = {"first_name": "New", "last_name": "Person", "region_id": str(world.region_a1.id)}
    ok = await api.post(
        "/api/v1/users",
        headers=_h(world.admin),
        json={
            **base,
            "email": f"rec-{uuid.uuid4().hex[:6]}@example.com",
            "role": "recruiter",
            "division": "staffing",
        },
    )
    assert ok.status_code == 201, ok.text
    assert ok.json()["division"] == "staffing"
    bad = await api.post(
        "/api/v1/users",
        headers=_h(world.admin),
        json={**base, "email": f"x-{uuid.uuid4().hex[:6]}@example.com", "role": "recruiter"},
    )
    assert bad.status_code == 422  # a Staffing role in the default (Services) division
    bad2 = await api.post(
        "/api/v1/users",
        headers=_h(world.admin),
        json={
            **base,
            "email": f"y-{uuid.uuid4().hex[:6]}@example.com",
            "role": "sales_rep",
            "division": "staffing",
        },
    )
    assert bad2.status_code == 422
    default = await api.post(
        "/api/v1/users",
        headers=_h(world.admin),
        json={**base, "email": f"z-{uuid.uuid4().hex[:6]}@example.com", "role": "sales_rep"},
    )
    assert default.status_code == 201 and default.json()["division"] == "services"


# ---------------------------------------------------------------- workflow


async def _lead(api, world, **kw):
    body = {
        "subject": f"Mainframe modernization {uuid.uuid4().hex[:5]}",
        "account_id": str(world.st_account.id),
        "staffing_type": "tm_consulting",
        "lead_origin": "sales_outreach",
        "hiring_manager_contact_id": str(world.hm.id),
        "estimated_positions": 8,
        **kw,
    }
    r = await api.post("/api/v1/staffing/leads", headers=_h(world.am), json=body)
    assert r.status_code == 201, r.text
    return r.json()


@pytest.mark.asyncio
async def test_the_worked_example_end_to_end(api, world) -> None:
    """AT&T → Dana → lead → ONE requirement, 3 roles (4 + 3 + 1 = 8 positions)
    → 4 won, 4 lost → the requirement closes by itself and the leaderboard
    counts it.

    This was three sibling requirements until 2026-12-01. One requirement
    holding three roles is what Srikanth described — "mainframe modernization
    requires QA, requires program manager, requires mainframe developer" —
    and what conversion now produces, so the worked example and the domain
    finally say the same thing.
    """
    lead = await _lead(api, world)
    assert lead["status"] == "new" and lead["hiring_manager_name"] == "Dana Brooks"

    conv = await api.post(
        f"/api/v1/staffing/leads/{lead['id']}/convert",
        headers=_h(world.am),
        json={
            "title": "Mainframe modernization",
            "roles": [
                {"title": "Mainframe Developer", "staffing_type": "tm_consulting", "positions": 4},
                {"title": "Mainframe Tester", "staffing_type": "tm_consulting", "positions": 3},
                {"title": "Program Manager", "staffing_type": "full_time", "positions": 1},
            ],
        },
    )
    assert conv.status_code == 200, conv.text
    body = conv.json()
    assert body["status"] == "closed_won"
    assert len(body["requirements"]) == 1, "three roles, one engagement"
    assert body["requirements"][0]["positions_total"] == 8

    req_id = body["requirements"][0]["id"]
    detail = (await api.get(f"/api/v1/staffing/requirements/{req_id}", headers=_h(world.am))).json()
    assert [x["title"] for x in detail["roles"]] == [
        "Mainframe Developer",
        "Mainframe Tester",
        "Program Manager",
    ]

    plan = {
        "Mainframe Developer": ["won", "won", "lost", "lost"],
        "Mainframe Tester": ["won", "lost", "lost"],
        "Program Manager": ["won"],
    }
    by_role = {x["id"]: x["title"] for x in detail["roles"]}
    seats: dict[str, list[dict]] = {t: [] for t in plan}
    for pos in detail["positions"]:
        seats[by_role[pos["role_id"]]].append(pos)

    for role_title, outcomes in plan.items():
        assert len(seats[role_title]) == len(outcomes)
        for pos, outcome in zip(seats[role_title], outcomes, strict=True):
            r = await api.post(
                f"/api/v1/staffing/requirements/{req_id}/positions/{pos['id']}/decide",
                headers=_h(world.am),
                json={"outcome": outcome, "reason": "n/a" if outcome == "lost" else None},
            )
            assert r.status_code == 200, r.text

    # Status is DERIVED two levels up: every seat decided ⇒ every role closed
    # ⇒ the requirement closed. Nothing wrote "closed" anywhere.
    final = (await api.get(f"/api/v1/staffing/requirements/{req_id}", headers=_h(world.am))).json()
    assert final["status"] == "closed"
    assert {x["status"] for x in final["roles"]} == {"closed"}

    lb = (await api.get("/api/v1/staffing/leaderboard?period=all", headers=_h(world.head))).json()
    me = next(x for x in lb["leaders"] if x["user_id"] == str(world.am.id))
    assert (me["positions_won"], me["positions_lost"]) == (4, 4)
    assert me["fill_rate"] == 0.5


@pytest.mark.asyncio
async def test_lost_needs_a_reason_and_a_decided_seat_cannot_be_redecided(api, world) -> None:
    lead = await _lead(api, world)
    conv = (
        await api.post(
            f"/api/v1/staffing/leads/{lead['id']}/convert",
            headers=_h(world.am),
            json={
                "requirements": [{"title": "Dev", "staffing_type": "tm_consulting", "positions": 2}]
            },
        )
    ).json()
    rid = conv["requirements"][0]["id"]
    pos = (await api.get(f"/api/v1/staffing/requirements/{rid}", headers=_h(world.am))).json()[
        "positions"
    ]
    url = f"/api/v1/staffing/requirements/{rid}/positions/{pos[0]['id']}/decide"
    assert (await api.post(url, headers=_h(world.am), json={"outcome": "lost"})).status_code == 422
    assert (await api.post(url, headers=_h(world.am), json={"outcome": "won"})).status_code == 200
    assert (
        await api.post(url, headers=_h(world.am), json={"outcome": "lost", "reason": "x"})
    ).status_code == 409


@pytest.mark.asyncio
async def test_only_the_staffing_head_undoes_a_win_and_history_keeps_it(api, world) -> None:
    lead = await _lead(api, world)
    conv = (
        await api.post(
            f"/api/v1/staffing/leads/{lead['id']}/convert",
            headers=_h(world.am),
            json={
                "requirements": [{"title": "Dev", "staffing_type": "tm_consulting", "positions": 1}]
            },
        )
    ).json()
    rid = conv["requirements"][0]["id"]
    pid = (await api.get(f"/api/v1/staffing/requirements/{rid}", headers=_h(world.am))).json()[
        "positions"
    ][0]["id"]
    await api.post(
        f"/api/v1/staffing/requirements/{rid}/positions/{pid}/decide",
        headers=_h(world.am),
        json={"outcome": "won"},
    )
    reopen = f"/api/v1/staffing/requirements/{rid}/positions/{pid}/reopen"
    assert (
        await api.post(reopen, headers=_h(world.am), json={"reason": "oops"})
    ).status_code == 403
    r = await api.post(
        reopen, headers=_h(world.head), json={"reason": "Candidate left in week one"}
    )
    assert r.status_code == 200 and r.json()["status"] == "open"
    actions = [h["action"] for h in r.json()["history"]]
    assert "staffing.position_won" in actions and "staffing.position_reopened" in actions


@pytest.mark.asyncio
async def test_adding_positions_never_rewrites_decided_ones(api, world) -> None:
    lead = await _lead(api, world)
    conv = (
        await api.post(
            f"/api/v1/staffing/leads/{lead['id']}/convert",
            headers=_h(world.am),
            json={
                "requirements": [{"title": "Dev", "staffing_type": "tm_consulting", "positions": 1}]
            },
        )
    ).json()
    rid = conv["requirements"][0]["id"]
    pid = (await api.get(f"/api/v1/staffing/requirements/{rid}", headers=_h(world.am))).json()[
        "positions"
    ][0]["id"]
    await api.post(
        f"/api/v1/staffing/requirements/{rid}/positions/{pid}/decide",
        headers=_h(world.am),
        json={"outcome": "won"},
    )
    r = await api.post(
        f"/api/v1/staffing/requirements/{rid}/positions",
        headers=_h(world.am),
        json={"count": 2, "reason": "Client asked for two more"},
    )
    body = r.json()
    assert (
        body["positions_total"],
        body["positions_won"],
        body["positions_open"],
        body["status"],
    ) == (3, 1, 2, "open")


@pytest.mark.asyncio
async def test_a_lead_is_raised_against_a_hiring_manager_only(api, world) -> None:
    r = await api.post(
        "/api/v1/staffing/leads",
        headers=_h(world.am),
        json={
            "subject": f"Bad HM {uuid.uuid4().hex[:5]}",
            "account_id": str(world.st_account.id),
            "staffing_type": "full_time",
            "lead_origin": "sales_outreach",
            "hiring_manager_contact_id": str(world.plain.id),
        },
    )
    assert r.status_code == 422


@pytest.mark.asyncio
async def test_staffing_work_cannot_be_assigned_to_a_services_user(api, world) -> None:
    lead = await _lead(api, world)
    r = await api.post(
        f"/api/v1/staffing/leads/{lead['id']}/reassign",
        headers=_h(world.head),
        json={"owner_user_id": str(world.user_rep_a1.id)},
    )
    assert r.status_code == 422
    r = await api.post(
        f"/api/v1/staffing/leads/{lead['id']}/reassign",
        headers=_h(world.head),
        json={"owner_user_id": str(world.recruiter.id)},
    )
    assert r.status_code == 200 and r.json()["owner_user_id"] == str(world.recruiter.id)


@pytest.mark.asyncio
async def test_disqualify_needs_a_reason_and_a_recruiter_cannot_touch_others_leads(
    api, world
) -> None:
    lead = await _lead(api, world)
    url = f"/api/v1/staffing/leads/{lead['id']}/status"
    assert (
        await api.post(url, headers=_h(world.am), json={"status": "disqualified"})
    ).status_code == 422
    assert (
        await api.post(url, headers=_h(world.recruiter), json={"status": "working"})
    ).status_code == 403
    r = await api.post(
        url, headers=_h(world.am), json={"status": "disqualified", "reason": "No budget"}
    )
    # Sent as `disqualified` above — still accepted — and emitted as the
    # canonical word. This pair IS the alias coverage: if the edge stopped
    # normalising, the request would be refused as an illegal transition.
    assert r.status_code == 200 and r.json()["status"] == "closed_lost"


@pytest.mark.asyncio
async def test_snapshot_counts_agreement_and_dormancy(api, world) -> None:
    snap = (await api.get("/api/v1/staffing/accounts/snapshot", headers=_h(world.head))).json()
    assert snap["total"] >= 1 and snap["with_agreement"] >= 1
    # The seeded Staffing account has no activity at all -> dormant.
    dormant = _names(
        await api.get("/api/v1/accounts?dormant_days=30&page_size=200", headers=_h(world.head))
    )
    assert world.st_account.name in dormant


@pytest.mark.asyncio
async def test_staffing_team_lists_only_staffing_people(api, world) -> None:
    r = await api.get("/api/v1/users/staffing-team", headers=_h(world.recruiter))
    assert r.status_code == 200
    ids = {u["id"] for u in r.json()}
    assert {str(world.head.id), str(world.am.id), str(world.recruiter.id)} <= ids
    assert str(world.user_rep_a1.id) not in ids


@pytest.mark.asyncio
async def test_system_sessions_are_unfiltered(session, world) -> None:
    """No division on the session (Celery, seeds) sees both partitions — and
    pinning one filters the other out."""
    from sqlalchemy import select

    session.info.pop("staffmind_division", None)
    both = {
        n
        for (n,) in (
            await session.execute(select(Account.name).where(Account.org_id == world.org_a.id))
        ).all()
    }
    assert "A1 Inc" in both and world.st_account.name in both
    set_session_division(session, "staffing")
    only = {
        n
        for (n,) in (
            await session.execute(select(Account.name).where(Account.org_id == world.org_a.id))
        ).all()
    }
    assert world.st_account.name in only and "A1 Inc" not in only
    session.info.pop("staffmind_division", None)


# ---------------------------------------------------------------- V1 screens (2026-11-25)


@pytest.mark.asyncio
async def test_an_unassigned_lead_is_the_teams_to_take(api, world) -> None:
    lead = await _lead(api, world, unassigned=True)
    assert lead["owner_user_id"] is None
    summary = (await api.get("/api/v1/staffing/summary/leads", headers=_h(world.head))).json()
    assert summary["unassigned"] >= 1
    only = (await api.get("/api/v1/staffing/leads?unassigned=true", headers=_h(world.head))).json()
    assert lead["id"] in {r["id"] for r in only["items"]}
    # An Account Executive takes it. A RECRUITER no longer reaches leads at
    # all (2026-12-10 - leads are not a recruiter's screen), so cannot.
    refused = await api.post(
        f"/api/v1/staffing/leads/{lead['id']}/reassign",
        headers=_h(world.recruiter),
        json={"owner_user_id": str(world.recruiter.id)},
    )
    assert refused.status_code == 403, refused.text
    r = await api.post(
        f"/api/v1/staffing/leads/{lead['id']}/reassign",
        headers=_h(world.am),
        json={"owner_user_id": str(world.am.id)},
    )
    assert r.status_code == 200 and r.json()["owner_user_id"] == str(world.am.id)


@pytest.mark.asyncio
async def test_logging_on_a_contact_moves_its_accounts_last_contact(api, world) -> None:
    """The reported bug: a call logged on a contact must move Last contact on
    the contact AND on its account, and lift the account out of Dormant."""
    import datetime as dt

    before = (
        await api.get(
            f"/api/v1/staffing/stats/accounts?ids={world.st_account.id}", headers=_h(world.am)
        )
    ).json()[str(world.st_account.id)]
    assert before["status"] == "dormant" and before["last_activity_at"] is None

    r = await api.post(
        "/api/v1/activities",
        headers=_h(world.am),
        json={
            "activity_type": "call",
            "occurred_at": dt.datetime.now(dt.UTC).isoformat(),
            "subject": "Call with Dana",
            "contact_id": str(world.hm.id),
        },
    )
    assert r.status_code == 201, r.text

    acct = (
        await api.get(
            f"/api/v1/staffing/stats/accounts?ids={world.st_account.id}", headers=_h(world.am)
        )
    ).json()[str(world.st_account.id)]
    assert acct["status"] == "active" and acct["last_activity_subject"] == "Call with Dana"
    contact = (
        await api.get(f"/api/v1/staffing/stats/contacts?ids={world.hm.id}", headers=_h(world.am))
    ).json()[str(world.hm.id)]
    assert contact["last_contact_at"] is not None
    dormant = _names(
        await api.get("/api/v1/accounts?dormant_days=30&page_size=200", headers=_h(world.am))
    )
    assert world.st_account.name not in dormant


@pytest.mark.asyncio
async def test_a_scheduled_activity_is_not_contact_yet(api, world) -> None:
    import datetime as dt

    await api.post(
        "/api/v1/activities",
        headers=_h(world.am),
        json={
            "activity_type": "meeting",
            "occurred_at": (dt.datetime.now(dt.UTC) + dt.timedelta(days=3)).isoformat(),
            "subject": "Planned meeting",
            "account_id": str(world.st_account.id),
        },
    )
    acct = (
        await api.get(
            f"/api/v1/staffing/stats/accounts?ids={world.st_account.id}", headers=_h(world.am)
        )
    ).json()[str(world.st_account.id)]
    assert acct["last_activity_at"] is None and acct["status"] == "dormant"


@pytest.mark.asyncio
async def test_a_requirement_shows_its_own_activity(api, world) -> None:
    """An activity logged on a requirement page shows in THAT requirement's
    Activity panel (and still on its lead), next to the requirement's own
    story: created, a seat won. A sibling requirement does not show it."""
    import datetime as dt

    lead = await _lead(api, world)
    # Two SIBLING requirements, which since 2026-12-01 is two acts: conversion
    # makes one engagement, and a second is added to the won lead afterwards.
    # (Two rows in one conversion are two ROLES of one requirement now, which
    # would not give this test the sibling it needs.)
    conv = await api.post(
        f"/api/v1/staffing/leads/{lead['id']}/convert",
        headers=_h(world.am),
        json={
            "title": "Logged on",
            "roles": [{"title": "Logged on", "staffing_type": "tm_consulting", "positions": 2}],
        },
    )
    assert conv.status_code == 200, conv.text
    rid = conv.json()["requirements"][0]["id"]

    sib_r = await api.post(
        "/api/v1/staffing/requirements",
        headers=_h(world.am),
        json={
            "lead_id": lead["id"],
            "title": "Sibling",
            "roles": [{"title": "Sibling", "staffing_type": "tm_consulting", "positions": 1}],
        },
    )
    assert sib_r.status_code == 201, sib_r.text
    sib = sib_r.json()["id"]

    r = await api.post(
        "/api/v1/activities",
        headers=_h(world.am),
        json={
            "activity_type": "call",
            "occurred_at": dt.datetime.now(dt.UTC).isoformat(),
            "subject": "Shortlist review with Dana",
            "requirement_id": rid,
            "lead_id": lead["id"],
            "account_id": str(world.st_account.id),
        },
    )
    assert r.status_code == 201, r.text
    assert r.json()["requirement_id"] == rid

    det = (await api.get(f"/api/v1/staffing/requirements/{rid}", headers=_h(world.am))).json()
    r = await api.post(
        f"/api/v1/staffing/requirements/{rid}/positions/{det['positions'][0]['id']}/decide",
        headers=_h(world.am),
        json={"outcome": "won"},
    )
    assert r.status_code == 200, r.text

    async def feed(kind: str, eid: str) -> list[str]:
        r = await api.get(f"/api/v1/staffing/timeline?kind={kind}&id={eid}", headers=_h(world.am))
        assert r.status_code == 200, r.text
        return [x["title"] for x in r.json()]

    mine = await feed("requirement", rid)
    assert "Shortlist review with Dana" in mine
    # A position is named by its number WITHIN its role, with the role (2026-12-09).
    assert "Opportunity created" in mine
    assert any(t.startswith("Position 1 of ") and t.endswith(" won") for t in mine)
    assert "Shortlist review with Dana" not in await feed("requirement", sib)
    assert "Shortlist review with Dana" in await feed("lead", lead["id"])

    # The link is checked like every other anchor: a Services rep cannot hang
    # an activity on a Staffing requirement (the division hides it).
    r = await api.post(
        "/api/v1/activities",
        headers=_h(world.user_rep_a1),
        json={
            "activity_type": "note",
            "occurred_at": dt.datetime.now(dt.UTC).isoformat(),
            "subject": "x",
            "requirement_id": rid,
        },
    )
    assert r.status_code in (403, 404), r.text


@pytest.mark.asyncio
async def test_the_feed_tells_the_story_of_a_lead(api, world) -> None:
    lead = await _lead(api, world)
    await api.post(
        f"/api/v1/staffing/leads/{lead['id']}/convert",
        headers=_h(world.am),
        json={
            "requirements": [
                {
                    "title": "Dev",
                    "staffing_type": "tm_consulting",
                    "positions": 2,
                    "start_date": "2027-01-05",
                }
            ]
        },
    )
    items = (
        await api.get(f"/api/v1/staffing/timeline?kind=lead&id={lead['id']}", headers=_h(world.am))
    ).json()
    titles = [i["title"] for i in items]
    assert "Lead created" in titles and "Hiring manager identified" in titles
    assert any(t.startswith("Converted to 1 opportunity") for t in titles)
    acct_titles = [
        i["title"]
        for i in (
            await api.get(
                f"/api/v1/staffing/timeline?kind=account&id={world.st_account.id}",
                headers=_h(world.am),
            )
        ).json()
    ]
    assert "Lead converted" in acct_titles
    req = (await api.get(f"/api/v1/staffing/leads/{lead['id']}", headers=_h(world.am))).json()
    assert req["requirements"][0]["start_date"] == "2027-01-05"
    assert req["converted_at"] is not None
    # A converted lead stays editable (its notes are still the record of the need).
    r = await api.patch(
        f"/api/v1/staffing/leads/{lead['id']}",
        headers=_h(world.am),
        json={"description": "Updated"},
    )
    assert r.status_code == 200


@pytest.mark.asyncio
async def test_the_dashboard_counts_real_rows(api, world) -> None:
    lead = await _lead(api, world)
    conv = (
        await api.post(
            f"/api/v1/staffing/leads/{lead['id']}/convert",
            headers=_h(world.am),
            json={"requirements": [{"title": "Dev", "staffing_type": "full_time", "positions": 3}]},
        )
    ).json()
    rid = conv["requirements"][0]["id"]
    pos = (await api.get(f"/api/v1/staffing/requirements/{rid}", headers=_h(world.am))).json()[
        "positions"
    ]
    await api.post(
        f"/api/v1/staffing/requirements/{rid}/positions/{pos[0]['id']}/decide",
        headers=_h(world.am),
        json={"outcome": "won"},
    )
    d = (await api.get("/api/v1/staffing/dashboard?period=all", headers=_h(world.head))).json()
    assert d["positions"]["total"] >= 3 and d["positions"]["won"] >= 1
    assert d["cards"]["open_positions"] == d["positions"]["open"]
    ft = next(r for r in d["requirements_by_type"]["rows"] if r["staffing_type"] == "full_time")
    assert ft["count"] >= 1
    assert any(t["user_id"] == str(world.am.id) for t in d["top_positions_won"])
    # The export goes through the ONE audited exit.
    r = await api.get("/api/v1/staffing/dashboard/export.csv?period=all", headers=_h(world.head))
    assert r.status_code == 200 and "Positions" in r.text


@pytest.mark.asyncio
async def test_staffing_contact_fields_round_trip(api, world) -> None:
    r = await api.patch(
        f"/api/v1/contacts/{world.hm.id}",
        headers=_h(world.am),
        json={
            "reports_to": "VP, IT",
            "team_size": "About 60",
            "hires_for": "Mainframe",
            "location": "Dallas, TX",
            "next_follow_up_on": "2026-12-01",
            "next_follow_up_note": "Ask about 2027 plans",
        },
    )
    assert r.status_code == 200, r.text
    c = (await api.get(f"/api/v1/contacts/{world.hm.id}", headers=_h(world.am))).json()
    assert (c["reports_to"], c["location"], c["next_follow_up_on"]) == (
        "VP, IT",
        "Dallas, TX",
        "2026-12-01",
    )
    feed = (
        await api.get(
            f"/api/v1/staffing/timeline?kind=contact&id={world.hm.id}", headers=_h(world.am)
        )
    ).json()
    assert feed[0]["kind"] == "follow_up" and feed[0]["detail"] == "Ask about 2027 plans"


@pytest.mark.asyncio
@pytest.mark.parametrize("dataset", ["accounts", "contacts"])
async def test_a_staffing_user_can_export_their_lists(api, world, dataset) -> None:
    """Export on the Staffing Accounts/Contacts lists 403'd: the route is
    `/exports/accounts.csv` and the allow-list matched segments only. The file
    must come back, and hold Staffing rows only."""
    r = await api.get(f"/api/v1/exports/{dataset}.csv", headers=_h(world.am))
    assert r.status_code == 200, r.text
    body = r.text
    if dataset == "accounts":
        assert world.st_account.name in body
        assert world.account_a1.name not in body
    # The Services-only exports stay closed to Staffing.
    r = await api.get("/api/v1/exports/opportunities.csv", headers=_h(world.am))
    assert r.status_code == 403


@pytest.mark.asyncio
async def test_every_accounts_card_lists_exactly_what_it_counts(api, world, session) -> None:
    """Each Accounts summary card is a drill: clicking it lists the accounts it
    counts. The list filter and the card are the SAME rule, so the list total
    always equals the number on the card."""
    from datetime import date, timedelta

    sfx = uuid.uuid4().hex[:5]
    no_msa = Account(
        org_id=world.org_a.id,
        division="staffing",
        name=f"No MSA {sfx}",
        normalized_name=f"no msa {sfx}",
        region_id=world.region_a1.id,
        agreement_status="previously_pursued",
    )
    expired = Account(
        org_id=world.org_a.id,
        division="staffing",
        name=f"Expired MSA {sfx}",
        normalized_name=f"expired msa {sfx}",
        region_id=world.region_a1.id,
        agreement_status="msa_active",
        agreement_end_date=date.today() - timedelta(days=1),
    )
    session.add_all([no_msa, expired])
    await session.flush()

    # An open lead on `no_msa`; a lead on the main account converted into an
    # open requirement (a converted lead is not open any more).
    await _lead(api, world, account_id=str(no_msa.id), hiring_manager_contact_id=None)
    lead = await _lead(api, world)
    conv = await api.post(
        f"/api/v1/staffing/leads/{lead['id']}/convert",
        headers=_h(world.am),
        json={"requirements": [{"title": "Dev", "staffing_type": "tm_consulting", "positions": 2}]},
    )
    assert conv.status_code == 200, conv.text

    summary = (await api.get("/api/v1/staffing/summary/accounts", headers=_h(world.am))).json()

    async def drill(flag: str) -> tuple[int, set[str]]:
        r = await api.get(f"/api/v1/accounts?page_size=200&{flag}=true", headers=_h(world.am))
        assert r.status_code == 200, r.text
        return r.json()["total"], _names(r)

    total, names = await drill("has_agreement")
    assert total == summary["with_agreement"]
    assert world.st_account.name in names
    assert no_msa.name not in names and expired.name not in names  # expired MSA is not "in place"

    total, names = await drill("has_open_leads")
    assert total == summary["with_open_leads"]
    assert no_msa.name in names and world.st_account.name not in names

    total, names = await drill("has_open_requirements")
    assert total == summary["with_open_requirements"]
    assert world.st_account.name in names and no_msa.name not in names

    # Export of a drilled view is the same rows.
    r = await api.get("/api/v1/exports/accounts.csv?has_open_leads=true", headers=_h(world.am))
    assert r.status_code == 200 and no_msa.name in r.text and world.st_account.name not in r.text

    # Services is untouched: the flags never surface a Staffing row there.
    r = await api.get(
        "/api/v1/accounts?page_size=200&has_open_leads=true", headers=_h(world.user_rep_a1)
    )
    assert no_msa.name not in _names(r)


@pytest.mark.asyncio
async def test_the_positions_donut_drills_to_requirements_with_that_outcome(api, world) -> None:
    """Today's donut: Won / Lost open the requirements holding a seat with
    that outcome — not the whole list (which is what Won and Lost showed)."""
    lead = await _lead(api, world)
    conv = await api.post(
        f"/api/v1/staffing/leads/{lead['id']}/convert",
        headers=_h(world.am),
        json={
            "title": "Won one",
            "roles": [{"title": "Seat", "staffing_type": "tm_consulting", "positions": 1}],
        },
    )
    assert conv.status_code == 200, conv.text
    # Three SIBLING requirements, which since 2026-12-01 takes three acts:
    # conversion makes ONE engagement, and the rest are added to the won lead.
    # (Three rows in one conversion are three ROLES of one requirement now,
    # and this test is about telling REQUIREMENTS apart in the donut drill.)
    by_title = {"Won one": conv.json()["requirements"][0]}
    for extra in ("Lost one", "Still open"):
        r = await api.post(
            "/api/v1/staffing/requirements",
            headers=_h(world.am),
            json={
                "lead_id": lead["id"],
                "title": extra,
                "roles": [{"title": "Seat", "staffing_type": "tm_consulting", "positions": 1}],
            },
        )
        assert r.status_code == 201, r.text
        by_title[extra] = r.json()
    for title, outcome in (("Won one", "won"), ("Lost one", "lost")):
        rid = by_title[title]["id"]
        det = (await api.get(f"/api/v1/staffing/requirements/{rid}", headers=_h(world.am))).json()
        r = await api.post(
            f"/api/v1/staffing/requirements/{rid}/positions/{det['positions'][0]['id']}/decide",
            headers=_h(world.am),
            json={"outcome": outcome, "reason": "n/a" if outcome == "lost" else None},
        )
        assert r.status_code == 200, r.text

    async def titles(outcome: str) -> set[str]:
        r = await api.get(
            f"/api/v1/staffing/requirements?page_size=200&position_outcome={outcome}",
            headers=_h(world.am),
        )
        assert r.status_code == 200, r.text
        return {x["title"] for x in r.json()["items"]}

    assert {"Won one"} <= await titles("won")
    assert not ({"Lost one", "Still open"} & await titles("won"))
    assert {"Lost one"} <= await titles("lost")
    assert not ({"Won one", "Still open"} & await titles("lost"))
    assert {"Still open"} <= await titles("open")
    bad = await api.get(
        "/api/v1/staffing/requirements?position_outcome=maybe", headers=_h(world.am)
    )
    assert bad.status_code == 422

    # The Requirements page cards: each seat card's list holds exactly the
    # seats the card counts (summed across the listed requirements).
    summary = (await api.get("/api/v1/staffing/summary/requirements", headers=_h(world.am))).json()
    for outcome, key, col in (
        ("won", "won", "positions_won"),
        ("lost", "lost", "positions_lost"),
        ("open", "open_positions", "positions_open"),
    ):
        r = await api.get(
            f"/api/v1/staffing/requirements?page_size=200&position_outcome={outcome}",
            headers=_h(world.am),
        )
        body = r.json()
        assert sum(x[col] for x in body["items"]) == summary[key]
        assert all(x[col] > 0 for x in body["items"])


@pytest.mark.asyncio
async def test_every_leads_card_lists_exactly_what_it_counts(api, world) -> None:
    """Each Leads summary card is a drill with the card's own rule: Open =
    new + working; Not assigned = OPEN leads with no owner (an unassigned
    disqualified lead is not "needs an owner"); Converted; Est. positions =
    the open leads' estimates; Accounts with leads = accounts holding a lead
    of any status."""
    unowned_open = await _lead(api, world, unassigned=True)
    unowned_dead = await _lead(api, world, unassigned=True)
    r = await api.post(
        f"/api/v1/staffing/leads/{unowned_dead['id']}/status",
        headers=_h(world.head),
        json={"status": "disqualified", "reason": "no budget"},
    )
    assert r.status_code == 200, r.text
    conv = await _lead(api, world)
    r = await api.post(
        f"/api/v1/staffing/leads/{conv['id']}/convert",
        headers=_h(world.am),
        json={"requirements": [{"title": "Dev", "staffing_type": "tm_consulting", "positions": 1}]},
    )
    assert r.status_code == 200, r.text

    s = (await api.get("/api/v1/staffing/summary/leads", headers=_h(world.head))).json()

    async def leads(qs: str) -> dict:
        r = await api.get(f"/api/v1/staffing/leads?page_size=200&{qs}", headers=_h(world.head))
        assert r.status_code == 200, r.text
        return r.json()

    open_ = await leads("status=new,working")
    assert open_["total"] == s["open"]
    est = sum(x["estimated_positions"] or 0 for x in open_["items"])
    assert est == s["estimated_positions_open"]

    unowned = await leads("status=new,working&unassigned=true")
    assert unowned["total"] == s["unassigned"]
    ids = {x["id"] for x in unowned["items"]}
    assert unowned_open["id"] in ids and unowned_dead["id"] not in ids

    # Filtering by the OLD word still works (alias), and the card it must
    # equal is the renamed one.
    assert (await leads("status=converted"))["total"] == s["closed_won"]
    assert (await leads("status=closed_won"))["total"] == s["closed_won"]

    r = await api.get("/api/v1/accounts?page_size=200&has_leads=true", headers=_h(world.head))
    assert r.status_code == 200, r.text
    assert r.json()["total"] == s["accounts_with_leads"]
    assert world.st_account.name in _names(r)


@pytest.mark.asyncio
async def test_the_agreement_card_counts_what_its_click_opens(api, session, world) -> None:
    """Today's "With agreement" card, the snapshot, and the list the card opens
    agree — and an MSA past its end date is not an agreement in any of them.

    Reported 2026-12-03: the card said 1 and its click showed 2, because the
    click filtered on the stored status alone (`agreement=msa_active`) and so
    kept an MSA that had expired."""
    from datetime import date, timedelta

    sfx = uuid.uuid4().hex[:6]
    today = date.today()

    def acct(name: str, end: date) -> Account:
        return Account(
            org_id=world.org_a.id, division="staffing", name=f"{name} {sfx}",
            normalized_name=f"{name.lower()} {sfx}", region_id=world.region_a1.id,
            agreement_status="msa_active", agreement_end_date=end,
        )

    live, expired = acct("Live MSA", today + timedelta(days=200)), acct("Expired MSA", today - timedelta(days=1))
    session.add_all([live, expired])
    await session.flush()

    h = _h(world.head)
    card = (await api.get("/api/v1/staffing/dashboard?period=all", headers=h)).json()["cards"]["with_agreement"]
    snap = (await api.get("/api/v1/staffing/accounts/snapshot", headers=h)).json()["with_agreement"]
    opened = _names(await api.get("/api/v1/accounts?has_agreement=true&page_size=200", headers=h))

    assert live.name in opened and expired.name not in opened
    assert card == snap == len(opened)
