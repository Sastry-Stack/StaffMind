
from __future__ import annotations

import pytest

from tests.integration.test_staffing_money_live import (  # noqa: F401
    REQS,
    _h,
    _req,
    api,
    world,
)

pytestmark = pytest.mark.integration


async def _add_role(api, world, req_id, **kw):  # noqa: F811
    body = {"title": "QA Engineer", "staffing_type": "tm_consulting", "positions": 2, **kw}
    r = await api.post(f"{REQS}/{req_id}/roles", headers=_h(world.am), json=body)
    assert r.status_code == 201, r.text
    return r.json()


async def _assign(api, world, req_id, role_id, user_ids):  # noqa: F811
    return await api.put(
        f"{REQS}/{req_id}/roles/{role_id}/assignees",
        headers=_h(world.am),
        json={"user_ids": [str(u) for u in user_ids]},
    )


@pytest.mark.asyncio
async def test_a_recruiter_cannot_reach_the_client_screens(api, world) -> None:  # noqa: F811
    for path in ("/api/v1/accounts", "/api/v1/contacts", "/api/v1/leads"):
        r = await api.get(path, headers=_h(world.recruiter))
        assert r.status_code == 403, f"{path} -> {r.status_code}"

    for path in ("/api/v1/accounts", "/api/v1/contacts"):
        ok = await api.get(path, headers=_h(world.am))
        assert ok.status_code == 200, f"{path} -> {ok.status_code}"


@pytest.mark.asyncio
async def test_a_recruiter_keeps_requirements_and_the_leaderboard(api, world) -> None:  # noqa: F811
    for path in (f"{REQS}?page_size=50", "/api/v1/staffing/dashboard?period=month"):
        r = await api.get(path, headers=_h(world.recruiter))
        assert r.status_code == 200, f"{path} -> {r.status_code}: {r.text[:200]}"


@pytest.mark.asyncio
async def test_a_recruiter_sees_only_what_they_are_assigned(api, world) -> None:  # noqa: F811
    mine = await _req(api, world, positions=2, title="Mainframe Developer")
    theirs = await _req(api, world, positions=2, title="Functional Analyst")

    before = (await api.get(f"{REQS}?page_size=200", headers=_h(world.recruiter))).json()
    assert before["total"] == 0, "unassigned recruiter starts with nothing"

    r = await _assign(api, world, mine["id"], mine["roles"][0]["id"], [world.recruiter.id])
    assert r.status_code == 200, r.text

    after = (await api.get(f"{REQS}?page_size=200", headers=_h(world.recruiter))).json()
    ids = {x["id"] for x in after["items"]}
    assert mine["id"] in ids, "the assigned requirement must appear"
    assert theirs["id"] not in ids, "an unassigned one must not"

    head = (await api.get(f"{REQS}?page_size=200", headers=_h(world.head))).json()
    head_ids = {x["id"] for x in head["items"]}
    assert {mine["id"], theirs["id"]} <= head_ids


@pytest.mark.asyncio
async def test_an_unassigned_requirement_is_a_404_not_a_403(api, world) -> None:  # noqa: F811
    theirs = await _req(api, world, positions=1, title="Functional Analyst")
    r = await api.get(f"{REQS}/{theirs['id']}", headers=_h(world.recruiter))
    assert r.status_code == 404, r.text


@pytest.mark.asyncio
async def test_assignment_is_the_whole_set_not_a_delta(api, world) -> None:  # noqa: F811
    req = await _req(api, world, positions=1, title="Mainframe Developer")
    role_id = req["roles"][0]["id"]

    both = await _assign(api, world, req["id"], role_id, [world.recruiter.id, world.am.id])
    assert both.status_code == 200, both.text
    names = {a["user_id"] for a in both.json()["roles"][0]["assignees"]}
    assert len(names) == 2

    again = await _assign(api, world, req["id"], role_id, [world.recruiter.id, world.am.id])
    assert len({a["user_id"] for a in again.json()["roles"][0]["assignees"]}) == 2

    one = await _assign(api, world, req["id"], role_id, [world.recruiter.id])
    assert [a["user_id"] for a in one.json()["roles"][0]["assignees"]] == [
        str(world.recruiter.id)
    ]

    none = await _assign(api, world, req["id"], role_id, [])
    assert none.json()["roles"][0]["assignees"] == []


