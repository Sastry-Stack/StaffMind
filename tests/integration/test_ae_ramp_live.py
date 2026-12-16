"""AE ramp & recency over real HTTP (0113, the client's "StaffMind Dashboard Outline").

Tombstone for everything the outline asked for that the StaffMind did not hold:
  * the meeting source tag (required on a Talent Solutions meeting, absent on
    Services) and its suggestion; the discovery notes;
  * a won seat's dates, a lost seat's countable reason;
  * submittals and client interviews, who may log them, the stage catching up;
  * the lead's Net-new / MSA tag and its filter;
  * hire date and reports-to on a user;
  * the benchmarks (who may change them, validation, audit);
  * the scorecard, the pipeline by stage and the attention queue — and who
    sees whose rows;
  * the account page's placement figures.

Every "cannot see" has its control: the person who should see it, does.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import select, update

from src.models.account import Account
from src.models.audit_log import AuditLog
from src.models.requirement import RequirementRole
from tests.integration.test_staffing_division_live import _h, _lead, api, world  # noqa: F401
from tests.integration.test_staffing_money_live import REQS, _req  # noqa: F401

pytestmark = pytest.mark.integration

ST = "/api/v1/staffing"
TODAY = datetime.now(UTC).date()


async def _meeting(api, user, account_id, *, source="net_new_lead_list", when=None, **kw):  # noqa: F811
    body = {
        "activity_type": "meeting",
        "occurred_at": (when or datetime.now(UTC) - timedelta(hours=1)).isoformat(),
        "subject": "Intro",
        "account_id": str(account_id),
        **({"meeting_source": source} if source else {}),
        **kw,
    }
    return await api.post("/api/v1/activities", headers=_h(user), json=body)


async def _decide(api, user, req, seq, outcome, **kw):  # noqa: F811
    pos = next(p for p in req["positions"] if p["seq"] == seq)
    return await api.post(
        f"{REQS}/{req['id']}/positions/{pos['id']}/decide",
        headers=_h(user),
        json={"outcome": outcome, **kw},
    )


async def _event(api, user, req, *, kind="submittal", on=None, candidates=2, role=0, **kw):  # noqa: F811
    return await api.post(
        f"{REQS}/{req['id']}/roles/{req['roles'][role]['id']}/events",
        headers=_h(user),
        json={"kind": kind, "occurred_on": (on or TODAY).isoformat(), "candidates": candidates, **kw},
    )


async def _hire(session, user, days_ago: int, reports_to=None) -> None:
    user.hire_date = TODAY - timedelta(days=days_ago)
    if reports_to is not None:
        user.reports_to_user_id = reports_to.id
    await session.flush()


async def _non_msa_account(session, world):  # noqa: F811
    sfx = uuid.uuid4().hex[:6]
    a = Account(
        org_id=world.org_a.id,
        division="staffing",
        name=f"Horizon {sfx}",
        normalized_name=f"horizon {sfx}",
        region_id=world.region_a1.id,
        agreement_status="none",
    )
    session.add(a)
    await session.flush()
    return a


# ---------------------------------------------------------------- meeting source


@pytest.mark.asyncio
async def test_the_server_sets_every_meetings_source(api, session, world) -> None:  # noqa: F811
    """2026-12-10: the source is derived for EVERY Talent Solutions meeting -
    account, contact or lead - from the account's agreement and whether we met
    the person before. A value sent by an Account Executive is ignored; only a
    Head of Operations may override it, and the audit row says which."""
    horizon = await _non_msa_account(session, world)
    # No MSA: net-new, whatever the AE sends.
    r = await _meeting(api, world.am, horizon.id, source="msa_check_in")
    assert r.status_code == 201, r.text
    assert r.json()["meeting_source"] == "net_new_lead_list"
    # Sent nothing at all: still a source, never a 422.
    r2 = await _meeting(api, world.am, horizon.id, source=None)
    assert r2.status_code == 201 and r2.json()["meeting_source"] == "net_new_lead_list"
    # Logged from a contact: the contact's account decides; first meeting with
    # this person inside an MSA is a new manager, the next is a check-in.
    first = await api.post("/api/v1/activities", headers=_h(world.am), json={
        "activity_type": "meeting", "occurred_at": datetime.now(UTC).isoformat(), "subject": "Intro",
        "contact_id": str(world.plain.id),
    })
    assert first.status_code == 201 and first.json()["meeting_source"] == "msa_new_manager"
    second = await api.post("/api/v1/activities", headers=_h(world.am), json={
        "activity_type": "meeting", "occurred_at": datetime.now(UTC).isoformat(), "subject": "Follow-up",
        "contact_id": str(world.plain.id),
    })
    assert second.json()["meeting_source"] == "msa_check_in"
    # A Head of Operations may override (an MSA signed before the account was
    # updated); the audit row records the override and what was derived.
    over = await _meeting(api, world.head, horizon.id, source="msa_check_in")
    assert over.status_code == 201 and over.json()["meeting_source"] == "msa_check_in"
    audit = (await session.execute(
        select(AuditLog).where(AuditLog.action == "activity.created").where(AuditLog.entity_id == uuid.UUID(over.json()["id"]))
    )).scalar_one()
    assert audit.context["meeting_source_basis"] == "override"
    assert audit.context["meeting_source_derived"] == "net_new_lead_list"
    bad = await _meeting(api, world.head, horizon.id, source="cold_call")
    assert bad.status_code == 422 and bad.json()["error"]["details"]["field"] == "meeting_source"

    ok = await _meeting(
        api, world.am, world.st_account.id, source=None,
        pain_points="Can't hire fast enough", upcoming_projects="Q1 rebuild, ~3 contractors",
    )
    assert ok.status_code == 201, ok.text
    body = ok.json()
    assert body["meeting_source"] == "msa_check_in"
    assert body["pain_points"] == "Can't hire fast enough"
    assert body["upcoming_projects"] == "Q1 rebuild, ~3 contractors"
    # The account's Activity panel shows where the meeting came from.
    tl = await api.get(f"{ST}/timeline?kind=account&id={world.st_account.id}", headers=_h(world.am))
    item = next(i for i in tl.json() if "Pain points: Can't hire" in (i.get("detail") or ""))
    assert "Existing MSA: check-in" in item["detail"] and "Pain points: Can't hire" in item["detail"]


@pytest.mark.asyncio
async def test_a_call_and_a_services_meeting_carry_no_source(api, world) -> None:  # noqa: F811
    call = await api.post(
        "/api/v1/activities",
        headers=_h(world.am),
        json={
            "activity_type": "call",
            "occurred_at": datetime.now(UTC).isoformat(),
            "account_id": str(world.st_account.id),
            "meeting_source": "msa_check_in",
        },
    )
    assert call.status_code == 201, call.text
    assert call.json()["meeting_source"] is None
    # Services is untouched: no source needed, none stored.
    svc = await api.post(
        "/api/v1/activities",
        headers=_h(world.user_rep_a1),
        json={
            "activity_type": "meeting",
            "occurred_at": datetime.now(UTC).isoformat(),
            "account_id": str(world.account_a1.id),
        },
    )
    assert svc.status_code == 201, svc.text
    assert svc.json()["meeting_source"] is None


@pytest.mark.asyncio
async def test_the_source_is_suggested_from_the_record(api, session, world) -> None:  # noqa: F811
    horizon = await _non_msa_account(session, world)
    r = await api.get(f"{ST}/meeting-source/suggest?account_id={horizon.id}", headers=_h(world.am))
    assert r.status_code == 200, r.text
    assert r.json()["source"] == "net_new_lead_list"
    # MSA account, nobody named: no "first meeting" to detect — a check-in.
    none = await api.get(f"{ST}/meeting-source/suggest?account_id={world.st_account.id}", headers=_h(world.am))
    assert none.json()["source"] == "msa_check_in" and "Pick the contact" in none.json()["why"]
    # MSA account, a hiring manager never met: a new manager.
    first = await api.get(
        f"{ST}/meeting-source/suggest?account_id={world.st_account.id}&contact_id={world.hm.id}",
        headers=_h(world.am),
    )
    assert first.json()["source"] == "msa_new_manager"
    assert (await _meeting(api, world.am, world.st_account.id, source="msa_new_manager", contact_id=str(world.hm.id))).status_code == 201
    again = await api.get(
        f"{ST}/meeting-source/suggest?account_id={world.st_account.id}&contact_id={world.hm.id}",
        headers=_h(world.am),
    )
    assert again.json()["source"] == "msa_check_in"


# ---------------------------------------------------------------- won / lost


@pytest.mark.asyncio
async def test_won_records_the_dates_each_type_has(api, world) -> None:  # noqa: F811
    tm = await _req(api, world, bill_rate=95, pay_rate=67, positions=2, duration_months=6, start_date="2027-01-05")
    r = await _decide(api, world.am, tm, 1, "won", start_date="2027-01-12")
    assert r.status_code == 200, r.text
    seat = next(p for p in r.json()["positions"] if p["seq"] == 1)
    assert seat["start_date"] == "2027-01-12"
    assert seat["end_date"] == "2027-07-12"  # start + the role's 6 months
    # Omitted: the role's own start date.
    r2 = await _decide(api, world.am, r.json(), 2, "won")
    seat2 = next(p for p in r2.json()["positions"] if p["seq"] == 2)
    assert seat2["start_date"] == "2027-01-05" and seat2["end_date"] == "2027-07-05"

    ft = await _req(api, world, staffing_type="full_time", salary=120000, fee_pct=20, positions=1)
    refused = await _decide(api, world.am, ft, 1, "won", start_date="2027-01-04", end_date="2027-06-01")
    assert refused.status_code == 422 and refused.json()["error"]["details"]["field"] == "end_date"
    ok = await _decide(api, world.am, ft, 1, "won", start_date="2027-01-04")
    seat = ok.json()["positions"][0]
    assert seat["start_date"] == "2027-01-04" and seat["end_date"] is None


@pytest.mark.asyncio
async def test_an_end_before_the_start_is_refused(api, world) -> None:  # noqa: F811
    tm = await _req(api, world, bill_rate=95, pay_rate=67, positions=1)
    r = await _decide(api, world.am, tm, 1, "won", start_date="2027-02-01", end_date="2027-01-01")
    assert r.status_code == 422 and r.json()["error"]["details"]["field"] == "end_date"


@pytest.mark.asyncio
async def test_lost_takes_a_countable_reason_and_reopen_clears_it(api, world) -> None:  # noqa: F811
    req = await _req(api, world, bill_rate=95, pay_rate=67, positions=3)
    none = await _decide(api, world.am, req, 1, "lost")
    assert none.status_code == 422 and none.json()["error"]["details"]["field"] == "loss_reason"
    bad = await _decide(api, world.am, req, 1, "lost", loss_reason="price")
    assert bad.status_code == 422
    r = await _decide(api, world.am, req, 1, "lost", loss_reason="rate", reason="Capped at $85/hr")
    seat = next(p for p in r.json()["positions"] if p["seq"] == 1)
    assert seat["loss_reason"] == "rate" and seat["loss_reason_label"] == "Rate"
    assert seat["outcome_reason"] == "Capped at $85/hr"
    # A note alone still works, and files as "other".
    r2 = await _decide(api, world.am, r.json(), 2, "lost", reason="Filled internally")
    assert next(p for p in r2.json()["positions"] if p["seq"] == 2)["loss_reason"] == "other"
    # Reopen (the Staffing Head) clears it.
    pos = next(p for p in r2.json()["positions"] if p["seq"] == 1)
    re = await api.post(
        f"{REQS}/{req['id']}/positions/{pos['id']}/reopen", headers=_h(world.head), json={"reason": "Client came back"}
    )
    assert next(p for p in re.json()["positions"] if p["seq"] == 1)["loss_reason"] is None


@pytest.mark.asyncio
async def test_closing_early_files_the_seats_with_the_given_reason(api, world) -> None:  # noqa: F811
    req = await _req(api, world, bill_rate=95, pay_rate=67, positions=2)
    r = await api.post(
        f"{REQS}/{req['id']}/close", headers=_h(world.am), json={"reason": "Project paused", "loss_reason": "client_hold"}
    )
    assert r.status_code == 200, r.text
    assert {p["loss_reason"] for p in r.json()["positions"]} == {"client_hold"}


# ---------------------------------------------------------------- submittals & interviews


@pytest.mark.asyncio
async def test_a_position_moves_through_sourcing_submitted_interview_offer(api, session, world) -> None:  # noqa: F811
    """2026-12-10: the role-level "Move to" button is gone - each POSITION is
    moved with Update status (Sourcing / Submitted / Interview / Offer), and the
    role's stage follows them, back as well as forward. An Offer ends the
    feedback stall."""
    req = await _req(api, world, bill_rate=95, pay_rate=67, positions=2)
    pos = [p for p in req["positions"]]

    async def step(kind, p, on=TODAY):
        r = await _event(api, world.am, req, kind=kind, on=on, candidates=1, position_id=p["id"])
        assert r.status_code == 201, r.text
        return r.json()

    out = await step("sourcing", pos[0], on=TODAY - timedelta(days=12))
    assert out["roles"][0]["stage"] == "sourcing"
    seat = next(p for p in out["positions"] if p["id"] == pos[0]["id"])
    assert seat["progress"]["kind"] == "sourcing" and seat["progress"]["label"] == "Sourcing"
    out = await step("interview_completed", pos[0], on=TODAY - timedelta(days=9))
    seat = next(p for p in out["positions"] if p["id"] == pos[0]["id"])
    assert seat["progress"]["label"] == "Interview"  # one step, no round
    assert out["roles"][0]["stage"] == "interviewing"
    # Interviewed 9 days ago, nothing decided: a feedback stall...
    att = (await api.get(f"{ST}/ramp/attention", headers=_h(world.head))).json()["items"]
    stalls = {i["role_id"] for i in att if i["kind"] == "feedback_stall"}
    assert out["roles"][0]["id"] in stalls
    # ...until the client makes an offer: the role is on Offer and not stalled.
    out = await step("offer", pos[0], on=TODAY - timedelta(days=2))
    assert out["roles"][0]["stage"] == "offer"
    att = (await api.get(f"{ST}/ramp/attention", headers=_h(world.head))).json()["items"]
    assert out["roles"][0]["id"] not in {i["role_id"] for i in att if i["kind"] == "feedback_stall"}
    # The role shows where its open positions ARE, back as well as forward:
    # position 2 submitted, position 1 put back from Offer to Interview ->
    # the role is at Interviewing, not left at Offer with nobody there.
    await step("submittal", pos[1], on=TODAY - timedelta(days=1))
    out = await step("interview_completed", pos[0], on=TODAY - timedelta(days=1))
    assert out["roles"][0]["stage"] == "interviewing"
    # Both back at Sourcing / Submitted -> the role follows them down.
    out = await step("sourcing", pos[0])
    assert out["roles"][0]["stage"] == "submitted"
    # Removing a step re-reads where the positions are.
    last = next(e for e in out["role_events"] if e["position_id"] == pos[1]["id"] and e["kind"] == "submittal")
    d = await api.delete(f"{REQS}/{req['id']}/events/{last['id']}", headers=_h(world.am))
    assert d.status_code == 200, d.text
    assert d.json()["roles"][0]["stage"] == "sourcing"
    # Sourcing and Offer belong to one position: refused for the whole role.
    bad = await _event(api, world.am, req, kind="offer", candidates=1)
    assert bad.status_code == 422 and bad.json()["error"]["details"]["field"] == "position_id"


@pytest.mark.asyncio
async def test_a_positions_interview_names_scheduled_or_completed_and_the_round(api, world) -> None:  # noqa: F811
    """2026-12-10 (0117): Interview on a position is first / second / THIRD
    round, scheduled or completed; a scheduled one may be dated ahead."""
    req = await _req(api, world, bill_rate=95, pay_rate=67, positions=1)
    pos = req["positions"][0]
    r = await _event(api, world.am, req, kind="interview_scheduled", on=TODAY + timedelta(days=3),
                     candidates=1, interview_round="third", position_id=pos["id"])
    assert r.status_code == 201, r.text
    seat = r.json()["positions"][0]
    assert seat["progress"]["label"] == "Third round interview scheduled"
    assert r.json()["roles"][0]["stage"] == "interviewing"
    ev = next(e for e in r.json()["role_events"] if e["position_id"] == pos["id"])
    assert ev["created_at"]  # the history line's timestamp
    bad = await _event(api, world.am, req, kind="interview_completed", candidates=1,
                       interview_round="fourth", position_id=pos["id"])
    assert bad.status_code == 422 and bad.json()["error"]["details"]["field"] == "interview_round"


@pytest.mark.asyncio
async def test_submittals_and_interviews_are_counted_and_move_the_stage(api, world) -> None:  # noqa: F811
    req = await _req(api, world, bill_rate=95, pay_rate=67, positions=2)
    r = await _event(api, world.am, req, kind="submittal", on=TODAY - timedelta(days=3), candidates=3)
    assert r.status_code == 201, r.text
    role = r.json()["roles"][0]
    assert role["stage"] == "submitted"
    assert role["events"]["submittals"] == 3
    r = await _event(api, world.am, r.json(), kind="interview_completed", on=TODAY - timedelta(days=1), candidates=2, interview_round="final")
    role = r.json()["roles"][0]
    assert role["stage"] == "interviewing"
    assert role["events"]["interviews"] == 1
    assert role["events"]["last_interview_on"] == (TODAY - timedelta(days=1)).isoformat()
    assert role["profit_per_week"] == 1120
    kinds = [e["kind"] for e in r.json()["role_events"]]
    assert kinds == ["interview_completed", "submittal"]
    # The Activity panel tells the story too.
    tl = await api.get(f"{ST}/timeline?kind=requirement&id={req['id']}", headers=_h(world.am))
    assert any("Submittals sent" in (i.get("title") or "") for i in tl.json()), tl.text[:400]


@pytest.mark.asyncio
async def test_the_stage_never_moves_backwards(api, world) -> None:  # noqa: F811
    req = await _req(api, world, bill_rate=95, pay_rate=67, positions=1)
    s = await api.post(f"{REQS}/{req['id']}/stage", headers=_h(world.am), json={"stage": "offer"})
    assert s.status_code == 200, s.text
    r = await _event(api, world.am, s.json(), kind="submittal")
    assert r.json()["roles"][0]["stage"] == "offer"


@pytest.mark.asyncio
async def test_bad_events_are_refused_on_their_field(api, world) -> None:  # noqa: F811
    req = await _req(api, world, positions=1)
    future = await _event(api, world.am, req, kind="interview_completed", on=TODAY + timedelta(days=2))
    assert future.status_code == 422 and future.json()["error"]["details"]["field"] == "occurred_on"
    # A SCHEDULED interview may be in the future.
    ok = await _event(api, world.am, req, kind="interview_scheduled", on=TODAY + timedelta(days=2))
    assert ok.status_code == 201, ok.text
    assert (await _event(api, world.am, req, kind="hired")).status_code == 422
    assert (await _event(api, world.am, req, candidates=0)).status_code == 422


@pytest.mark.asyncio
async def test_a_recruiter_on_the_role_may_log_one_off_it_may_not(api, world) -> None:  # noqa: F811
    req = await _req(api, world, positions=1)
    # Control: unassigned, the recruiter cannot even see the requirement.
    assert (await _event(api, world.recruiter, req)).status_code == 404
    a = await api.put(
        f"{REQS}/{req['id']}/roles/{req['roles'][0]['id']}/assignees",
        headers=_h(world.am),
        json={"user_ids": [str(world.recruiter.id)]},
    )
    assert a.status_code == 200, a.text
    r = await _event(api, world.recruiter, req, candidates=4)
    assert r.status_code == 201, r.text
    # The handoff date is the day the first recruiter was put on the role.
    assert r.json()["roles"][0]["handoff_on"] == TODAY.isoformat()


@pytest.mark.asyncio
async def test_an_entry_can_be_removed_and_the_audit_keeps_it(api, session, world) -> None:  # noqa: F811
    req = await _req(api, world, positions=1)
    r = await _event(api, world.am, req, candidates=2)
    ev = r.json()["role_events"][0]
    d = await api.delete(f"{REQS}/{req['id']}/events/{ev['id']}", headers=_h(world.am))
    assert d.status_code == 200, d.text
    assert d.json()["role_events"] == []
    rows = (
        await session.execute(
            select(AuditLog).where(AuditLog.action == "staffing.role_event_removed").where(AuditLog.entity_id == uuid.UUID(req["id"]))
        )
    ).scalars().all()
    assert rows and rows[0].context["candidates"] == 2


# ---------------------------------------------------------------- leads


@pytest.mark.asyncio
async def test_the_lead_market_tag_and_filter_agree(api, session, world) -> None:  # noqa: F811
    horizon = await _non_msa_account(session, world)
    msa = await _lead(api, world)
    new = await _lead(api, world, account_id=str(horizon.id), hiring_manager_contact_id=None)
    rows = (await api.get(f"{ST}/leads?page_size=200", headers=_h(world.head))).json()["items"]
    by_id = {r["id"]: r for r in rows}
    assert by_id[msa["id"]]["market"] == "existing_msa"
    assert by_id[new["id"]]["market"] == "net_new" and by_id[new["id"]]["market_label"] == "Net-new"
    nn = (await api.get(f"{ST}/leads?page_size=200&market=net_new", headers=_h(world.head))).json()["items"]
    ids = {r["id"] for r in nn}
    assert new["id"] in ids and msa["id"] not in ids
    em = (await api.get(f"{ST}/leads?page_size=200&market=existing_msa", headers=_h(world.head))).json()["items"]
    assert msa["id"] in {r["id"] for r in em}


@pytest.mark.asyncio
async def test_an_msa_signed_later_retags_the_lead(api, session, world) -> None:  # noqa: F811
    horizon = await _non_msa_account(session, world)
    lead = await _lead(api, world, account_id=str(horizon.id), hiring_manager_contact_id=None)
    await session.execute(update(Account).where(Account.id == horizon.id).values(agreement_status="msa_active"))
    await session.flush()
    rows = (await api.get(f"{ST}/leads?page_size=200", headers=_h(world.head))).json()["items"]
    assert next(r for r in rows if r["id"] == lead["id"])["market"] == "existing_msa"


# ---------------------------------------------------------------- users


@pytest.mark.asyncio
async def test_hire_date_and_reports_to_set_clear_and_refuse_a_loop(api, world) -> None:  # noqa: F811
    url = f"/api/v1/users/{world.am.id}"
    r = await api.patch(url, headers=_h(world.admin), json={"hire_date": "2026-08-15", "reports_to_user_id": str(world.head.id)})
    assert r.status_code == 200, r.text
    assert r.json()["hire_date"] == "2026-08-15" and r.json()["reports_to_user_id"] == str(world.head.id)
    # A loop: the head cannot report to someone who reports to them.
    loop = await api.patch(f"/api/v1/users/{world.head.id}", headers=_h(world.admin), json={"reports_to_user_id": str(world.am.id)})
    assert loop.status_code == 422 and loop.json()["error"]["details"]["code"] == "reports_to_loop"
    me = await api.patch(url, headers=_h(world.admin), json={"reports_to_user_id": str(world.am.id)})
    assert me.status_code == 422
    # Leaving a field out leaves it alone; an explicit null clears it.
    keep = await api.patch(url, headers=_h(world.admin), json={"job_title": "Account Executive"})
    assert keep.json()["hire_date"] == "2026-08-15"
    cleared = await api.patch(url, headers=_h(world.admin), json={"hire_date": None})
    assert cleared.json()["hire_date"] is None
    assert cleared.json()["reports_to_user_id"] == str(world.head.id)


# ---------------------------------------------------------------- benchmarks


@pytest.mark.asyncio
async def test_benchmarks_default_and_only_the_head_may_change_them(api, session, world) -> None:  # noqa: F811
    r = await api.get(f"{ST}/benchmarks", headers=_h(world.am))
    assert r.status_code == 200 and r.json()["is_default"] is True and r.json()["can_edit"] is False
    cfg = r.json()["config"]
    cfg["win_pct"]["offer"] = 80
    refused = await api.put(f"{ST}/benchmarks", headers=_h(world.am), json={"config": cfg})
    assert refused.status_code == 403
    ok = await api.put(f"{ST}/benchmarks", headers=_h(world.head), json={"config": cfg})
    assert ok.status_code == 200, ok.text
    assert ok.json()["config"]["win_pct"]["offer"] == 80 and ok.json()["is_default"] is False
    bad = await api.put(f"{ST}/benchmarks", headers=_h(world.head), json={"config": {"win_pct": {"offer": 140}}})
    assert bad.status_code == 422 and bad.json()["error"]["details"]["field"] == "win_pct.offer"
    audit = (
        await session.execute(select(AuditLog).where(AuditLog.action == "staffing.benchmarks_changed").where(AuditLog.org_id == world.org_a.id))
    ).scalars().all()
    assert audit and audit[-1].context["previous"]["win_pct"]["offer"] == 90


# ---------------------------------------------------------------- scorecard


@pytest.mark.asyncio
async def test_the_scorecard_counts_and_explains(api, session, world) -> None:  # noqa: F811
    await _hire(session, world.am, 112, reports_to=world.head)
    horizon = await _non_msa_account(session, world)
    assert (await _meeting(api, world.am, horizon.id, source="net_new_lead_list")).status_code == 201
    assert (await _meeting(api, world.am, world.st_account.id, source="msa_check_in")).status_code == 201
    tm = await _req(api, world, bill_rate=95, pay_rate=67, positions=2)
    tm = (await _event(api, world.am, tm, kind="interview_completed", on=TODAY - timedelta(days=12))).json()
    won = await _decide(api, world.am, tm, 1, "won", start_date=(TODAY - timedelta(days=5)).isoformat())
    assert won.status_code == 200, won.text
    ft = await _req(api, world, staffing_type="full_time", salary=120000, fee_pct=20, positions=1)
    assert (await _decide(api, world.am, ft, 1, "won", start_date=TODAY.isoformat())).status_code == 200

    r = await api.get(f"{ST}/ramp/scorecard?period=qtd", headers=_h(world.head))
    assert r.status_code == 200, r.text
    row = next(x for x in r.json()["rows"] if x["user_id"] == str(world.am.id))
    assert row["tenure_days"] == 112 and row["cohort"] == "days_91_180"
    assert row["meetings"] == 2 and row["net_new_meetings"] == 1
    assert row["interviews"] == 1 and row["days_since_interview"] == 12
    assert row["deals_won"] == 2 and row["days_since_deal"] == 0
    # Week / MTD / QTD side by side, like the client's table.
    assert row["counts"]["meetings"]["qtd"] == 2 and row["counts"]["net_new_meetings"]["qtd"] == 1
    assert row["counts"]["deals_won"]["qtd"] == 2
    assert row["counts"]["meetings"]["week"] <= row["counts"]["meetings"]["mtd"] <= row["counts"]["meetings"]["qtd"]
    rep = r.json()["reporting"]
    assert rep["quarter_label"].startswith("Q") and rep["week_start"] <= rep["today"] <= rep["week_end"]
    assert row["weekly_gp_run_rate"] == 1120  # one T&M seat working
    assert row["hiring_fees_qtd"] == 24000  # never added into weekly GP
    assert row["status"] == "behind"
    codes = {m["code"] for m in row["misses"]}
    assert {"net_new_meetings", "flag_interview"} <= codes
    # "My team" — the head is this AE's manager.
    mine = (await api.get(f"{ST}/ramp/scorecard?team=mine", headers=_h(world.head))).json()
    assert str(world.am.id) in {x["user_id"] for x in mine["rows"]}


@pytest.mark.asyncio
async def test_an_ae_sees_only_their_own_row_and_a_recruiter_none(api, session, world) -> None:  # noqa: F811
    other = await _other_ae(session, world)
    head = (await api.get(f"{ST}/ramp/scorecard", headers=_h(world.head))).json()
    assert {str(world.am.id), str(other.id)} <= {x["user_id"] for x in head["rows"]}  # control
    mine = (await api.get(f"{ST}/ramp/scorecard", headers=_h(world.am))).json()
    assert [x["user_id"] for x in mine["rows"]] == [str(world.am.id)]
    assert mine["can_see_team"] is False
    for path in ("ramp/scorecard", "ramp/pipeline", "ramp/attention"):
        r = await api.get(f"{ST}/{path}", headers=_h(world.recruiter))
        assert r.status_code == 403, path


async def _other_ae(session, world):  # noqa: F811
    from src.core import tenant_state
    from src.models.user import User, UserRole

    u = User(
        org_id=world.org_a.id,
        email=f"ae2-{uuid.uuid4().hex[:6]}@example.com",
        first_name="Jordan",
        last_name="Vance",
        role=UserRole.ACCOUNT_MANAGER,
        region_id=world.region_a1.id,
        division="staffing",
        approval_status="approved",
        hire_date=TODAY - timedelta(days=38),
    )
    session.add(u)
    await session.flush()
    await tenant_state.clear_user_access_policy(u.id)
    return u


# ---------------------------------------------------------------- pipeline


@pytest.mark.asyncio
async def test_the_pipeline_rows_weight_each_kind_of_money_apart(api, world) -> None:  # noqa: F811
    await _lead(api, world, estimated_positions=3, est_bill_rate=90, est_pay_rate=62)
    await _lead(api, world, staffing_type="full_time", estimated_positions=1, est_salary=120000, est_fee_pct=20)
    released = await _req(api, world, bill_rate=95, pay_rate=67, positions=2)
    iv = await _req(api, world, bill_rate=95, pay_rate=67, positions=1)
    await _event(api, world.am, iv, kind="interview_completed", on=TODAY)
    sow = await _req(api, world, staffing_type="sow_package", project_value=200000, project_cost=160000, positions=1, duration_months=8)
    assert released and sow

    r = await api.get(f"{ST}/ramp/pipeline", headers=_h(world.head))
    assert r.status_code == 200, r.text
    rows = {x["key"]: x for x in r.json()["rows"]}
    leads = rows["leads"]
    assert leads["win_pct"] == 10
    assert leads["seats"] >= 4
    assert leads["weekly_gp"] >= 3360  # 3 × ($90 − $62) × 40
    assert leads["hiring_fees"] >= 24000
    rel = rows["released"]
    assert rel["weekly_gp"] >= 2240 and rel["sow_profit"] >= 40000
    assert rel["weighted_sow_profit"] == round(rel["sow_profit"] * 0.5, 2)
    ivs = rows["interviews"]
    assert ivs["seats"] >= 1 and ivs["weighted_weekly_gp"] == round(ivs["weekly_gp"] * 0.75, 2)
    total = r.json()["total"]
    assert total["weighted_weekly_gp"] == round(sum(x["weighted_weekly_gp"] for x in r.json()["rows"]), 2)
    # Each row says which stages it covers — what its Positions link opens —
    # and the requirements list filters on exactly those (the drill).
    assert rows["released"]["stages"] == ["open", "sourcing"] and rows["leads"]["stages"] == []
    drill = (await api.get(f"{REQS}?page_size=200&stage=submitted,interviewing", headers=_h(world.head))).json()
    ids = {x["id"] for x in drill["items"]}
    assert iv["id"] in ids and released["id"] not in ids
    bad = await api.get(f"{REQS}?stage=closed", headers=_h(world.head))
    assert bad.status_code == 422
    # A type filter narrows every row.
    ft = (await api.get(f"{ST}/ramp/pipeline?staffing_type=full_time", headers=_h(world.head))).json()
    assert all(x["weekly_gp"] == 0 for x in ft["rows"])


@pytest.mark.asyncio
async def test_a_funnel_bar_opens_the_roles_that_add_up_to_it(api, world) -> None:  # noqa: F811
    """2026-12-09: an opportunity bar counts open positions IN ROLES at that
    stage, so its drill lists those roles - one row each, with that role's
    open seats - and the rows add up to the bar. Opening whole opportunities
    showed another role's stage and seats and never matched."""
    two = await _req(
        api, world, title="Platform team",
        roles=[
            {"title": "Backend Engineer", "staffing_type": "tm_consulting", "positions": 2, "bill_rate": 95, "pay_rate": 67},
            {"title": "QA Engineer", "staffing_type": "tm_consulting", "positions": 3, "bill_rate": 80, "pay_rate": 60},
        ],
    )
    # QA moves to Interviewing; Backend stays at Open.
    assert (await _event(api, world.am, two, kind="interview_completed", role=1)).status_code in (200, 201)

    pipe = {r["key"]: r for r in (await api.get(f"{ST}/ramp/pipeline", headers=_h(world.head))).json()["rows"]}
    for stage in ("released", "interviews", "offer"):
        d = (await api.get(f"{ST}/ramp/pipeline/roles?stage={stage}&page_size=200", headers=_h(world.head))).json()
        assert d["totals"]["open_positions"] == pipe[stage]["seats"], stage
        assert sum(i["open_positions"] for i in d["items"]) == pipe[stage]["seats"], stage
        assert d["totals"]["projected_weekly_gp"] == pipe[stage]["weighted_weekly_gp"], stage
        assert d["totals"]["roles"] == d["total"] == len(d["items"])

    rel = (await api.get(f"{ST}/ramp/pipeline/roles?stage=released&page_size=200", headers=_h(world.head))).json()
    ivs = (await api.get(f"{ST}/ramp/pipeline/roles?stage=interviews&page_size=200", headers=_h(world.head))).json()
    mine = lambda d: {i["role_title"]: i for i in d["items"] if i["requirement_id"] == two["id"]}  # noqa: E731
    # The same opportunity is in both bars - each time with only ITS role's seats.
    assert set(mine(rel)) == {"Backend Engineer"} and mine(rel)["Backend Engineer"]["open_positions"] == 2
    assert set(mine(ivs)) == {"QA Engineer"} and mine(ivs)["QA Engineer"]["open_positions"] == 3
    assert mine(rel)["Backend Engineer"]["weekly_gp"] == 2240  # 2 x ($95 - $67) x 40

    # Paged on the server; an Account Executive's drill is their own.
    p1 = (await api.get(f"{ST}/ramp/pipeline/roles?stage=released&page_size=1", headers=_h(world.head))).json()
    assert len(p1["items"]) == 1 and p1["total"] == rel["total"]
    own = (await api.get(f"{ST}/ramp/pipeline/roles?stage=released", headers=_h(world.am))).json()
    assert own["scope"] == "self" and all(i["owner_user_id"] == str(world.am.id) for i in own["items"])
    bad = await api.get(f"{ST}/ramp/pipeline/roles?stage=leads", headers=_h(world.head))
    assert bad.status_code == 422


