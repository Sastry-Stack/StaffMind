
from __future__ import annotations

import pytest

from tests.integration.test_staffing_money_live import (  # noqa: F401
    REQS,
    _decide,
    _h,
    _req,
    api,
    world,
)

pytestmark = pytest.mark.integration


async def _add_role(api, world, req_id, **kw):  # noqa: F811
    body = {"title": "QA Engineer", "staffing_type": "tm_consulting", "positions": 2, **kw}
    return await api.post(f"{REQS}/{req_id}/roles", headers=_h(world.am), json=body)


@pytest.mark.asyncio
async def test_a_requirement_starts_with_one_role_and_gains_more(api, world) -> None:  # noqa: F811
    req = await _req(api, world, positions=3, title="Mainframe Developer")
    assert len(req["roles"]) == 1, "every requirement has at least one role"
    assert req["roles"][0]["title"] == "Mainframe Developer"
    assert req["roles"][0]["positions"]["total"] == 3

    r = await _add_role(api, world, req["id"], title="QA Engineer", positions=2)
    assert r.status_code == 201, r.text
    got = r.json()
    assert [x["title"] for x in got["roles"]] == ["Mainframe Developer", "QA Engineer"]
    assert [p["seq"] for p in got["positions"]] == [1, 2, 3, 4, 5]


@pytest.mark.asyncio
async def test_each_role_carries_its_own_stage(api, world) -> None:  # noqa: F811
    req = await _req(api, world, positions=1, title="Mainframe Developer")
    req = (await _add_role(api, world, req["id"], title="QA Engineer", positions=1)).json()
    dev, qa = req["roles"][0], req["roles"][1]

    r = await api.post(
        f"{REQS}/{req['id']}/roles/{qa['id']}/stage",
        headers=_h(world.am),
        json={"stage": "interviewing"},
    )
    assert r.status_code == 200, r.text
    after = {x["title"]: x for x in r.json()["roles"]}
    assert after["QA Engineer"]["stage"] == "interviewing"
    assert after["Mainframe Developer"]["stage"] == "open", "the other role must not move"


@pytest.mark.asyncio
async def test_the_requirement_shows_the_least_advanced_open_role(api, world) -> None:  # noqa: F811
    req = await _req(api, world, positions=1, title="Mainframe Developer")
    req = (await _add_role(api, world, req["id"], title="QA Engineer", positions=1)).json()
    qa = next(x for x in req["roles"] if x["title"] == "QA Engineer")
    after = (
        await api.post(
            f"{REQS}/{req['id']}/roles/{qa['id']}/stage",
            headers=_h(world.am),
            json={"stage": "interviewing"},
        )
    ).json()
    assert after["stage"] == "open"


@pytest.mark.asyncio
async def test_a_requirement_closes_only_when_every_role_has(api, world) -> None:  # noqa: F811
    req = await _req(api, world, positions=1, title="Mainframe Developer")
    req = (await _add_role(api, world, req["id"], title="QA Engineer", positions=1)).json()

    dev_seat = next(p for p in req["positions"] if p["seq"] == 1)
    r = await api.post(
        f"{REQS}/{req['id']}/positions/{dev_seat['id']}/decide",
        headers=_h(world.am),
        json={"outcome": "won", "reason": None},
    )
    assert r.status_code == 200, r.text
    mid = r.json()
    by_title = {x["title"]: x for x in mid["roles"]}
    assert by_title["Mainframe Developer"]["status"] == "closed"
    assert by_title["QA Engineer"]["status"] == "open"
    assert mid["status"] == "open", "one role still hiring ⇒ the requirement is open"

    qa_seat = next(p for p in mid["positions"] if p["seq"] == 2)
    done = (
        await api.post(
            f"{REQS}/{req['id']}/positions/{qa_seat['id']}/decide",
            headers=_h(world.am),
            json={"outcome": "won", "reason": None},
        )
    ).json()
    assert done["status"] == "closed"