@pytest.mark.asyncio
async def test_several_recruiters_can_work_one_role(api, world) -> None:  # noqa: F811
    req = await _req(api, world, positions=3, title="Mainframe Developer")
    r = await _assign(
        api, world, req["id"], req["roles"][0]["id"], [world.recruiter.id, world.am.id]
    )
    assert r.status_code == 200, r.text
    assert len(r.json()["roles"][0]["assignees"]) == 2


@pytest.mark.asyncio
async def test_my_work_is_the_persons_own_queue(api, world) -> None:  # noqa: F811
    mine = await _req(api, world, positions=3, title="Mainframe Developer")
    theirs = await _req(api, world, positions=2, title="Functional Analyst")

    empty = (await api.get("/api/v1/staffing/my-work", headers=_h(world.recruiter))).json()
    assert empty["assigned_roles"] == []
    assert empty["open_seats_assigned"] == 0

    await _assign(api, world, mine["id"], mine["roles"][0]["id"], [world.recruiter.id])

    got = (await api.get("/api/v1/staffing/my-work", headers=_h(world.recruiter))).json()
    titles = [r["role_title"] for r in got["assigned_roles"]]
    assert titles == ["Mainframe Developer"]
    assert got["open_seats_assigned"] == 3
    assert got["assigned_roles"][0]["account_name"], "the row must name its account"
    assert all(r["requirement_id"] != theirs["id"] for r in got["assigned_roles"])

    assert set(got["honest_gaps"]) == {"leads", "activities"}


@pytest.mark.asyncio
async def test_my_work_answers_the_account_manager_too(api, world) -> None:  # noqa: F811
    await _req(api, world, positions=2, title="Mainframe Developer")
    got = (await api.get("/api/v1/staffing/my-work", headers=_h(world.am))).json()
    assert got["owned_open_requirements"] >= 1


@pytest.mark.asyncio
async def test_a_recruiter_cannot_read_leads_or_accounts_through_staffing_routes(api, world) -> None:  # noqa: F811
    for path in (
        "/api/v1/staffing/leads",
        "/api/v1/staffing/leads/counts",
        "/api/v1/staffing/summary/leads",
        "/api/v1/staffing/summary/accounts",
        "/api/v1/staffing/summary/contacts",
        "/api/v1/staffing/accounts/snapshot",
        "/api/v1/staffing/leaderboard",
        "/api/v1/staffing/dashboard/export.xlsx",
        f"/api/v1/staffing/timeline?kind=account&id={world.st_account.id}",
    ):
        r = await api.get(path, headers=_h(world.recruiter))
        assert r.status_code == 403, f"{path} -> {r.status_code}"
        ok = await api.get(path, headers=_h(world.am))
        assert ok.status_code == 200, f"{path} (am) -> {ok.status_code}"


@pytest.mark.asyncio
async def test_a_recruiters_today_is_their_work_and_the_leaderboard(api, world) -> None:  # noqa: F811
    d = (await api.get("/api/v1/staffing/dashboard?period=month", headers=_h(world.recruiter))).json()
    assert d["recruiter_view"] is True
    for section in ("cards", "requirements_by_type", "leads_by_status", "positions", "money"):
        assert d[section] is None, section
    assert d["top_starts"] == [] and d["top_accounts_open"] == []
    for row in d["top_positions_won"]:
        assert "monthly_profit" not in row and "hiring_fees" not in row
    head = (await api.get("/api/v1/staffing/dashboard?period=month", headers=_h(world.head))).json()
    assert head.get("recruiter_view") is None and head["cards"] is not None
    layout = (await api.get("/api/v1/today/layout", headers=_h(world.recruiter))).json()
    assert [w["key"] for w in layout["widgets"]] == ["my_work", "top_positions_won"]