@pytest.mark.asyncio
async def test_the_pipeline_measures_won_plus_projected_against_each_target(api, world) -> None:  # noqa: F811
    """2026-12-09 demo, point 5: target cards per kind of money, this week or
    this quarter. Won = seats decided won in the period; projected = the same
    weighted total the table shows; a target is never added across kinds."""
    tm = await _req(api, world, bill_rate=95, pay_rate=67, positions=2)
    ft = await _req(api, world, staffing_type="full_time", salary=100000, fee_pct=20, positions=1)
    assert (await _decide(api, world.am, tm, 1, "won")).status_code == 200  # $1,120/wk
    assert (await _decide(api, world.am, ft, 1, "won")).status_code == 200  # $20,000 fee

    # No target set: the card still says won + projected, with no gap and no %.
    r = (await api.get(f"{ST}/ramp/pipeline", headers=_h(world.head))).json()
    cards = {c["key"]: c for c in r["targets"]}
    assert r["period"] == "week" and cards["weekly_gp"]["target_set"] is False
    assert cards["weekly_gp"]["gap"] is None and cards["weekly_gp"]["pct"] is None
    assert cards["weekly_gp"]["won"] >= 1120 and cards["hiring_fees"]["won"] >= 20000
    assert cards["weekly_gp"]["projected"] == r["total"]["weighted_weekly_gp"]
    assert r["won_seats"] >= 2

    cfg = (await api.get(f"{ST}/benchmarks", headers=_h(world.head))).json()["config"]
    cfg["targets"] = {"weekly_gp_per_week": 1_000_000, "hiring_fees_per_quarter": 13_000, "sow_profit_per_quarter": None}
    assert (await api.put(f"{ST}/benchmarks", headers=_h(world.head), json={"config": cfg})).status_code == 200
    wk = {c["key"]: c for c in (await api.get(f"{ST}/ramp/pipeline", headers=_h(world.head))).json()["targets"]}
    gp = wk["weekly_gp"]
    assert gp["target"] == 1_000_000 and gp["target_set"] is True
    # A week has no close dates to project into: it is measured by won alone.
    assert gp["counts_projected"] is False and gp["covered"] == gp["won"]
    assert gp["gap"] == round(1_000_000 - gp["covered"], 2)
    # A quarterly target restated for one week: 13,000 / 13 = 1,000 — beaten by the $20,000 fee won.
    assert wk["hiring_fees"]["target"] == 1000 and wk["hiring_fees"]["gap"] == 0
    assert wk["sow_profit"]["target_set"] is False

    q = (await api.get(f"{ST}/ramp/pipeline?period=quarter", headers=_h(world.head))).json()
    qc = {c["key"]: c for c in q["targets"]}
    assert q["period"] == "quarter" and qc["weekly_gp"]["target"] == 13_000_000
    assert qc["hiring_fees"]["target"] == 13_000
    assert qc["weekly_gp"]["won"] >= gp["won"]  # the quarter holds the week
    # The quarter counts won + projected.
    assert qc["weekly_gp"]["counts_projected"] is True
    assert qc["weekly_gp"]["covered"] == round(qc["weekly_gp"]["won"] + qc["weekly_gp"]["projected"], 2)

    # An Account Executive's cards are their own pipeline's.
    own = (await api.get(f"{ST}/ramp/pipeline", headers=_h(world.am))).json()
    assert own["scope"] == "self" and {c["key"] for c in own["targets"]} == {"weekly_gp", "hiring_fees", "sow_profit"}

    # 2026-12-11: This month - from the 1st, the targets restated per month
    # (a quarter's 13,000 / 3; a week's 1,000,000 x 13 / 3), measured by won
    # alone like the week, and holding the week's wins.
    m = (await api.get(f"{ST}/ramp/pipeline?period=month", headers=_h(world.head))).json()
    mc = {c["key"]: c for c in m["targets"]}
    assert m["period"] == "month" and m["period_start"] == TODAY.replace(day=1).isoformat()
    assert mc["hiring_fees"]["target"] == round(13_000 / 3, 2)
    assert mc["weekly_gp"]["target"] == round(1_000_000 * 13 / 3, 2)
    assert mc["weekly_gp"]["counts_projected"] is False and mc["weekly_gp"]["covered"] == mc["weekly_gp"]["won"]
    assert qc["weekly_gp"]["won"] >= mc["weekly_gp"]["won"]  # a month sits inside its quarter
    if TODAY.day > TODAY.weekday():  # this week began inside this month
        assert mc["weekly_gp"]["won"] >= gp["won"]
    bad = await api.get(f"{ST}/ramp/pipeline?period=year", headers=_h(world.head))
    assert bad.status_code == 422
    cfg["targets"]["weekly_gp_per_week"] = -5
    neg = await api.put(f"{ST}/benchmarks", headers=_h(world.head), json={"config": cfg})
    assert neg.status_code == 422 and neg.json()["error"]["details"]["field"] == "targets.weekly_gp_per_week"


