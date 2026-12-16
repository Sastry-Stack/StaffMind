"""Staffing money and requirement stage (V2 screens, 2026-11-27) over real HTTP.

What this proves:
* each requirement TYPE stores its own rates and earns its own way;
* bad rates are refused on the field that is wrong;
* lead estimates, conversion and the stage the owner sets;
* EVERY money card equals the sum of the rows its click opens — Today,
  Requirements, Leads, Account and Contact — so a card can never show a
  number its own list disagrees with.

The arithmetic itself is unit-tested in tests/test_staffing_money.py.
"""

from __future__ import annotations

import pytest

from tests.integration.test_staffing_division_live import _h, _lead, api, world  # noqa: F401

pytestmark = pytest.mark.integration

REQS = "/api/v1/staffing/requirements"


async def _req(api, world, **kw):  # noqa: F811
    body = {
        "account_id": str(world.st_account.id),
        "hiring_manager_contact_id": str(world.hm.id),
        "title": "Mainframe Developer",
        "staffing_type": "tm_consulting",
        "positions": 2,
        **kw,
    }
    r = await api.post(REQS, headers=_h(world.am), json=body)
    assert r.status_code == 201, r.text
    return r.json()


async def _decide(api, world, req: dict, seq: int, outcome: str) -> dict:  # noqa: F811
    pos = next(p for p in req["positions"] if p["seq"] == seq)
    r = await api.post(
        f"{REQS}/{req['id']}/positions/{pos['id']}/decide",
        headers=_h(world.am),
        json={"outcome": outcome, "reason": "n/a" if outcome == "lost" else None},
    )
    assert r.status_code == 200, r.text
    return r.json()


async def _rows(api, world, path: str) -> list[dict]:  # noqa: F811
    r = await api.get(path, headers=_h(world.head))
    assert r.status_code == 200, r.text
    return r.json()["items"]


def _sum(rows: list[dict], key: str) -> float:
    return round(sum(r[key] or 0 for r in rows), 2)


# ---------------------------------------------------------------- each type


@pytest.mark.asyncio
async def test_each_type_stores_its_rates_and_earns_its_own_way(api, world) -> None:  # noqa: F811
    tm = await _req(api, world, bill_rate=95, pay_rate=70, positions=2)
    tm = await _decide(api, world, tm, 1, "won")
    assert tm["bill_rate"] == 95 and tm["pay_rate"] == 70
    assert tm["profit_per_hour"] == 25 and tm["margin"] == 0.2632
    assert tm["monthly_billing_won"] == 15200  # 95 x 160 x 1
    assert tm["monthly_profit_won"] == 4000
    assert tm["monthly_profit_open"] == 4000

    ent = await _req(
        api,
        world,
        title="Contractor",
        staffing_type="enterprise_account",
        bill_rate=80,
        pay_rate=62,
        vms_fee_pct=3,
        positions=1,
    )
    ent = await _decide(api, world, ent, 1, "won")
    assert ent["profit_per_hour"] == 15.6  # 80 x 0.97 - 62
    assert ent["monthly_profit_won"] == 2496

    ft = await _req(
        api,
        world,
        title="Program Manager",
        staffing_type="full_time",
        salary=150000,
        fee_pct=20,
        positions=1,
    )
    ft = await _decide(api, world, ft, 1, "won")
    assert ft["hiring_fee"] == 30000 and ft["hiring_fees_won"] == 30000
    assert ft["monthly_profit_won"] is None and ft["bill_rate"] is None

    sow = await _req(
        api,
        world,
        title="Platform build",
        staffing_type="sow_package",
        project_value=640000,
        project_cost=522000,
        duration_months=10,
        positions=5,
    )
    assert sow["project_profit"] == 118000 and sow["margin"] == 0.1844
    assert sow["monthly_profit_open"] == 11800  # all 5 seats still open


@pytest.mark.asyncio
async def test_a_requirement_without_rates_shows_unknown_not_zero(api, world) -> None:  # noqa: F811
    r = await _req(api, world)
    assert r["has_rates"] is False
    assert r["profit_per_hour"] is None and r["monthly_profit_open"] is None