@pytest.mark.asyncio
async def test_a_recruiter_sees_only_the_roles_they_are_on(api, world) -> None:  # noqa: F811
    req = await _req(api, world, positions=2, title="Data platform", bill_rate=100, pay_rate=80)
    other = await _add_role(api, world, req["id"], title="Program Manager", positions=3,
                            bill_rate=160, pay_rate=120)
    mine_role = req["roles"][0]["id"]
    other_role = next(r["id"] for r in other["roles"] if r["id"] != mine_role)
    assert (await _assign(api, world, req["id"], mine_role, [world.recruiter.id])).status_code == 200
    other_pos = next(p for p in other["positions"] if p["role_id"] == other_role)
    r = await api.post(f"{REQS}/{req['id']}/roles/{other_role}/events", headers=_h(world.am),
                       json={"kind": "submittal", "occurred_on": "2026-12-01", "candidates": 1,
                             "position_id": other_pos["id"]})
    assert r.status_code == 201, r.text

    got = (await api.get(f"{REQS}/{req['id']}", headers=_h(world.recruiter))).json()
    assert [r["id"] for r in got["roles"]] == [mine_role]
    assert {p["role_id"] for p in got["positions"]} == {mine_role} and len(got["positions"]) == 2
    assert all(e["role_id"] == mine_role for e in got["role_events"])
    assert not any((h["context"] or {}).get("role_id") == other_role for h in got["history"])
    assert got["positions_total"] == 2 and got["roles_total"] == 1

    row = next(x for x in (await api.get(f"{REQS}?page_size=50", headers=_h(world.recruiter))).json()["items"]
               if x["id"] == req["id"])
    assert row["positions_total"] == 2 and row["roles_total"] == 1
    summary = (await api.get("/api/v1/staffing/summary/requirements", headers=_h(world.recruiter))).json()
    assert summary["positions"] == 2

    full = (await api.get(f"{REQS}/{req['id']}", headers=_h(world.am))).json()
    assert {r["id"] for r in full["roles"]} == {mine_role, other_role}
    assert full["positions_total"] == 5


@pytest.mark.asyncio
async def test_a_recruiters_leaderboard_ranks_recruiters(api, world) -> None:  # noqa: F811
    import datetime as dt

    async def my_row():
        d = (await api.get("/api/v1/staffing/dashboard?period=month", headers=_h(world.recruiter))).json()
        assert d["top_positions_won_by"] == "recruiter"
        ids = {r["user_id"] for r in d["top_positions_won"]}
        assert str(world.am.id) not in ids and str(world.head.id) not in ids, "owners are not recruiters"
        return next(r for r in d["top_positions_won"] if r["user_id"] == str(world.recruiter.id))

    before = await my_row()
    assert before["is_you"] is True

    req = await _req(api, world, positions=2, title="Data Engineer", bill_rate=100, pay_rate=80)
    role = req["roles"][0]["id"]
    assert (await _assign(api, world, req["id"], role, [world.recruiter.id])).status_code == 200
    seat = req["positions"][0]
    r = await api.post(f"{REQS}/{req['id']}/positions/{seat['id']}/decide", headers=_h(world.am),
                       json={"outcome": "won", "start_date": dt.date.today().isoformat()})
    assert r.status_code == 200, r.text

    after = await my_row()
    assert after["count"] == before["count"] + 1
    head = (await api.get("/api/v1/staffing/dashboard?period=month", headers=_h(world.head))).json()
    assert head.get("top_positions_won_by") is None
    assert str(world.am.id) in {r["user_id"] for r in head["top_positions_won"]}