# ---------------------------------------------------------------- attention queue


@pytest.mark.asyncio
async def test_the_attention_queue_raises_each_rule(api, session, world) -> None:  # noqa: F811
    await _hire(session, world.am, 112)
    aging = await _req(api, world, bill_rate=95, pay_rate=67, positions=1, title="Cloud Security Engineer")
    await session.execute(
        update(RequirementRole)
        .where(RequirementRole.id == uuid.UUID(aging["roles"][0]["id"]))
        .values(created_at=datetime.now(UTC) - timedelta(days=11))
    )
    await session.flush()
    stall = await _req(api, world, staffing_type="full_time", salary=90000, fee_pct=20, positions=1, title="QA Lead")
    await _event(api, world.am, stall, kind="interview_completed", on=TODAY - timedelta(days=6))
    roll = await _req(api, world, bill_rate=95, pay_rate=67, positions=1, title="Data Engineer")
    rr = await _decide(
        api, world.am, roll, 1, "won",
        start_date=(TODAY - timedelta(days=60)).isoformat(), end_date=(TODAY + timedelta(days=10)).isoformat(),
    )
    assert rr.status_code == 200, rr.text

    r = await api.get(f"{ST}/ramp/attention", headers=_h(world.head))
    assert r.status_code == 200, r.text
    items = r.json()["items"]
    kinds = {(i["kind"], i.get("role_title")) for i in items}
    assert ("role_aging", "Cloud Security Engineer") in kinds
    assert ("feedback_stall", "QA Lead") in kinds
    assert ("rolloff", "Data Engineer") in kinds
    # Manny (2026-12-11): the industry's words, and upcoming ends lead.
    labels = {i["kind"]: i["label"] for i in items}
    assert labels["role_aging"] == "Req aging" and labels["feedback_stall"] == "Interview feedback"
    assert labels["rolloff"].startswith("Upcoming end")
    rank = {"rolloff": 0, "role_aging": 1, "feedback_stall": 2}
    assert [rank[i["kind"]] for i in items] == sorted(rank[i["kind"]] for i in items)
    st = next(i for i in items if i["kind"] == "feedback_stall" and i["role_title"] == "QA Lead")
    assert st["money"] == {"amount": 18000.0, "unit": "fee"} and st["days"] == 6
    ro = next(i for i in items if i["kind"] == "rolloff" and i["role_title"] == "Data Engineer")
    assert ro["money"] == {"amount": 1120.0, "unit": "week"} and ro["days"] == 10
    # 2026-12-11: each alert names the positions its link outlines.
    assert ro["position_ids"] == [roll["positions"][0]["id"]]  # the ENDING (won) seat
    assert st["position_ids"] == [stall["positions"][0]["id"]]  # the open seat of the stalled role
    ag = next(i for i in items if i["kind"] == "role_aging" and i["role_title"] == "Cloud Security Engineer")
    assert ag["position_ids"] == [aging["positions"][0]["id"]]  # every open seat of the aging role
    # 2026-12-14: an AE quiet for 112 days raises nothing here - the queue is
    # about opportunities; the scorecard shows the AE's activity.
    assert not [i for i in items if i["kind"] == "ae_quiet"]
    assert all(i["step"] for i in items)

    # Deciding the stalled seat clears the stall.
    stall = (await api.get(f"{REQS}/{stall['id']}", headers=_h(world.am))).json()
    assert (await _decide(api, world.am, stall, 1, "lost", loss_reason="competitor")).status_code == 200
    again = (await api.get(f"{ST}/ramp/attention", headers=_h(world.head))).json()["items"]
    assert ("feedback_stall", "QA Lead") not in {(i["kind"], i.get("role_title")) for i in again}