@pytest.mark.asyncio
async def test_a_type_keeps_only_its_own_rates(api, world) -> None:  # noqa: F811
    r = await _req(api, world, bill_rate=95, pay_rate=70, salary=99999)
    assert r["salary"] is None  # a T&M requirement never carries a salary
    r2 = await api.patch(
        f"{REQS}/{r['id']}",
        headers=_h(world.am),
        json={"staffing_type": "full_time", "salary": 120000, "fee_pct": 20},
    )
    assert r2.status_code == 200, r2.text
    body = r2.json()
    assert body["bill_rate"] is None and body["pay_rate"] is None
    assert body["hiring_fee"] == 24000


@pytest.mark.asyncio
async def test_rates_can_be_changed_and_the_change_is_audited(api, world) -> None:  # noqa: F811
    r = await _req(api, world, bill_rate=95, pay_rate=70)
    r2 = await api.patch(f"{REQS}/{r['id']}", headers=_h(world.am), json={"bill_rate": 100})
    assert r2.status_code == 200 and r2.json()["profit_per_hour"] == 30
    hist = r2.json()["history"]
    upd = next(h for h in hist if h["action"] == "staffing.requirement_updated")
    assert upd["context"]["prior"]["bill_rate"] in ("95.00", "95")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("body", "field"),
    [
        ({"staffing_type": "full_time", "salary": 100000, "fee_pct": 120}, "fee_pct"),
        (
            {
                "staffing_type": "enterprise_account",
                "bill_rate": 80,
                "pay_rate": 60,
                "vms_fee_pct": 70,
            },
            "vms_fee_pct",
        ),
        ({"bill_rate": 9000, "pay_rate": 70}, "bill_rate"),
    ],
)
async def test_bad_rates_are_refused_on_their_field(api, world, body, field) -> None:  # noqa: F811
    r = await api.post(
        REQS,
        headers=_h(world.am),
        json={
            "account_id": str(world.st_account.id),
            "title": "X",
            "positions": 1,
            "hiring_manager_contact_id": str(world.hm.id),
            "staffing_type": "tm_consulting",
            **body,
        },
    )
    assert r.status_code == 422, r.text
    assert field in r.text


@pytest.mark.asyncio
async def test_a_negative_rate_is_refused(api, world) -> None:  # noqa: F811
    r = await api.post(
        REQS,
        headers=_h(world.am),
        json={
            "account_id": str(world.st_account.id),
            "title": "X",
            "positions": 1,
            "hiring_manager_contact_id": str(world.hm.id),
            "staffing_type": "tm_consulting",
            "bill_rate": -5,
            "pay_rate": 1,
        },
    )
    assert r.status_code == 422


# ---------------------------------------------------------------- leads


@pytest.mark.asyncio
async def test_lead_estimates_and_conversion_carry_rates(api, world) -> None:  # noqa: F811
    lead = await _lead(api, world, estimated_positions=5, est_bill_rate=115, est_pay_rate=85)
    assert lead["est_profit_per_hour"] == 30
    assert lead["est_monthly_profit"] == 24000  # 30 x 160 x 5

    conv = await api.post(
        f"/api/v1/staffing/leads/{lead['id']}/convert",
        headers=_h(world.am),
        json={
            "title": "Security operations",
            "roles": [
                {
                    "title": "SOC analyst",
                    "staffing_type": "tm_consulting",
                    "positions": 3,
                    "bill_rate": 115,
                    "pay_rate": 85,
                },
                {
                    "title": "SOC lead",
                    "staffing_type": "full_time",
                    "positions": 1,
                    "salary": 160000,
                    "fee_pct": 20,
                },
            ],
        },
    )
    assert conv.status_code == 200, conv.text
    # The two rows are two ROLES of ONE engagement (2026-12-01) — they used to
    # be two requirements, which is why the dialog's "+ Add role" button
    # created a second engagement. See
    # tests/integration/test_convert_makes_one_requirement_live.py.
    reqs = conv.json()["requirements"]
    assert len(reqs) == 1 and reqs[0]["title"] == "Security operations"

    # A requirement of MIXED types rolls up both kinds of money — the T&M
    # role's monthly profit and the full-time role's one-off fee — because
    # those are SUMS over the roles, each priced on its own rates.
    assert reqs[0]["monthly_profit_open"] == 14400  # 30 x 160 x 3
    assert reqs[0]["hiring_fees_open"] == 32000  # 160000 x 20%

    # The PER-UNIT figures go honestly absent instead. "The hiring fee" of a
    # requirement holding a T&M analyst and a full-time lead is not a number;
    # returning the full-time role's would label it as the whole engagement's.
    assert reqs[0]["hiring_fee"] is None

    by_role = {
        x["title"]: x
        for x in (await api.get(f"{REQS}/{reqs[0]['id']}", headers=_h(world.am))).json()["roles"]
    }
    assert by_role["SOC analyst"]["monthly_profit_open"] == 14400
    assert by_role["SOC lead"]["hiring_fee"] == 32000


