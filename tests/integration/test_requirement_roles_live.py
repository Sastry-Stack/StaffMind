"""A requirement holds several roles, each with its own stage and rates.

Srikanth, 2026-11-30:

    "One requirement deals with multiple roles... A requirement could be
    mainframe modernization under a T&M. That mainframe modernization
    requires QA, requires program manager, requires mainframe developer,
    requires functional analyst... and each one may deal with a different
    level of stages."

Everything before 0104 was the single-role case, which the backfill preserved
exactly — so every existing test keeps passing and proves nothing about the
level that was added. This file is that level.
"""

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
    # Seat numbering continues across the requirement, so "Position 5" means
    # one thing on the page whichever role it belongs to.
    assert [p["seq"] for p in got["positions"]] == [1, 2, 3, 4, 5]


@pytest.mark.asyncio
async def test_each_role_carries_its_own_stage(api, world) -> None:  # noqa: F811
    """The ask, stated plainly. Moving QA must not move the developer."""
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
    """One chip per requirement in the list, and it must not overstate.

    QA at Interviewing and the developer still at Open means there is
    early-stage work left; reporting "Interviewing" would say the opposite.
    """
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
    """Seats -> role -> requirement, through the real HTTP path."""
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
    """A program manager does not cost what a QA costs — which is why the
    rates moved down to the role."""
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
    """A won seat is somebody's placement and sits in the leaderboard; a lost
    one records what was tried. Deleting either would rewrite history to tidy
    a screen."""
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

    # The control: an untouched role still goes.
    qa = next(x for x in req["roles"] if x["title"] == "QA Engineer")
    ok = await api.delete(f"{REQS}/{req['id']}/roles/{qa['id']}", headers=_h(world.am))
    assert ok.status_code == 200, ok.text
    assert [x["title"] for x in ok.json()["roles"]] == ["Mainframe Developer"]


@pytest.mark.asyncio
async def test_the_last_role_cannot_be_deleted(api, world) -> None:  # noqa: F811
    """A requirement with no roles has no work in it, and would read open
    forever because there is nothing to roll up."""
    req = await _req(api, world, positions=1, title="Mainframe Developer")
    only = req["roles"][0]
    r = await api.delete(f"{REQS}/{req['id']}/roles/{only['id']}", headers=_h(world.am))
    assert r.status_code == 409, r.text


@pytest.mark.asyncio
async def test_changing_a_roles_type_clears_the_rates_it_left_behind(api, world) -> None:  # noqa: F811
    """A stale salary must not price a T&M role. Same rule as a requirement
    and a lead, applied in one place rather than restated."""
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
    """With several roles there is no such thing as "the" stage.

    Refused rather than guessed, and the refusal NAMES the roles so the
    caller can pick one — silently moving the first, or all of them, would be
    a decision they did not make and could not see.
    """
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
    """`roles_total` on LIST rows.

    A grid that wanted to show "3 roles" would otherwise have to fetch every
    requirement's detail — an N+1 on the one screen where it costs most. The
    count is one grouped query for the whole page.
    """
    req = await _req(api, world, positions=1, title="Mainframe Developer")
    await _add_role(api, world, req["id"], title="QA Engineer", positions=1)
    await _add_role(api, world, req["id"], title="Program Manager", positions=1)

    rows = (await api.get(f"{REQS}?page_size=200", headers=_h(world.head))).json()["items"]
    mine = next(r for r in rows if r["id"] == req["id"])
    assert mine["roles_total"] == 3
    # The control: a single-role requirement reports 1, not 0 or null — so a
    # missing field could not pass this by looking like "no roles".
    other = await _req(api, world, positions=1, title="Functional Analyst")
    rows2 = (await api.get(f"{REQS}?page_size=200", headers=_h(world.head))).json()["items"]
    assert next(r for r in rows2 if r["id"] == other["id"])["roles_total"] == 1


@pytest.mark.asyncio
async def test_a_list_row_prices_itself_from_its_roles(api, world) -> None:  # noqa: F811
    """The card-equals-its-drill law, one level up from where it was fixed.

    The row used to price itself from the REQUIREMENT's own legacy rates
    against the requirement's whole seat count. On a single-role engagement
    that is right by coincidence; with a QA at $95 and a program manager at
    $160 it applies one rate to everybody's seats, and the row then disagrees
    with every card that drills into it.
    """
    req = await _req(api, world, positions=1, title="Mainframe Developer",
                     bill_rate=95, pay_rate=70)
    req = (
        await _add_role(
            api, world, req["id"], title="Program Manager", positions=1,
            bill_rate=160, pay_rate=120,
        )
    ).json()

    # Win one seat on each role, so both contribute real money.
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

    # A per-unit rate across two different roles is not a number. Reported as
    # absent rather than as one of them, which would be a quiet lie.
    assert row["bill_rate"] is None
    assert row["profit_per_hour"] is None

    # The control: a SINGLE-role requirement still reports its own rate, so
    # the None above is about ambiguity and not about the field being dropped.
    solo = await _req(api, world, positions=1, title="QA", bill_rate=95, pay_rate=70)
    rows2 = (await api.get(f"{REQS}?page_size=200", headers=_h(world.head))).json()["items"]
    assert next(x for x in rows2 if x["id"] == solo["id"])["bill_rate"] == 95


@pytest.mark.asyncio
async def test_editing_a_single_role_requirement_reaches_its_role(api, world) -> None:  # noqa: F811
    """The Edit form still collects type and rates, which are role data now.

    Writing them only to the requirement made an edit look like a no-op:
    saved, audited, and invisible, because the detail page reads the role.
    """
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
    """With several roles there is no "the rate" to push down.

    Guessing which role the user meant is the failure `set_requirement_stage`
    already refuses to commit, so this does not commit it either — those are
    edited per role.
    """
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
    """An export is the list route, rendered — never a second query builder.

    Requirements had no export at all, so the one screen a Staffing Head is
    measured on could not leave the product. It now calls the SAME router
    function the grid calls, which is what makes filter and scope parity
    structural instead of hand-maintained.
    """
    req = await _req(api, world, positions=2, title="Mainframe Developer")
    await _add_role(api, world, req["id"], title="QA Engineer", positions=1)

    r = await api.get("/api/v1/exports/requirements.csv", headers=_h(world.head))
    assert r.status_code == 200, r.text
    body = r.text
    # Row 1 is the HEADER row — never a banner above it, or Excel infers the
    # columns from the wrong line and filtering dies.
    # (2026-12-09: the column reads "Opportunity" - display text only.)
    assert body.splitlines()[0].startswith("Reference,Opportunity,Requirements")
    assert "Mainframe Developer" in body


@pytest.mark.asyncio
async def test_a_recruiters_export_carries_their_own_scope(api, world) -> None:  # noqa: F811
    """The file is theirs by construction, not by a second filter.

    Because the export drains the list route, the recruiter's assignment
    scope applies to it without the export knowing assignment exists. A
    separate query builder is exactly how that stops being true.
    """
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

    # The control: the Head's file has BOTH, so the absence above is scope
    # and not an empty export.
    head = await api.get("/api/v1/exports/requirements.csv", headers=_h(world.head))
    assert "Mainframe Developer" in head.text and "Functional Analyst" in head.text