@pytest.mark.asyncio
async def test_my_team_narrows_the_attention_queue_to_my_reports(api, session, world) -> None:  # noqa: F811
    """2026-12-08 demo: a manager's snapshot can be their own team. "Mine" is
    the people who report to me — the same set the scorecard's My team uses."""
    other = await _other_ae(session, world)  # nobody's report
    await _hire(session, world.am, 112)  # reports to nobody yet
    # One aging req each (an opportunity alert names its owner).
    mine_req = await _req(api, world, bill_rate=95, pay_rate=67, positions=1, title="Team Aging Mine")
    r = await api.post(REQS, headers=_h(world.head), json={
        "account_id": str(world.st_account.id), "hiring_manager_contact_id": str(world.hm.id),
        "title": "Team Aging Theirs", "staffing_type": "tm_consulting", "positions": 1,
        "bill_rate": 95, "pay_rate": 67, "owner_user_id": str(other.id),
    })
    assert r.status_code == 201, r.text
    for req in (mine_req, r.json()):
        await session.execute(
            update(RequirementRole)
            .where(RequirementRole.id == uuid.UUID(req["roles"][0]["id"]))
            .values(created_at=datetime.now(UTC) - timedelta(days=11))
        )
    await session.flush()
    everyone = (await api.get(f"{ST}/ramp/attention", headers=_h(world.head))).json()
    owners = {i["owner_user_id"] for i in everyone["items"]}
    assert {str(world.am.id), str(other.id)} <= owners  # control: both are there
    assert everyone["can_see_team"] is True and everyone["team"] == "all"

    await _hire(session, world.am, 112, reports_to=world.head)
    mine = (await api.get(f"{ST}/ramp/attention?team=mine", headers=_h(world.head))).json()
    assert mine["team"] == "mine"
    owners = {i["owner_user_id"] for i in mine["items"]}
    assert str(world.am.id) in owners and str(other.id) not in owners

    # An Account Executive's queue is their own, whatever they ask for.
    own = (await api.get(f"{ST}/ramp/attention?team=all", headers=_h(world.am))).json()
    assert own["can_see_team"] is False and own["team"] == "self"
    assert {i["owner_user_id"] for i in own["items"]} <= {str(world.am.id)}
    bad = await api.get(f"{ST}/ramp/attention?team=everyone", headers=_h(world.head))
    assert bad.status_code == 422