@pytest.mark.asyncio
async def test_roles_price_themselves(api, world) -> None:  # noqa: F811
    req = await _req(
        api, world, positions=1, title="Mainframe Developer", bill_rate=95, pay_rate=70
    )
    req = (
        await _add_role(
            api,
            world,
            req["id"],
            title="Program Manager",
            positions=1,
            bill_rate=160,
            pay_rate=120,
        )
    ).json()
    by_title = {x["title"]: x for x in req["roles"]}
    assert by_title["Mainframe Developer"]["profit_per_hour"] == 25
    assert by_title["Program Manager"]["profit_per_hour"] == 40


@pytest.mark.asyncio
async def test_a_worked_role_cannot_be_deleted(api, world) -> None:  # noqa: F811
    req = await _req(api, world, positions=2, title="Mainframe Developer")
    req = (await _add_role(api, world, req["id"], title="QA Engineer", positions=1)).json()
    seat = next(p for p in req["positions"] if p["seq"] == 1)
    await api.post(
        f"{REQS}/{req['id']}/positions/{seat['id']}/decide",
        headers=_h(world.am),
        json={"outcome": "won", "reason": None},
    )
    dev = next(x for x in req["roles"] if x["title"] == "Mainframe Developer")
    r = await api.delete(f"{REQS}/{req['id']}/roles/{dev['id']}", headers=_h(world.am))
    assert r.status_code == 409, r.text

    qa = next(x for x in req["roles"] if x["title"] == "QA Engineer")
    ok = await api.delete(f"{REQS}/{req['id']}/roles/{qa['id']}", headers=_h(world.am))
    assert ok.status_code == 200, ok.text
    assert [x["title"] for x in ok.json()["roles"]] == ["Mainframe Developer"]


@pytest.mark.asyncio
async def test_the_last_role_cannot_be_deleted(api, world) -> None:  # noqa: F811
    req = await _req(api, world, positions=1, title="Mainframe Developer")
    only = req["roles"][0]
    r = await api.delete(f"{REQS}/{req['id']}/roles/{only['id']}", headers=_h(world.am))
    assert r.status_code == 409, r.text


@pytest.mark.asyncio
async def test_changing_a_roles_type_clears_the_rates_it_left_behind(api, world) -> None:  # noqa: F811
    req = await _req(
        api,
        world,
        positions=1,
        title="Director of Engineering",
        staffing_type="full_time",
        salary=200000,
        fee_pct=20,
    )
    role = req["roles"][0]
    assert role["salary"] == 200000

    r = await api.patch(
        f"{REQS}/{req['id']}/roles/{role['id']}",
        headers=_h(world.am),
        json={"staffing_type": "tm_consulting", "bill_rate": 95, "pay_rate": 70},
    )
    assert r.status_code == 200, r.text
    after = r.json()["roles"][0]
    assert after["staffing_type"] == "tm_consulting"
    assert after["bill_rate"] == 95
    assert after["salary"] is None, "the full-time salary must not price a T&M role"


@pytest.mark.asyncio
async def test_a_multi_role_requirement_refuses_an_ambiguous_stage_change(api, world) -> None:  # noqa: F811
    req = await _req(api, world, positions=1, title="Mainframe Developer")
    req = (await _add_role(api, world, req["id"], title="QA Engineer", positions=1)).json()
    r = await api.post(
        f"{REQS}/{req['id']}/stage", headers=_h(world.am), json={"stage": "sourcing"}
    )
    assert r.status_code in (400, 422), r.text
    body = r.text
    assert "QA Engineer" in body and "Mainframe Developer" in body


@pytest.mark.asyncio
async def test_the_list_says_how_many_roles_without_fetching_each_one(api, world) -> None:  # noqa: F811
    req = await _req(api, world, positions=1, title="Mainframe Developer")
    await _add_role(api, world, req["id"], title="QA Engineer", positions=1)
    await _add_role(api, world, req["id"], title="Program Manager", positions=1)

    rows = (await api.get(f"{REQS}?page_size=200", headers=_h(world.head))).json()["items"]
    mine = next(r for r in rows if r["id"] == req["id"])
    assert mine["roles_total"] == 3
    other = await _req(api, world, positions=1, title="Functional Analyst")
    rows2 = (await api.get(f"{REQS}?page_size=200", headers=_h(world.head))).json()["items"]
    assert next(r for r in rows2 if r["id"] == other["id"])["roles_total"] == 1