@pytest.mark.asyncio
async def test_a_bad_rate_in_one_convert_row_names_the_row(api, world) -> None:  # noqa: F811
    lead = await _lead(api, world)
    r = await api.post(
        f"/api/v1/staffing/leads/{lead['id']}/convert",
        headers=_h(world.am),
        json={
            "roles": [
                {"title": "A", "staffing_type": "tm_consulting", "positions": 1},
                {
                    "title": "B",
                    "staffing_type": "full_time",
                    "positions": 1,
                    "salary": 100000,
                    "fee_pct": 150,
                },
            ]
        },
    )
    # "Requirement 2" (a role is called a Requirement on screen since
    # 2026-12-15; before that it read "Role 2"). The rows have been roles of one
    # engagement since 2026-12-01, and the sentence has to name the row the
    # user has to go and fix.
    assert r.status_code == 422 and "Requirement 2" in r.text
    # All-or-nothing: the lead is not converted.
    lead2 = (await api.get(f"/api/v1/staffing/leads/{lead['id']}", headers=_h(world.am))).json()
    assert lead2["status"] == "new"


@pytest.mark.asyncio
async def test_a_lead_type_change_clears_estimates_it_no_longer_uses(api, world) -> None:  # noqa: F811
    lead = await _lead(api, world, est_bill_rate=100, est_pay_rate=80)
    r = await api.patch(
        f"/api/v1/staffing/leads/{lead['id']}",
        headers=_h(world.am),
        json={"staffing_type": "full_time", "est_salary": 120000, "est_fee_pct": 20},
    )
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["est_bill_rate"] is None and b["est_hiring_fee"] == 24000


# ---------------------------------------------------------------- stage


@pytest.mark.asyncio
async def test_the_owner_moves_the_stage_and_closed_stays_automatic(api, world) -> None:  # noqa: F811
    r = await _req(api, world, positions=1)
    assert r["stage"] == "open" and r["next_stage"] == "sourcing"
    s = await api.post(f"{REQS}/{r['id']}/stage", headers=_h(world.am), json={"stage": "sourcing"})
    assert s.status_code == 200 and s.json()["stage"] == "sourcing"

    # Someone who neither owns it nor manages the team cannot move it.
    other = await api.post(
        f"{REQS}/{r['id']}/stage", headers=_h(world.recruiter), json={"stage": "offer"}
    )
    assert other.status_code in (403, 404)
    # Closed is never typed in.
    bad = await api.post(f"{REQS}/{r['id']}/stage", headers=_h(world.am), json={"stage": "closed"})
    assert bad.status_code == 422

    # Deciding the only position closes it — the stage then reads Closed, and
    # it can no longer be moved by hand.
    done = await _decide(api, world, s.json(), 1, "won")
    assert done["status"] == "closed" and done["stage"] == "closed"
    late = await api.post(f"{REQS}/{r['id']}/stage", headers=_h(world.am), json={"stage": "offer"})
    assert late.status_code == 409

    tl = await api.get(
        f"/api/v1/staffing/timeline?kind=requirement&id={r['id']}", headers=_h(world.am)
    )
    assert "Stage: Sourcing" in [x["title"] for x in tl.json()]


@pytest.mark.asyncio
async def test_the_staffing_head_may_move_any_requirement(api, world) -> None:  # noqa: F811
    r = await _req(api, world, positions=1)
    s = await api.post(
        f"{REQS}/{r['id']}/stage", headers=_h(world.head), json={"stage": "interviewing"}
    )
    assert s.status_code == 200 and s.json()["stage_label"] == "Interviewing"


# ---------------------------------------------------------------- live preview


@pytest.mark.asyncio
async def test_the_form_preview_uses_the_formula_library(api, world) -> None:  # noqa: F811
    r = await api.post(
        "/api/v1/staffing/money/preview",
        headers=_h(world.am),
        json={
            "rows": [
                {"staffing_type": "tm_consulting", "bill_rate": 95, "pay_rate": 70, "positions": 4},
                {"staffing_type": "full_time", "salary": 150000, "fee_pct": 20, "positions": 1},
                {"staffing_type": "tm_consulting", "bill_rate": 95},
            ]
        },
    )
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["rows"][0]["profit_per_hour"] == 25 and b["rows"][0]["monthly_profit"] == 16000
    assert b["rows"][1]["hiring_fee"] == 30000
    assert b["rows"][2]["has_rates"] is False
    assert b["total"]["monthly_profit"] == 16000 and b["total"]["hiring_fees"] == 30000