# ---------------------------------------------------------------- account placements


@pytest.mark.asyncio
async def test_the_account_header_figures(api, world) -> None:  # noqa: F811
    tm = await _req(api, world, bill_rate=95, pay_rate=67, positions=2)
    tm = (await _event(api, world.am, tm, kind="interview_completed", on=TODAY - timedelta(days=2))).json()
    tm = (await _decide(api, world.am, tm, 1, "won", start_date=(TODAY - timedelta(days=30)).isoformat(),
                        end_date=(TODAY + timedelta(days=20)).isoformat())).json()
    await _decide(api, world.am, tm, 2, "won", start_date=(TODAY + timedelta(days=10)).isoformat())
    ft = await _req(api, world, staffing_type="full_time", salary=80000, fee_pct=20, positions=1)
    await _decide(api, world.am, ft, 1, "won", start_date=TODAY.isoformat())
    sow = await _req(api, world, staffing_type="sow_package", project_value=100000, project_cost=75000, positions=1)
    await _decide(api, world.am, sow, 1, "won", start_date=(TODAY - timedelta(days=10)).isoformat(),
                  end_date=(TODAY + timedelta(days=100)).isoformat())

    r = await api.get(f"{ST}/accounts/{world.st_account.id}/placements", headers=_h(world.am))
    assert r.status_code == 200, r.text
    p = r.json()
    assert p["days_since_interview"] == 2
    assert p["days_since_deal"] == 0
    assert p["consultants_working"] == 1  # the second seat starts in 10 days
    assert p["weekly_gp"] == 1120
    assert p["rolloffs"] == 1 and p["rolloff_weekly_gp"] == 1120
    assert p["fulltime_placements_qtd"] == 1 and p["fulltime_fees_qtd"] == 16000
    assert p["sow_running"] == 1 and p["sow_profit_running"] == 25000


