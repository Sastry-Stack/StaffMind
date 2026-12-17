
from __future__ import annotations

import pytest

from tests.integration.test_staffing_division_live import _h, _lead, api, world  # noqa: F401
from tests.integration.test_staffing_money_live import REQS

pytestmark = pytest.mark.integration

CONVERT = "/api/v1/staffing/leads/{}/convert"


async def _convert(api, world, lead, **body):  # noqa: F811
    r = await api.post(CONVERT.format(lead["id"]), headers=_h(world.am), json=body)
    return r


@pytest.mark.asyncio
async def test_two_roles_make_one_requirement_not_two(api, world) -> None:  # noqa: F811
    lead = await _lead(api, world)
    r = await _convert(
        api,
        world,
        lead,
        title="Mainframe modernization",
        roles=[
            {
                "title": "Mainframe Developer",
                "staffing_type": "tm_consulting",
                "positions": 3,
                "bill_rate": 115,
                "pay_rate": 85,
            },
            {
                "title": "QA Engineer",
                "staffing_type": "tm_consulting",
                "positions": 2,
                "bill_rate": 90,
                "pay_rate": 70,
            },
        ],
    )
    assert r.status_code == 200, r.text
    reqs = r.json()["requirements"]
    assert len(reqs) == 1, "two roles are two ROLES, not two engagements"

    req = (await api.get(f"{REQS}/{reqs[0]['id']}", headers=_h(world.am))).json()
    assert req["title"] == "Mainframe modernization"
    assert [x["title"] for x in req["roles"]] == ["Mainframe Developer", "QA Engineer"]
    assert [x["positions"]["total"] for x in req["roles"]] == [3, 2]

    assert [p["seq"] for p in req["positions"]] == [1, 2, 3, 4, 5]
    assert [p["number"] for p in req["positions"]] == [1, 2, 3, 1, 2]
    qa_first = next(p for p in req["positions"] if p["seq"] == 4)
    decide = f"{REQS}/{req['id']}/positions/{qa_first['id']}/decide"
    assert (await api.post(decide, headers=_h(world.am), json={"outcome": "won"})).status_code == 200
    again = await api.post(decide, headers=_h(world.am), json={"outcome": "won"})
    assert again.status_code == 409
    assert again.json()["error"]["message"].startswith("Position 1 of QA Engineer is already won")
    tl = (await api.get(f"/api/v1/staffing/timeline?kind=requirement&id={req['id']}", headers=_h(world.am))).json()
    titles = [i["title"] for i in (tl["items"] if isinstance(tl, dict) else tl)]
    assert "Position 1 of QA Engineer won" in titles

    rates = {x["title"]: (x.get("bill_rate"), x.get("pay_rate")) for x in req["roles"]}
    assert rates["Mainframe Developer"] == (115.0, 85.0)
    assert rates["QA Engineer"] == (90.0, 70.0)

    assert req["monthly_profit_open"] == 20800


@pytest.mark.asyncio
async def test_the_requirement_name_is_its_own_and_may_differ_from_every_role(
    api,  # noqa: F811
    world,  # noqa: F811
) -> None:
    lead = await _lead(api, world)
    r = await _convert(
        api,
        world,
        lead,
        title="Digital banking programme",
        roles=[{"title": "Java Developer", "staffing_type": "tm_consulting", "positions": 1}],
    )
    assert r.status_code == 200, r.text
    req = (
        await api.get(f"{REQS}/{r.json()['requirements'][0]['id']}", headers=_h(world.am))
    ).json()
    assert req["title"] == "Digital banking programme"
    assert req["roles"][0]["title"] == "Java Developer"
    assert req["title"] != req["roles"][0]["title"]


@pytest.mark.asyncio
async def test_a_conversion_with_no_name_is_named_after_the_lead(api, world) -> None:  # noqa: F811
    lead = await _lead(api, world)
    r = await _convert(
        api,
        world,
        lead,
        roles=[{"title": "Mainframe Developer", "staffing_type": "tm_consulting", "positions": 2}],
    )
    assert r.status_code == 200, r.text
    req = (
        await api.get(f"{REQS}/{r.json()['requirements'][0]['id']}", headers=_h(world.am))
    ).json()
    assert req["title"] == lead["subject"]
    assert req["roles"][0]["title"] == "Mainframe Developer"


@pytest.mark.asyncio
async def test_a_requirement_with_no_name_is_named_after_its_first_role(api, world) -> None:  # noqa: F811
    r = await api.post(
        REQS,
        headers=_h(world.am),
        json={
            "account_id": str(world.st_account.id),
            "hiring_manager_contact_id": str(world.hm.id),
            "title": "Mainframe Developer",
            "staffing_type": "tm_consulting",
            "positions": 2,
        },
    )
    assert r.status_code == 201, r.text
    req = r.json()
    assert req["title"] == "Mainframe Developer"
    assert [x["title"] for x in req["roles"]] == ["Mainframe Developer"]
    assert req["positions_total"] == 2