@pytest.mark.asyncio
async def test_a_services_user_cannot_use_the_staffing_preview(api, world) -> None:  # noqa: F811
    r = await api.post(
        "/api/v1/staffing/money/preview", headers=_h(world.user_rep_a1), json={"rows": []}
    )
    assert r.status_code == 403


# ---------------------------------------------------------------- cards = drills


async def _book(api, world) -> None:  # noqa: F811
    """A small mixed book: won, lost and open seats of every type, plus an
    open lead with an estimate and one without."""
    tm = await _req(api, world, bill_rate=95, pay_rate=70, positions=3)
    tm = await _decide(api, world, tm, 1, "won")
    await _decide(api, world, tm, 2, "lost")
    ft = await _req(
        api, world, title="PM", staffing_type="full_time", salary=150000, fee_pct=20, positions=2
    )
    await _decide(api, world, ft, 1, "won")
    sow = await _req(
        api,
        world,
        title="SOW",
        staffing_type="sow_package",
        project_value=600000,
        project_cost=480000,
        duration_months=12,
        positions=4,
    )
    await _decide(api, world, sow, 1, "won")
    await _req(api, world, title="No rates yet", positions=1)
    await _lead(api, world, estimated_positions=2, est_bill_rate=110, est_pay_rate=80)
    await _lead(api, world, estimated_positions=3)


@pytest.mark.asyncio
async def test_today_money_cards_equal_the_lists_they_open(api, world) -> None:  # noqa: F811
    await _book(api, world)
    d = await api.get("/api/v1/staffing/dashboard?period=all", headers=_h(world.head))
    assert d.status_code == 200, d.text
    money = d.json()["money"]

    won = await _rows(api, world, f"{REQS}?page_size=200&position_outcome=won")
    assert money["monthly_profit"] == _sum(won, "monthly_profit_won") > 0
    assert money["monthly_billing"] == _sum(won, "monthly_billing_won") > 0

    fees = await _rows(
        api, world, f"{REQS}?page_size=200&position_outcome=won&staffing_type=full_time"
    )
    assert money["hiring_fees"] == _sum(fees, "hiring_fees_won") == 30000

    open_ = await _rows(api, world, f"{REQS}?page_size=200&position_outcome=open")
    assert money["possible_monthly_profit"] == _sum(open_, "monthly_profit_open") > 0

    leads = await _rows(api, world, "/api/v1/staffing/leads?page_size=200&status=new,working")
    assert money["leads"]["est_monthly_profit"] == _sum(leads, "est_monthly_profit") == 9600
    assert money["leads"]["leads_without_estimate"] >= 1
    assert money["roles_without_rates"] >= 1
    # "Possible monthly profit" is exactly its two clickable halves.
    assert money["possible_total"] == round(
        money["possible_monthly_profit"] + money["leads"]["est_monthly_profit"], 2
    )


@pytest.mark.asyncio
async def test_requirements_and_leads_page_cards_equal_their_lists(api, world) -> None:  # noqa: F811
    await _book(api, world)
    s = (await api.get("/api/v1/staffing/summary/requirements", headers=_h(world.head))).json()
    won = await _rows(api, world, f"{REQS}?page_size=200&position_outcome=won")
    # The drill must not be empty, or the assertion below is 0 == 0 and a
    # shared filter bug that emptied BOTH card and list would pass unnoticed.
    assert won, "no won requirements in the drill — the equality would be vacuous"
    assert s["money"]["monthly_profit"] == _sum(won, "monthly_profit_won") > 0
    ls = (await api.get("/api/v1/staffing/summary/leads", headers=_h(world.head))).json()
    leads = await _rows(api, world, "/api/v1/staffing/leads?page_size=200&status=new,working")
    assert leads, "no open leads in the drill — the equality would be vacuous"
    assert ls["est_monthly_profit"] == _sum(leads, "est_monthly_profit") > 0