@pytest.mark.asyncio
async def test_a_services_user_cannot_reach_any_of_it(api, world) -> None:  # noqa: F811
    for path in ("ramp/scorecard", "ramp/pipeline", "ramp/attention", "benchmarks"):
        r = await api.get(f"{ST}/{path}", headers=_h(world.user_rep_a1))
        assert r.status_code == 403, path


# ---------------------------------------------------------------- per-position status (0114)


@pytest.mark.asyncio
async def test_a_position_shows_its_latest_interview_step(api, world) -> None:  # noqa: F811
    req = await _req(api, world, bill_rate=95, pay_rate=67, positions=2)
    pos = {p["seq"]: p["id"] for p in req["positions"]}
    r = await _event(api, world.am, req, kind="interview_completed", on=TODAY - timedelta(days=3),
                     candidates=1, interview_round="first", position_id=pos[1])
    assert r.status_code == 201, r.text
    seat = {p["seq"]: p for p in r.json()["positions"]}
    assert seat[1]["progress"]["label"] == "First round interview completed"
    assert seat[2]["progress"] is None  # nothing logged on position 2
    # The second round replaces it as the LATEST step; the first stays in history.
    r = await _event(api, world.am, r.json(), kind="interview_completed", on=TODAY,
                     candidates=1, interview_round="second", position_id=pos[1])
    seat = {p["seq"]: p for p in r.json()["positions"]}
    assert seat[1]["progress"]["label"] == "Second round interview completed"
    mine = [e for e in r.json()["role_events"] if e["position_id"] == pos[1]]
    assert [e["progress_label"] for e in mine] == [
        "Second round interview completed",
        "First round interview completed",
    ]