@pytest.mark.asyncio
async def test_a_list_row_prices_itself_from_its_roles(api, world) -> None:  # noqa: F811
    req = await _req(api, world, positions=1, title="Mainframe Developer",
                     bill_rate=95, pay_rate=70)
    req = (
        await _add_role(
            api, world, req["id"], title="Program Manager", positions=1,
            bill_rate=160, pay_rate=120,
        )
    ).json()

    for seat in req["positions"]:
        r = await api.post(
            f"{REQS}/{req['id']}/positions/{seat['id']}/decide",
            headers=_h(world.am),
            json={"outcome": "won", "reason": None},
        )
        assert r.status_code == 200, r.text
    detail = r.json()

    rows = (await api.get(f"{REQS}?page_size=200", headers=_h(world.head))).json()["items"]
    row = next(x for x in rows if x["id"] == req["id"])

    from_roles = sum(x["monthly_profit_won"] for x in detail["roles"])
    assert from_roles > 0, "both roles must be priced, or this compares zeros"
    assert row["monthly_profit_won"] == from_roles

    assert row["bill_rate"] is None
    assert row["profit_per_hour"] is None

    solo = await _req(api, world, positions=1, title="QA", bill_rate=95, pay_rate=70)
    rows2 = (await api.get(f"{REQS}?page_size=200", headers=_h(world.head))).json()["items"]
    assert next(x for x in rows2 if x["id"] == solo["id"])["bill_rate"] == 95


@pytest.mark.asyncio
async def test_editing_a_single_role_requirement_reaches_its_role(api, world) -> None:  # noqa: F811
    req = await _req(api, world, positions=2, title="Mainframe Developer",
                     bill_rate=95, pay_rate=70)
    assert req["roles"][0]["bill_rate"] == 95

    r = await api.patch(
        f"{REQS}/{req['id']}", headers=_h(world.am), json={"bill_rate": 120},
    )
    assert r.status_code == 200, r.text
    assert r.json()["roles"][0]["bill_rate"] == 120, "the edit must reach the role"


@pytest.mark.asyncio
async def test_editing_a_multi_role_requirement_leaves_the_roles_alone(api, world) -> None:  # noqa: F811
    req = await _req(api, world, positions=1, title="Mainframe Developer",
                     bill_rate=95, pay_rate=70)
    req = (
        await _add_role(api, world, req["id"], title="Program Manager", positions=1,
                        bill_rate=160, pay_rate=120)
    ).json()

    r = await api.patch(f"{REQS}/{req['id']}", headers=_h(world.am), json={"bill_rate": 999})
    assert r.status_code == 200, r.text
    rates = {x["title"]: x["bill_rate"] for x in r.json()["roles"]}
    assert rates == {"Mainframe Developer": 95, "Program Manager": 160}


@pytest.mark.asyncio
async def test_requirements_export_is_the_list_route_rendered(api, world) -> None:  # noqa: F811
    req = await _req(api, world, positions=2, title="Mainframe Developer")
    await _add_role(api, world, req["id"], title="QA Engineer", positions=1)

    r = await api.get("/api/v1/exports/requirements.csv", headers=_h(world.head))
    assert r.status_code == 200, r.text
    body = r.text
    assert body.splitlines()[0].startswith("Reference,Opportunity,Requirements")
    assert "Mainframe Developer" in body


@pytest.mark.asyncio
async def test_a_recruiters_export_carries_their_own_scope(api, world) -> None:  # noqa: F811
    mine = await _req(api, world, positions=1, title="Mainframe Developer")
    theirs = await _req(api, world, positions=1, title="Functional Analyst")
    await api.put(
        f"{REQS}/{mine['id']}/roles/{mine['roles'][0]['id']}/assignees",
        headers=_h(world.am),
        json={"user_ids": [str(world.recruiter.id)]},
    )

    r = await api.get("/api/v1/exports/requirements.csv", headers=_h(world.recruiter))
    assert r.status_code == 200, r.text
    assert "Mainframe Developer" in r.text
    assert "Functional Analyst" not in r.text

    head = await api.get("/api/v1/exports/requirements.csv", headers=_h(world.head))
    assert "Mainframe Developer" in head.text and "Functional Analyst" in head.text