@pytest.mark.asyncio
async def test_account_and_contact_money_equal_their_lists(api, world) -> None:  # noqa: F811
    await _book(api, world)
    aid, cid = str(world.st_account.id), str(world.hm.id)
    acct = (
        await api.get(f"/api/v1/staffing/stats/accounts?ids={aid}", headers=_h(world.head))
    ).json()[aid]["money"]
    won = await _rows(api, world, f"{REQS}?page_size=200&position_outcome=won&account_id={aid}")
    assert acct["monthly_profit"] == _sum(won, "monthly_profit_won") > 0
    open_ = await _rows(api, world, f"{REQS}?page_size=200&position_outcome=open&account_id={aid}")
    assert open_, "no open requirements in the drill — the equality would be vacuous"
    assert acct["possible_monthly_profit"] == _sum(open_, "monthly_profit_open") > 0
    leads = await _rows(
        api, world, f"/api/v1/staffing/leads?page_size=200&status=new,working&account_id={aid}"
    )
    assert leads, "no open leads in the drill — the equality would be vacuous"
    assert acct["leads"]["est_monthly_profit"] == _sum(leads, "est_monthly_profit") > 0

    contact = (
        await api.get(f"/api/v1/staffing/stats/contacts?ids={cid}", headers=_h(world.head))
    ).json()[cid]["money"]
    won_c = await _rows(
        api, world, f"{REQS}?page_size=200&position_outcome=won&hiring_manager_contact_id={cid}"
    )
    assert won_c, "no won requirements for this hiring manager — vacuous"
    assert contact["monthly_profit"] == _sum(won_c, "monthly_profit_won") > 0
    # NOT `> 0`: this hiring manager may legitimately have no full-time
    # placements, and a zero here is a real answer. The non-empty drill above
    # is what stops the pair being compared as two empty sets.
    assert contact["hiring_fees"] == _sum(won_c, "hiring_fees_won")


@pytest.mark.asyncio
async def test_the_leaderboard_profit_is_the_owners_won_money(api, world) -> None:  # noqa: F811
    await _book(api, world)
    d = (await api.get("/api/v1/staffing/dashboard?period=all", headers=_h(world.head))).json()
    me = next(r for r in d["top_positions_won"] if r["user_id"] == str(world.am.id))
    mine = await _rows(
        api, world, f"{REQS}?page_size=200&position_outcome=won&owner_user_id={world.am.id}"
    )
    assert me["monthly_profit"] == _sum(mine, "monthly_profit_won") > 0


@pytest.mark.asyncio
async def test_the_est_profit_card_lists_only_the_leads_it_adds_up(api, world) -> None:  # noqa: F811
    """ "Est. monthly profit" opens the open leads WITH an estimate (their
    rows add up to it); "N without an estimate" opens exactly the others —
    a lead with no rates adds nothing, so it is never mixed into the first."""
    await _book(api, world)
    ft = await _lead(
        api,
        world,
        staffing_type="full_time",
        estimated_positions=1,
        est_salary=120000,
        est_fee_pct=20,
    )
    half = await _lead(api, world, estimated_positions=2, est_bill_rate=100)  # pay missing
    s = (await api.get("/api/v1/staffing/summary/leads", headers=_h(world.head))).json()

    base = "/api/v1/staffing/leads?page_size=200&status=new,working"
    with_est = await _rows(api, world, f"{base}&has_estimate=true")
    without = await _rows(api, world, f"{base}&has_estimate=false")
    every = await _rows(api, world, base)

    assert with_est, "no estimated leads in the drill — the equality would be vacuous"
    assert _sum(with_est, "est_monthly_profit") == s["est_monthly_profit"] > 0
    assert _sum(with_est, "est_hiring_fees") == s["est_hiring_fees"]
    assert len(without) == s["leads_without_estimate"] >= 2
    assert len(with_est) + len(without) == len(every) == s["open_leads"]
    ids_with = {r["id"] for r in with_est}
    assert ft["id"] in ids_with and half["id"] not in ids_with
    # Nothing in the "with" list is blank; nothing in the "without" list has a figure.
    assert all(
        r["est_monthly_profit"] or r["est_hiring_fees"] or r["est_project_profit"] for r in with_est
    )
    assert not any(
        r["est_monthly_profit"] or r["est_hiring_fees"] or r["est_project_profit"] for r in without
    )