@pytest.mark.asyncio
async def test_a_decided_or_foreign_position_is_refused(api, world) -> None:  # noqa: F811
    req = await _req(api, world, bill_rate=95, pay_rate=67, positions=2)
    other = await _req(api, world, bill_rate=95, pay_rate=67, positions=1)
    won = await _decide(api, world.am, req, 1, "won")
    seat1 = next(p for p in won.json()["positions"] if p["seq"] == 1)
    r = await _event(api, world.am, won.json(), kind="interview_completed", position_id=seat1["id"])
    assert r.status_code == 409 and r.json()["error"]["details"]["field"] == "position_id"
    foreign = await _event(api, world.am, req, kind="submittal", position_id=other["positions"][0]["id"])
    assert foreign.status_code == 404
    # A submittal for the whole role still needs no position.
    assert (await _event(api, world.am, req, kind="submittal")).status_code == 201


# ------------------------------------------------- Today's top cards by period


@pytest.mark.asyncio
async def test_top_cards_follow_the_period_and_open_the_same_rows(api, session, world) -> None:  # noqa: F811
    """Manny's review (2026-12-11): Today shows meetings held and how many were
    NET-NEW (the scorecard's rule), and what is NEW in leads and opportunities -
    all for the page's Period dropdown (item 3). The Head of Operations counts
    the whole team's meetings, an Account Executive their own, a recruiter gets
    no cards. A Meetings card opens /activities with the same filters, and the
    list's total IS the card's number."""
    other = await _other_ae(session, world)
    horizon = await _non_msa_account(session, world)
    just_now = datetime.now(UTC) - timedelta(minutes=1)

    async def cards(user, period="month"):
        r = await api.get(f"{ST}/dashboard?period={period}", headers=_h(user))
        assert r.status_code == 200, r.text
        return r.json()["cards"]

    base_head, base_am = await cards(world.head), await cards(world.am)
    base_all = await cards(world.head, "all")

    mine = await _meeting(api, world.am, horizon.id, source=None, when=just_now)  # no MSA -> net-new
    assert mine.status_code == 201, mine.text
    assert mine.json()["meeting_source"] == "net_new_lead_list"
    later = await _meeting(api, world.am, horizon.id, source=None, when=datetime.now(UTC) + timedelta(days=2))
    old = await _meeting(api, world.am, horizon.id, source=None, when=datetime.now(UTC) - timedelta(days=400))
    check_in = await _meeting(api, world.head, horizon.id, source="msa_check_in", when=just_now)  # manager override
    theirs = await _meeting(api, other, horizon.id, source=None, when=just_now)
    svc = await _meeting(api, world.user_rep_a1, world.account_a1.id, source=None, when=just_now)
    for r in (later, old, check_in, theirs, svc):
        assert r.status_code == 201, r.text
    await _lead(api, world)
    await _req(api, world)

    head, am = await cards(world.head), await cards(world.am)
    # The team this month: the AE's, the head's check-in and the second AE's -
    # never the planned one, the one from last year, or a Services meeting.
    assert head["meetings_scope"] == "team"
    assert head["meetings"] - base_head["meetings"] == 3
    assert head["new_meetings"] - base_head["new_meetings"] == 2  # the check-in is not new
    # What is NEW this month, beside what is open now.
    assert head["new_leads"] - base_head["new_leads"] == 1
    assert head["new_requirements"] - base_head["new_requirements"] == 1
    # All time counts the old meeting too, and "new" has no meaning there.
    every = await cards(world.head, "all")
    assert every["meetings"] - base_all["meetings"] == 4
    assert every["new_leads"] is None and every["new_requirements"] is None
    # An Account Executive: their own meetings only.
    assert am["meetings_scope"] == "mine"
    assert am["meetings"] - base_am["meetings"] == 1
    assert am["new_meetings"] - base_am["new_meetings"] == 1
    # A recruiter gets no cards at all.
    rec = (await api.get(f"{ST}/dashboard?period=month", headers=_h(world.recruiter))).json()
    assert rec["cards"] is None

    # The card opens the list whose total is the card's number - every period.
    async def listed(user, **params):
        q = "&".join(f"{k}={v}" for k, v in {"activity_type": "meeting", "limit": 200, **params}.items())
        r = await api.get(f"/api/v1/activities?{q}", headers=_h(user))
        assert r.status_code == 200, r.text
        return r.json()

    for period in ("week", "month", "quarter", "year", "all"):
        c = await cards(world.head, period)
        assert (await listed(world.head, period=period))["total"] == c["meetings"], period
        assert (await listed(world.head, period=period, meeting_source="net_new_lead_list"))["total"] == c["new_meetings"], period
        own = await cards(world.am, period)
        assert (await listed(world.am, period=period, mine="true"))["total"] == own["meetings"], period

    month = await listed(world.head, period="month")
    ids = {i["id"] for i in month["items"]}
    assert {mine.json()["id"], check_in.json()["id"], theirs.json()["id"]} <= ids
    assert not {later.json()["id"], old.json()["id"], svc.json()["id"]} & ids
    own = await listed(world.am, period="month", mine="true")
    assert theirs.json()["id"] not in {i["id"] for i in own["items"]}

    assert (await api.get("/api/v1/activities?period=decade", headers=_h(world.head))).status_code == 422