@pytest.mark.asyncio
async def test_the_old_field_name_still_converts(api, world) -> None:  # noqa: F811
    lead = await _lead(api, world)
    r = await _convert(
        api,
        world,
        lead,
        requirements=[
            {"title": "Dev", "staffing_type": "tm_consulting", "positions": 1},
            {"title": "QA", "staffing_type": "tm_consulting", "positions": 1},
        ],
    )
    assert r.status_code == 200, r.text
    assert len(r.json()["requirements"]) == 1
    req = (
        await api.get(f"{REQS}/{r.json()['requirements'][0]['id']}", headers=_h(world.am))
    ).json()
    assert [x["title"] for x in req["roles"]] == ["Dev", "QA"]


@pytest.mark.asyncio
async def test_a_bad_row_names_the_role_and_converts_nothing(api, world) -> None:  # noqa: F811
    lead = await _lead(api, world)
    r = await _convert(
        api,
        world,
        lead,
        title="Security uplift",
        roles=[
            {"title": "A", "staffing_type": "tm_consulting", "positions": 1},
            {"title": "", "staffing_type": "tm_consulting", "positions": 1},
        ],
    )
    assert r.status_code == 422, r.text
    assert "Requirement 2" in r.text and "Role 2" not in r.text

    after = (await api.get(f"/api/v1/staffing/leads/{lead['id']}", headers=_h(world.am))).json()
    assert after["status"] == "new", "a refused conversion creates nothing"
    assert after["requirements"] == []


@pytest.mark.asyncio
async def test_a_single_role_refusal_does_not_say_role_1(api, world) -> None:  # noqa: F811
    lead = await _lead(api, world)
    r = await _convert(
        api, world, lead, roles=[{"title": "", "staffing_type": "tm_consulting", "positions": 1}]
    )
    assert r.status_code == 422, r.text
    assert "Role 1" not in r.text and "Requirement 1" not in r.text


@pytest.mark.asyncio
async def test_adding_a_requirement_after_the_win_names_both_levels(api, world) -> None:  # noqa: F811
    lead = await _lead(api, world)
    assert (
        await _convert(
            api,
            world,
            lead,
            roles=[{"title": "Dev", "staffing_type": "tm_consulting", "positions": 1}],
        )
    ).status_code == 200

    r = await api.post(
        REQS,
        headers=_h(world.am),
        json={
            "lead_id": lead["id"],
            "title": "Payments re-platform",
            "roles": [
                {
                    "title": "Integration Engineer",
                    "staffing_type": "tm_consulting",
                    "positions": 2,
                    "bill_rate": 100,
                    "pay_rate": 75,
                }
            ],
        },
    )
    assert r.status_code == 201, r.text
    req = r.json()
    assert req["title"] == "Payments re-platform"
    assert req["roles"][0]["title"] == "Integration Engineer"
    assert req["monthly_profit_open"] == 8000


@pytest.mark.asyncio
async def test_the_hiring_manager_gate_reads_the_roles_types(api, world) -> None:  # noqa: F811
    r = await api.post(
        REQS,
        headers=_h(world.am),
        json={
            "account_id": str(world.st_account.id),
            "title": "Mainframe modernization",
            "roles": [{"title": "Dev", "staffing_type": "tm_consulting", "positions": 1}],
        },
    )
    assert r.status_code == 422, r.text
    assert "hiring_manager" in r.text


@pytest.mark.asyncio
async def test_close_won_sets_who_works_each_role(api, world) -> None:  # noqa: F811
    lead = await _lead(api, world)
    r = await _convert(
        api, world, lead, title="Platform team",
        roles=[
            {"title": "Backend Engineer", "staffing_type": "tm_consulting", "positions": 2,
             "bill_rate": 95, "pay_rate": 67, "assignee_ids": [str(world.recruiter.id), str(world.am.id)]},
            {"title": "QA Engineer", "staffing_type": "tm_consulting", "positions": 1,
             "bill_rate": 80, "pay_rate": 60},
        ],
    )
    assert r.status_code == 200, r.text
    req = (await api.get(f"{REQS}/{r.json()['requirements'][0]['id']}", headers=_h(world.am))).json()
    team = {x["title"]: {a["user_id"] for a in x["assignees"]} for x in req["roles"]}
    assert team["Backend Engineer"] == {str(world.recruiter.id), str(world.am.id)}
    assert team["QA Engineer"] == set()

    lead2 = await _lead(api, world)
    bad = await _convert(
        api, world, lead2,
        roles=[{"title": "Dev", "staffing_type": "tm_consulting", "positions": 1, "bill_rate": 90,
                "pay_rate": 70, "assignee_ids": [str(world.user_rep_a1.id)]}],
    )
    assert bad.status_code in (403, 422), bad.text