@pytest.mark.asyncio
async def test_reopening_a_closed_requirement_restarts_the_stage(api, world) -> None:  # noqa: F811
    """A candidate drops out after the requirement closed at Offer: undoing
    that win reopens it, the stage goes back to Sourcing (the seat needs a new
    candidate), and the other decided seats are untouched."""
    r = await _req(api, world, bill_rate=95, pay_rate=70, positions=2)
    s = await api.post(f"{REQS}/{r['id']}/stage", headers=_h(world.am), json={"stage": "offer"})
    r = await _decide(api, world, s.json(), 1, "won")
    r = await _decide(api, world, r, 2, "won")
    assert r["status"] == "closed" and r["stage"] == "closed"

    won = next(p for p in r["positions"] if p["seq"] == 2)
    back = await api.post(
        f"{REQS}/{r['id']}/positions/{won['id']}/reopen",
        headers=_h(world.head),
        json={"reason": "Candidate dropped out in week one"},
    )
    assert back.status_code == 200, back.text
    b = back.json()
    assert b["status"] == "open" and b["stage"] == "sourcing"
    assert b["positions_won"] == 1 and b["positions_open"] == 1

    tl = await api.get(
        f"/api/v1/staffing/timeline?kind=requirement&id={r['id']}", headers=_h(world.am)
    )
    stage_rows = [x for x in tl.json() if x["title"] == "Stage: Sourcing"]
    assert stage_rows and "reopened" in (stage_rows[0]["detail"] or "")


@pytest.mark.asyncio
async def test_reopening_with_more_positions_also_restarts_the_stage(api, world) -> None:  # noqa: F811
    r = await _req(api, world, positions=1)
    await api.post(f"{REQS}/{r['id']}/stage", headers=_h(world.am), json={"stage": "interviewing"})
    fresh = (await api.get(f"{REQS}/{r['id']}", headers=_h(world.am))).json()
    r = await _decide(api, world, fresh, 1, "lost")
    assert r["status"] == "closed"
    more = await api.post(
        f"{REQS}/{r['id']}/positions",
        headers=_h(world.am),
        json={"count": 2, "reason": "Client asked for two more"},
    )
    assert more.status_code == 200, more.text
    assert more.json()["status"] == "open" and more.json()["stage"] == "sourcing"


@pytest.mark.asyncio
async def test_a_stage_never_moved_past_open_stays_open_on_reopen(api, world) -> None:  # noqa: F811
    r = await _req(api, world, positions=1)
    r = await _decide(api, world, r, 1, "lost")
    lost = r["positions"][0]
    back = await api.post(
        f"{REQS}/{r['id']}/positions/{lost['id']}/reopen",
        headers=_h(world.am),
        json={"reason": "Wrongly marked"},
    )
    assert back.json()["status"] == "open" and back.json()["stage"] == "open"


@pytest.mark.asyncio
async def test_sow_and_full_time_lead_totals_add_up_across_leads(api, world) -> None:  # noqa: F811
    """The card's "+ est. hiring fees" and "+ est. SOW profit" lines are the
    totals over ALL open leads of that type — the sum of the list column."""
    await _lead(
        api,
        world,
        staffing_type="sow_package",
        estimated_positions=4,
        est_project_value=650000,
        est_project_cost=550000,
    )
    await _lead(
        api,
        world,
        staffing_type="sow_package",
        estimated_positions=2,
        est_project_value=300000,
        est_project_cost=240000,
    )
    await _lead(
        api,
        world,
        staffing_type="full_time",
        estimated_positions=1,
        est_salary=120000,
        est_fee_pct=20,
    )
    await _lead(
        api,
        world,
        staffing_type="full_time",
        estimated_positions=2,
        est_salary=240000,
        est_fee_pct=20,
    )
    s = (await api.get("/api/v1/staffing/summary/leads", headers=_h(world.head))).json()
    rows = await _rows(
        api, world, "/api/v1/staffing/leads?page_size=200&status=new,working&has_estimate=true"
    )
    assert s["est_project_profit"] == _sum(rows, "est_project_profit") >= 160000
    assert s["est_hiring_fees"] == _sum(rows, "est_hiring_fees") >= 120000
    d = (await api.get("/api/v1/staffing/dashboard?period=all", headers=_h(world.head))).json()
    assert d["money"]["leads"]["est_project_profit"] == s["est_project_profit"]
    assert d["money"]["leads"]["est_hiring_fees"] == s["est_hiring_fees"]


# ---------------------------------------------------------------- hiring manager