# ---------------------------------------------------------------- Starts leaders


@pytest.mark.asyncio
async def test_starts_leaders_count_won_positions_by_start_date(api, session, world) -> None:  # noqa: F811
    """Manny (2026-12-11): "starts leaders - who's making the most starts",
    Full-Time too; SOW included at the org's choice (2026-12-14). A start is a
    WON position whose start date has ARRIVED inside the period; the board
    carries the type mix. It replaced "Top by leads closed won"."""

    async def board(period="month"):
        d = (await api.get(f"{ST}/dashboard?period={period}", headers=_h(world.head))).json()
        assert "top_leads_converted" not in d
        row = next((r for r in d["top_starts"] if r["user_id"] == str(world.am.id)), None)
        return (row or {}).get("count", 0), {m["label"]: m["count"] for m in (row or {}).get("mix", [])}

    base_month, base_mix = await board()
    base_all, _ = await board("all")

    tm = await _req(api, world, bill_rate=95, pay_rate=67, positions=3)
    ft = await _req(api, world, staffing_type="full_time", salary=90000, fee_pct=20, positions=1)
    sow = await _req(api, world, staffing_type="sow_package", project_value=100000, project_cost=75000, positions=1)
    ok = [
        await _decide(api, world.am, tm, 1, "won", start_date=TODAY.isoformat()),                                  # started today
        await _decide(api, world.am, tm, 2, "won", start_date=(TODAY + timedelta(days=7)).isoformat()),            # not yet
        await _decide(api, world.am, tm, 3, "won", start_date=(TODAY - timedelta(days=400)).isoformat()),          # long ago
        await _decide(api, world.am, ft, 1, "won", start_date=TODAY.isoformat()),
        await _decide(api, world.am, sow, 1, "won", start_date=TODAY.isoformat(),
                      end_date=(TODAY + timedelta(days=90)).isoformat()),
    ]
    for r in ok:
        assert r.status_code == 200, r.text

    month, mix = await board()
    assert month - base_month == 3  # today's T&M, Full-Time and SOW - not next week's, not last year's
    assert mix.get("T&M", 0) - base_mix.get("T&M", 0) == 1
    assert mix.get("Full-Time", 0) - base_mix.get("Full-Time", 0) == 1
    assert mix.get("SOW", 0) - base_mix.get("SOW", 0) == 1
    every, _ = await board("all")
    assert every - base_all == 4  # all time adds last year's start; next week's still waits


# ---------------------------------------------------------------- Open reqs by account


@pytest.mark.asyncio
async def test_open_reqs_by_account_counts_roles_not_seats(api, session, world) -> None:  # noqa: F811
    """Manny (2026-12-11): "Open recs by account". A req is a job opening =
    a ROLE with an open position - a 3-seat role is ONE req. Positions stay
    beside it; the reqs' types ride under the account; a filled role is not
    open."""

    async def row():
        d = (await api.get(f"{ST}/dashboard?period=month", headers=_h(world.head))).json()
        r = next((a for a in d["top_accounts_open"] if a["account_id"] == str(world.st_account.id)), None)
        if r is None:
            return 0, 0, {}
        assert "type" not in r
        return r["open_reqs"], r["open"], {m["label"]: m["count"] for m in r["mix"]}

    reqs0, pos0, mix0 = await row()
    await _req(api, world, bill_rate=95, pay_rate=67, positions=3)
    await _req(api, world, staffing_type="full_time", salary=90000, fee_pct=20, positions=1)
    filled = await _req(api, world, bill_rate=95, pay_rate=67, positions=1)
    assert (await _decide(api, world.am, filled, 1, "won", start_date=TODAY.isoformat())).status_code == 200

    reqs, pos, mix = await row()
    assert reqs - reqs0 == 2  # the 3-seat T&M role and the Full-Time role; the filled one is not open
    assert pos - pos0 == 4
    assert mix.get("T&M", 0) - mix0.get("T&M", 0) == 1
    assert mix.get("Full-Time", 0) - mix0.get("Full-Time", 0) == 1
