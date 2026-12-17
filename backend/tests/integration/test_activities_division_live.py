
from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest

from tests.integration.test_recruiter_persona_live import _assign  # noqa: F401
from tests.integration.test_staffing_money_live import REQS, _h, _req, api, world  # noqa: F401

pytestmark = pytest.mark.integration

ACT = "/api/v1/activities"


async def _log(api, user, **body):  # noqa: F811
    payload = {"activity_type": "call", "occurred_at": datetime.now(UTC).isoformat(), **body}
    r = await api.post(ACT, headers=_h(user), json=payload)
    assert r.status_code == 201, r.text
    return r.json()


async def _everything(api, user):  # noqa: F811
    rows, offset = [], 0
    while True:
        r = await api.get(f"{ACT}?limit=200&offset={offset}", headers=_h(user))
        assert r.status_code == 200, r.text
        body = r.json()
        rows += body["items"]
        if len(body["items"]) < 200:
            return rows, body["total"]
        offset += 200


@pytest.mark.asyncio
async def test_each_division_sees_only_its_own_activities(api, world) -> None:  # noqa: F811
    tag = uuid.uuid4().hex[:6]
    svc = await _log(api, world.user_rep_a1, subject=f"Services call {tag}", account_id=str(world.account_a1.id))
    stf = await _log(api, world.am, subject=f"Staffing call {tag}", account_id=str(world.st_account.id))

    s_rows, s_total = await _everything(api, world.am)
    v_rows, v_total = await _everything(api, world.user_rep_a1)
    s_ids, v_ids = {r["id"] for r in s_rows}, {r["id"] for r in v_rows}

    assert stf["id"] in s_ids and svc["id"] in v_ids
    assert svc["id"] not in s_ids and stf["id"] not in v_ids
    assert not (s_ids & v_ids)
    assert s_total == len(s_rows) and v_total == len(v_rows)

    assert (await api.get(f"{ACT}/{svc['id']}", headers=_h(world.am))).status_code == 404
    assert (await api.get(f"{ACT}/{stf['id']}", headers=_h(world.user_rep_a1))).status_code == 404


@pytest.mark.asyncio
async def test_a_staffing_opportunity_labels_its_activity(api, world) -> None:  # noqa: F811
    req = await _req(api, world, positions=1, title="Data platform")
    act = await _log(api, world.am, subject="Called the hiring manager", requirement_id=req["id"],
                     account_id=str(world.st_account.id))
    rows, _ = await _everything(api, world.am)
    row = next(r for r in rows if r["id"] == act["id"])
    assert row["requirement_id"] == req["id"]
    assert row["requirement_title"] == "Data platform"
    assert row["requirement_short_id"] == req["short_id"]


@pytest.mark.asyncio
async def test_a_recruiter_sees_only_their_opportunities_activity(api, world) -> None:  # noqa: F811
    mine = await _req(api, world, positions=1, title="Mainframe Developer")
    other = await _req(api, world, positions=1, title="Functional Analyst")
    assert (await _assign(api, world, mine["id"], mine["roles"][0]["id"], [world.recruiter.id])).status_code == 200
    acct = str(world.st_account.id)
    on_mine = await _log(api, world.am, subject="On mine", requirement_id=mine["id"], account_id=acct)
    on_other = await _log(api, world.am, subject="On other", requirement_id=other["id"], account_id=acct)
    on_account = await _log(api, world.am, subject="Account call", account_id=str(world.st_account.id))

    rows, total = await _everything(api, world.recruiter)
    ids = {r["id"] for r in rows}
    assert on_mine["id"] in ids
    assert on_other["id"] not in ids and on_account["id"] not in ids
    assert total == len(rows)

    am_ids = {r["id"] for r in (await _everything(api, world.am))[0]}
    assert {on_mine["id"], on_other["id"], on_account["id"]} <= am_ids