@pytest.mark.asyncio
async def test_a_lead_without_a_hiring_manager_cannot_be_converted(api, world) -> None:  # noqa: F811
    lead = await _lead(api, world, hiring_manager_contact_id=None)
    r = await api.post(
        f"/api/v1/staffing/leads/{lead['id']}/convert",
        headers=_h(world.am),
        json={"requirements": [{"title": "Dev", "staffing_type": "tm_consulting", "positions": 1}]},
    )
    assert r.status_code == 422 and "hiring_manager" in r.text
    # Nothing was created and the lead is still open.
    again = (await api.get(f"/api/v1/staffing/leads/{lead['id']}", headers=_h(world.am))).json()
    assert again["status"] == "new" and again["requirements"] == []


@pytest.mark.asyncio
async def test_the_hiring_manager_can_be_named_while_converting(api, world) -> None:  # noqa: F811
    lead = await _lead(api, world, hiring_manager_contact_id=None)
    r = await api.post(
        f"/api/v1/staffing/leads/{lead['id']}/convert",
        headers=_h(world.am),
        json={
            "hiring_manager_contact_id": str(world.hm.id),
            "requirements": [{"title": "Dev", "staffing_type": "tm_consulting", "positions": 1}],
        },
    )
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["status"] == "closed_won" and b["hiring_manager_contact_id"] == str(world.hm.id)
    assert b["requirements"][0]["hiring_manager_contact_id"] == str(world.hm.id)
    tl = await api.get(f"/api/v1/staffing/timeline?kind=lead&id={lead['id']}", headers=_h(world.am))
    assert "Hiring manager identified" in [x["title"] for x in tl.json()]


@pytest.mark.asyncio
async def test_a_plain_contact_cannot_be_named_as_hiring_manager_on_convert(api, world) -> None:  # noqa: F811
    lead = await _lead(api, world, hiring_manager_contact_id=None)
    r = await api.post(
        f"/api/v1/staffing/leads/{lead['id']}/convert",
        headers=_h(world.am),
        json={
            "hiring_manager_contact_id": str(world.plain.id),
            "requirements": [{"title": "Dev", "staffing_type": "tm_consulting", "positions": 1}],
        },
    )
    assert r.status_code in (400, 404, 409, 422), r.text


@pytest.mark.asyncio
async def test_an_enterprise_only_conversion_may_go_without_one(api, world) -> None:  # noqa: F811
    lead = await _lead(
        api, world, staffing_type="enterprise_account", hiring_manager_contact_id=None
    )
    r = await api.post(
        f"/api/v1/staffing/leads/{lead['id']}/convert",
        headers=_h(world.am),
        json={
            "requirements": [
                {"title": "Contractors", "staffing_type": "enterprise_account", "positions": 3}
            ]
        },
    )
    assert r.status_code == 200, r.text
    # …but one non-Enterprise role among them brings the rule back.
    lead2 = await _lead(
        api, world, staffing_type="enterprise_account", hiring_manager_contact_id=None
    )
    r2 = await api.post(
        f"/api/v1/staffing/leads/{lead2['id']}/convert",
        headers=_h(world.am),
        json={
            "requirements": [
                {"title": "Contractors", "staffing_type": "enterprise_account", "positions": 3},
                {"title": "PM", "staffing_type": "full_time", "positions": 1},
            ]
        },
    )
    assert r2.status_code == 422


@pytest.mark.asyncio
async def test_a_new_requirement_needs_a_hiring_manager_unless_enterprise(api, world) -> None:  # noqa: F811
    base = {"account_id": str(world.st_account.id), "title": "X", "positions": 1}
    r = await api.post(REQS, headers=_h(world.am), json={**base, "staffing_type": "tm_consulting"})
    assert r.status_code == 422 and "hiring_manager" in r.text
    ok = await api.post(
        REQS, headers=_h(world.am), json={**base, "staffing_type": "enterprise_account"}
    )
    assert ok.status_code == 201, ok.text


@pytest.mark.asyncio
async def test_editing_cannot_remove_the_hiring_manager(api, world) -> None:  # noqa: F811
    r = await _req(api, world)
    cleared = await api.patch(
        f"{REQS}/{r['id']}", headers=_h(world.am), json={"hiring_manager_contact_id": None}
    )
    assert cleared.status_code == 422
    # An Enterprise requirement without one cannot be switched to T&M either.
    ent = await api.post(
        REQS,
        headers=_h(world.am),
        json={
            "account_id": str(world.st_account.id),
            "title": "E",
            "positions": 1,
            "staffing_type": "enterprise_account",
        },
    )
    switched = await api.patch(
        f"{REQS}/{ent.json()['id']}", headers=_h(world.am), json={"staffing_type": "tm_consulting"}
    )
    assert switched.status_code == 422
    # Other edits to a requirement that already has one still work.
    ok = await api.patch(f"{REQS}/{r['id']}", headers=_h(world.am), json={"title": "Renamed"})
    assert ok.status_code == 200


