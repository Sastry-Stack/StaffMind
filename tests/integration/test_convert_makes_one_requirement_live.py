"""A lead becomes ONE requirement holding the roles that were agreed.

THE DEFECT THIS PINS (2026-12-01)
---------------------------------
0104 split roles out of requirements, but both create paths kept ONE name
field and the server wrote it to BOTH levels. Closing a lead as won on a role
called "JAVA Application" produced a requirement called "JAVA Application"
holding a role called "JAVA Application" — and the two levels only became
visible, and separately settable, on the detail page afterwards, which offers
"+ Add role".

Worse, the Close Won dialog's own "+ Add role" button created a SIBLING
REQUIREMENT. The same two words meant two different things one screen apart:
press "Add role" on conversion and you got a second engagement; press it on
the detail page and you got a second role under this one.

So conversion now creates one requirement, with the rows as its roles. Three
things are pinned here, because each one is a way the old shape could come
back by accident:

  1. N rows ⇒ ONE requirement with N roles (not N requirements).
  2. The engagement's name is its OWN input, and a role may differ from it.
  3. Omitting the engagement's name still works. On conversion it falls back
     to the LEAD'S SUBJECT, which is the agreed description of the need and
     what the dialog prefills; off the lead path it falls back to the first
     role's title, the pre-0104 behaviour.

The money is asserted alongside, because "one requirement instead of three"
is exactly the change that could silently triple or erase a roll-up: the
requirement's figures must be the SUM of its roles', which is the card-equals-
drill law the Staffing money tests already hold elsewhere.
"""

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

    # The STORED seq runs across the requirement (the database keys it that
    # way) - the same rule `add_role` follows when a role arrives later...
    assert [p["seq"] for p in req["positions"]] == [1, 2, 3, 4, 5]
    # ...but what a screen SHOWS is the number within the role (2026-12-09):
    # QA Engineer's seats are 1 and 2, not 4 and 5.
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

    # Each role keeps its OWN rates. This is the whole reason rates moved down
    # a level: a QA engineer does not cost what a developer costs.
    rates = {x["title"]: (x.get("bill_rate"), x.get("pay_rate")) for x in req["roles"]}
    assert rates["Mainframe Developer"] == (115.0, 85.0)
    assert rates["QA Engineer"] == (90.0, 70.0)

    # And the requirement's money is the SUM of its roles' — card equals drill.
    # 30/hr x 160 x 3  +  20/hr x 160 x 2  =  14400 + 6400
    assert req["monthly_profit_open"] == 20800


@pytest.mark.asyncio
async def test_the_requirement_name_is_its_own_and_may_differ_from_every_role(
    api,  # noqa: F811
    world,  # noqa: F811
) -> None:
    """The defect, stated as the thing it prevented.

    Before this, there was no input that could make these two strings differ
    on the way in — the one you typed became both.
    """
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
    """A caller that sends no engagement name is not refused.

    On CONVERSION the fallback is the lead's own subject, not the first
    role's: the lead is already the agreed description of the need ("Java
    backend developers"), and it is what the dialog prefills the field with,
    so an omitted name and an untouched field give the same record.
    """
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
    """Off the lead path there is no subject to borrow, so the first role's
    title stands in — the pre-0104 behaviour, and still the right reading:
    "Mainframe Developer" IS the engagement when there is only one of them.

    This is also the shape every API caller sent before 2026-12-01, where the
    role fields sit at the top level and there is no `roles` key at all.
    """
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
    """`requirements` was the field's name while a row WAS a requirement.

    It is still accepted so an older client is not met with a 422, and it
    means what `roles` means — which is the point of the change, not a
    compatibility shim that preserves the old SHAPE. A caller sending two
    rows under the old name gets one requirement, same as the new one.
    """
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
    """All-or-nothing, and the refusal says WHICH row.

    A multi-role form refuses one field at a time and the offending row may be
    off screen, so "Role 2" is the part that makes the message actionable. It
    said "Requirement 2" while a row was a requirement.
    """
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
    # 2026-12-15: a row of the Close Won dialog is a REQUIREMENT on screen.
    assert "Requirement 2" in r.text and "Role 2" not in r.text

    after = (await api.get(f"/api/v1/staffing/leads/{lead['id']}", headers=_h(world.am))).json()
    assert after["status"] == "new", "a refused conversion creates nothing"
    assert after["requirements"] == []


@pytest.mark.asyncio
async def test_a_single_role_refusal_does_not_say_role_1(api, world) -> None:  # noqa: F811
    """A form with one row has no row to name, and "Role 1:" sends the reader
    looking for a second one."""
    lead = await _lead(api, world)
    r = await _convert(
        api, world, lead, roles=[{"title": "", "staffing_type": "tm_consulting", "positions": 1}]
    )
    assert r.status_code == 422, r.text
    assert "Role 1" not in r.text and "Requirement 1" not in r.text


@pytest.mark.asyncio
async def test_adding_a_requirement_after_the_win_names_both_levels(api, world) -> None:  # noqa: F811
    """The other create path — "Add requirement" on a won lead — takes the
    same two names. It is the form the user was comparing against: it showed
    requirement and role as separate things only AFTER the record existed."""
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
    assert req["monthly_profit_open"] == 8000  # 25/hr x 160 x 2


@pytest.mark.asyncio
async def test_the_hiring_manager_gate_reads_the_roles_types(api, world) -> None:  # noqa: F811
    """A confirmed need has someone who confirmed it.

    The gate used to read the payload's TOP-LEVEL `staffing_type`. A form that
    sends only `roles` has none there, so reading it would have let every
    role-shaped request through — a gate that an ordinary refactor switches
    off is not a gate.
    """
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
    """2026-12-10: "Working this role" is chosen per role as the lead closes
    won - stored and audited exactly as the Team dialog would, never mixed
    between roles; optional; and a person outside Talent Solutions refused."""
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