@pytest.mark.asyncio
async def test_tasks_stay_in_their_division(api, world, session) -> None:  # noqa: F811
    from src.models.activity_transcript import ActionItem, ActionItemStatus

    v = ActionItem(org_id=world.org_a.id, division="services", owner_user_id=world.user_rep_a1.id,
                   description="Services follow-up", status=ActionItemStatus.OPEN)
    s = ActionItem(org_id=world.org_a.id, division="staffing", owner_user_id=world.am.id,
                   description="Staffing follow-up", status=ActionItemStatus.OPEN)
    session.add_all([v, s])
    await session.flush()

    def ids(resp):
        assert resp.status_code == 200, resp.text
        return {r["id"] for r in resp.json()["items"]}

    s_ids = ids(await api.get("/api/v1/action-items?limit=200", headers=_h(world.am)))
    v_ids = ids(await api.get("/api/v1/action-items?limit=200", headers=_h(world.user_rep_a1)))
    assert str(s.id) in s_ids and str(v.id) in v_ids
    assert str(v.id) not in s_ids and str(s.id) not in v_ids


TASKS = "/api/v1/action-items"


async def _task(api, user, **anchor):  # noqa: F811
    return await api.post(TASKS, headers=_h(user), json={
        "description": f"Next step {uuid.uuid4().hex[:5]}", "owner_user_id": str(user.id), **anchor,
    })


@pytest.mark.asyncio
async def test_a_staffing_task_attaches_to_a_lead_opportunity_account_or_contact(api, world) -> None:  # noqa: F811
    from tests.integration.test_staffing_division_live import _lead

    lead = await _lead(api, world)
    req = await _req(api, world, positions=1, title="QA Engineer")
    cases = {
        "lead": ({"lead_id": lead["id"]}, lead["subject"]),
        "requirement": ({"requirement_id": req["id"]}, f"QA Engineer ({req['short_id']})"),
        "account": ({"account_id": str(world.st_account.id)}, world.st_account.name),
        "contact": ({"contact_id": str(world.hm.id)}, "Dana Brooks"),
    }
    made = {}
    for kind, (anchor, label) in cases.items():
        r = await _task(api, world.am, **anchor)
        assert r.status_code == 201, (kind, r.text)
        assert r.json()["anchor_kind"] == kind and r.json()["anchor_label"] == label, r.json()
        made[kind] = r.json()["id"]

    listed = (await api.get(f"{TASKS}?owner_user_id={world.am.id}&limit=200", headers=_h(world.am))).json()
    by_id = {t["id"]: t for t in listed["items"]}
    for kind, tid in made.items():
        assert by_id[tid]["anchor_kind"] == kind, kind


@pytest.mark.asyncio
async def test_staffing_and_services_each_keep_their_own_links(api, world) -> None:  # noqa: F811
    none = await _task(api, world.am)
    assert none.status_code == 422, none.text
    deal = await _task(api, world.am, opportunity_id=str(uuid.uuid4()))
    assert deal.status_code == 422 and deal.json()["error"]["details"]["field"] == "opportunity_id", deal.text
    cross = await _task(api, world.am, account_id=str(world.account_a1.id))
    assert cross.status_code == 404, cross.text

    for anchor in ({"account_id": str(world.account_a1.id)}, {"contact_id": str(world.hm.id)},
                   {"requirement_id": str(uuid.uuid4())}):
        r = await _task(api, world.user_rep_a1, **anchor)
        assert r.status_code == 422, (anchor, r.text)
    r = await _task(api, world.user_rep_a1, lead_id=str(uuid.uuid4()))
    assert r.status_code == 404, r.text


@pytest.mark.asyncio
async def test_the_head_of_operations_can_complete_their_teams_task(api, world) -> None:  # noqa: F811
    r = await _task(api, world.am, account_id=str(world.st_account.id))
    assert r.status_code == 201, r.text
    done = await api.post(f"{TASKS}/{r.json()['id']}/complete", headers=_h(world.head))
    assert done.status_code == 200, done.text
    assert done.json()["status"] == "completed"