# ---------------------------------------------------------------- won → offer


@pytest.mark.asyncio
async def test_marking_a_position_won_moves_the_stage_to_offer(api, world) -> None:  # noqa: F811
    r = await _req(api, world, positions=3)
    await api.post(f"{REQS}/{r['id']}/stage", headers=_h(world.am), json={"stage": "sourcing"})
    fresh = (await api.get(f"{REQS}/{r['id']}", headers=_h(world.am))).json()
    after = await _decide(api, world, fresh, 1, "won")
    assert after["status"] == "open" and after["stage"] == "offer"
    tl = await api.get(
        f"/api/v1/staffing/timeline?kind=requirement&id={r['id']}", headers=_h(world.am)
    )
    row = next(x for x in tl.json() if x["title"] == "Stage: Offer")
    assert "position won" in (row["detail"] or "") and "Sourcing" in row["detail"]


@pytest.mark.asyncio
async def test_a_lost_position_does_not_move_the_stage(api, world) -> None:  # noqa: F811
    r = await _req(api, world, positions=2)
    await api.post(f"{REQS}/{r['id']}/stage", headers=_h(world.am), json={"stage": "submitted"})
    fresh = (await api.get(f"{REQS}/{r['id']}", headers=_h(world.am))).json()
    after = await _decide(api, world, fresh, 1, "lost")
    assert after["stage"] == "submitted"


@pytest.mark.asyncio
async def test_winning_the_last_position_still_closes_the_requirement(api, world) -> None:  # noqa: F811
    r = await _req(api, world, positions=1)
    after = await _decide(api, world, r, 1, "won")
    assert after["status"] == "closed" and after["stage"] == "closed"


@pytest.mark.asyncio
async def test_a_decided_position_records_who_decided_it_and_no_made_up_note(api, world) -> None:  # noqa: F811
    r = await _req(api, world, positions=2)
    r = await _decide(api, world, r, 1, "won")
    r = await _decide(api, world, r, 2, "lost")
    p1 = next(p for p in r["positions"] if p["seq"] == 1)
    p2 = next(p for p in r["positions"] if p["seq"] == 2)
    assert p1["outcome_reason"] is None  # no hard-coded company name
    assert p1["decided_by_name"] == "Am Test"
    assert p2["outcome_reason"] == "n/a" and p2["decided_by_name"] == "Am Test"


async def test_the_requirement_page_carries_the_working_behind_its_profit_card(api, world) -> None:  # noqa: F811
    """The (i) popup on the Profit card: the server sends the working, and its
    result lines are the card's own figures — after a seat is won they move
    with the card."""
    r = await _req(
        api,
        world,
        staffing_type="enterprise_account",
        positions=2,
        bill_rate=95,
        pay_rate=70,
        vms_fee_pct=10,
    )
    got = (await api.get(f"{REQS}/{r['id']}", headers=_h(world.am))).json()
    res = {s["label"]: s["result"] for s in got["money_working"]["steps"]}
    assert res["Profit per hour"] == "$15.50 / hr" and got["profit_per_hour"] == 15.5
    assert res["Open, per month"] == "$4,960 / mo" and got["monthly_profit_open"] == 4960.0
    assert res["Won, per month"] == "$0 / mo"

    await _decide(api, world, got, 1, "won")
    got = (await api.get(f"{REQS}/{r['id']}", headers=_h(world.am))).json()
    res = {s["label"]: s["result"] for s in got["money_working"]["steps"]}
    assert res["Won, per month"] == "$2,480 / mo" and got["monthly_profit_won"] == 2480.0
    assert res["Open, per month"] == "$2,480 / mo"


async def test_no_rates_means_no_working(api, world) -> None:  # noqa: F811
    r = await _req(api, world)  # T&M with no rates
    got = (await api.get(f"{REQS}/{r['id']}", headers=_h(world.am))).json()
    assert got["has_rates"] is False and got["money_working"] is None
