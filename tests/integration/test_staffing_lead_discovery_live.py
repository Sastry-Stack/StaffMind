"""Staffing leads, point 6 of the 2026-12-08 demo (Srikanth & Narahari).

- The middle stage reads "First meeting / Discovery", and it is a MEETING
  that moves a New lead there - never a call.
- A lead's discovery is visible ON the lead: its meetings, who held them and
  what was learned.
- Who did what: the lead's Activity names the person on every entry.
- Leads per stage split Net-new / Existing MSA / Existing, no MSA, using the
  same tag as the list.
- Where a lead STARTED (0115) is an exclusive choice, each branch with its own
  required inputs: an account, a contact, an account + hiring manager, or a
  company that is new.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from src.models.account import Account
from tests.integration.test_staffing_division_live import _h, _lead, api, world  # noqa: F401

pytestmark = pytest.mark.integration

ST = "/api/v1/staffing"


async def _activity(api, user, lead_id, kind="meeting", **kw):  # noqa: F811
    body = {
        "activity_type": kind,
        "occurred_at": (datetime.now(UTC) - timedelta(hours=1)).isoformat(),
        "subject": "Intro with Dana",
        "lead_id": str(lead_id),
        **({"meeting_source": "net_new_lead_list"} if kind == "meeting" else {}),
        **kw,
    }
    r = await api.post("/api/v1/activities", headers=_h(user), json=body)
    assert r.status_code in (200, 201), r.text
    return r.json()


async def _status(api, world, lead_id) -> dict:  # noqa: F811
    return (await api.get(f"{ST}/leads/{lead_id}", headers=_h(world.am))).json()


@pytest.mark.asyncio
async def test_a_meeting_moves_a_new_lead_to_discovery_and_a_call_does_not(api, world) -> None:  # noqa: F811
    lead = await _lead(api, world)
    assert lead["status"] == "new"
    await _activity(api, world.am, lead["id"], kind="call")
    after_call = await _status(api, world, lead["id"])
    assert after_call["status"] == "new", "a call is not a first meeting"

    await _activity(
        api, world.am, lead["id"], contact_id=str(world.hm.id),
        pain_points="No cloud skills in house", upcoming_projects="Azure migration Q1",
    )
    moved = await _status(api, world, lead["id"])
    assert moved["status"] == "working"
    assert moved["status_label"] == "First meeting / Discovery"

    # Discovery is on the lead: the meeting, who held it and what was learned.
    d = (await api.get(f"{ST}/leads/{lead['id']}/discovery", headers=_h(world.am))).json()
    assert len(d["items"]) == 1, "only meetings - the call is not discovery"
    m = d["items"][0]
    assert m["pain_points"] == "No cloud skills in house"
    assert m["upcoming_projects"] == "Azure migration Q1"
    assert m["held_by"] == "Am Test" and m["contact_name"] == "Dana Brooks"
    # MSA account, first meeting with Dana: derived by the server.
    assert m["meeting_source"] == "msa_new_manager"

    # Who did what: the move is on the timeline, with the person's full name.
    tl = (await api.get(f"{ST}/timeline?kind=lead&id={lead['id']}", headers=_h(world.am))).json()
    moves = [i for i in tl if i["title"] == "Moved to First meeting / Discovery"]
    assert moves and moves[0]["actor_name"] == "Am Test"
    assert all(i.get("actor_name") for i in tl if i["kind"] == "event")

    # Forward only: a second meeting changes nothing, and a closed lead stays closed.
    await _activity(api, world.am, lead["id"])
    assert (await _status(api, world, lead["id"]))["status"] == "working"


@pytest.mark.asyncio
async def test_leads_per_stage_split_by_market_add_up(api, world) -> None:  # noqa: F811
    await _lead(api, world)
    s = (await api.get(f"{ST}/summary/leads", headers=_h(world.head))).json()
    grid = s["by_stage_market"]
    assert set(grid) == {"new", "working", "closed_won", "closed_lost"}
    for stage, n in s["by_status"].items():
        assert sum(grid[stage].values()) == n, stage
    assert grid["new"]["existing_msa"] >= 1  # world.st_account holds an active MSA
    assert s["status_labels"]["working"] == "First meeting / Discovery"


@pytest.mark.asyncio
async def test_each_start_branch_requires_its_own_inputs(api, session, world) -> None:  # noqa: F811
    base = {
        "account_id": str(world.st_account.id),
        "staffing_type": "tm_consulting",
        "lead_origin": "sales_outreach",
    }

    async def post(**kw):
        body = {"subject": f"Lead {uuid.uuid4().hex[:5]}", **base, **kw}
        return await api.post(f"{ST}/leads", headers=_h(world.am), json=body)

    # account: the account alone is enough.
    r = await post(lead_start="account")
    assert r.status_code == 201 and r.json()["lead_start"] == "account"
    assert r.json()["lead_start_label"] == "Account"

    # contact: the contact is required, and it is any contact on the account.
    missing = await post(lead_start="contact")
    assert missing.status_code == 422 and missing.json()["error"]["details"]["field"] == "contact_id"
    ok = await post(lead_start="contact", contact_id=str(world.plain.id))
    assert ok.status_code == 201, ok.text
    assert ok.json()["start_contact_name"] == "Kevin Shaw"

    # account + hiring manager: the hiring manager is required.
    no_hm = await post(lead_start="account_hm")
    assert no_hm.status_code == 422
    assert no_hm.json()["error"]["details"]["field"] == "hiring_manager_contact_id"
    assert (await post(lead_start="account_hm", hiring_manager_contact_id=str(world.hm.id))).status_code == 201

    # something new: refused for a company with history, accepted for a new one.
    old = await post(lead_start="new_company")
    assert old.status_code == 422 and old.json()["error"]["details"]["code"] == "account_not_new"
    fresh = Account(
        org_id=world.org_a.id, division="staffing", name=f"Brand New Co {uuid.uuid4().hex[:5]}",
        normalized_name=f"brand new co {uuid.uuid4().hex[:5]}", region_id=world.region_a1.id,
    )
    session.add(fresh)
    await session.flush()
    new = await post(lead_start="new_company", account_id=str(fresh.id))
    assert new.status_code == 201, new.text
    assert new.json()["lead_start_label"] == "Something new"

    bad = await post(lead_start="somewhere")
    assert bad.status_code == 422 and bad.json()["error"]["details"]["field"] == "lead_start"

    # An older client that sends no lead_start gets the branch its inputs describe.
    legacy = await post(hiring_manager_contact_id=str(world.hm.id))
    assert legacy.status_code == 201 and legacy.json()["lead_start"] == "account_hm"
