"""Research ledger — cost lines, the monthly budget, spend cuts, the money gate."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from src.core.exceptions import PermissionDenied, ResearchCapped
from src.integrations.research_sources import CostLine
from src.models.research import ResearchCost, ResearchRun, ResearchSubject
from src.models.user import User, UserRole
from src.services.research_ledger_service import ResearchLedgerService

# The research ENGINE, driven by Services actors; see the fixture for why.
pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("research_open_to_services")]


def _subject(org_id, name, kind="company", company_id=None, account_id=None):
    return ResearchSubject(
        org_id=org_id, kind=kind, display_name=name, normalized_name=name.lower(),
        company_subject_id=company_id, account_id=account_id, origin="record",
    )


def _run(org_id, subject, company_id=None):
    return ResearchRun(
        org_id=org_id, subject_id=subject.id, company_subject_id=company_id,
        subject_kind=subject.kind, subject_label=subject.display_name,
        trigger="on_demand", status="done", prompt_version="v1", model_name="mock",
    )


def _cost(run, service, amount, *, at=None, subject_id=None, company_id=None):
    return ResearchCost(
        org_id=run.org_id, run_id=run.id,
        subject_id=run.subject_id if subject_id is None else subject_id,
        company_subject_id=company_id if company_id is not None else run.company_subject_id,
        agent="researcher", service=service, units=1, unit_kind="call",
        amount_usd=Decimal(amount), occurred_at=at or datetime.now(timezone.utc),
    )


async def _world(session, w):
    acme = _subject(w.org_a.id, "Acme", account_id=w.account_a1.id)
    session.add(acme)
    await session.flush()
    r1, r2 = _run(w.org_a.id, acme), _run(w.org_a.id, acme)
    session.add_all([r1, r2])
    await session.flush()
    session.add_all([_cost(r1, "exa", "0.30"), _cost(r2, "exa", "0.22"), _cost(r2, "claude", "0.32")])
    await session.flush()
    return acme


async def _manager(session, w):
    u = User(org_id=w.org_a.id, email=f"mgr-{uuid.uuid4().hex[:6]}@example.com",
             first_name="Man", last_name="Ager", role=UserRole.SALES_MANAGER,
             region_id=w.region_a1.id)
    session.add(u)
    await session.flush()
    return u


async def test_spend_by_company_equals_the_sum_of_its_runs_costs(session, seeded_world, actor_for):
    w = seeded_world
    acme = await _world(session, w)
    rows = await ResearchLedgerService(session, actor_for(w.user_exec_a)).spend(cut="company")
    row = next(r for r in rows if r["subject_id"] == acme.id)
    assert row["total"] == Decimal("0.84")
    assert row["by_service"] == {"exa": Decimal("0.52"), "claude": Decimal("0.32")}
    assert row["name"] == "Acme" and row["in_staffmind"] is True


async def test_other_cuts(session, seeded_world, actor_for):
    w = seeded_world
    await _world(session, w)
    svc = ResearchLedgerService(session, actor_for(w.user_exec_a))
    by_service = await svc.spend(cut="service")
    assert {r["service"]: r["total"] for r in by_service} == {
        "exa": Decimal("0.52"), "claude": Decimal("0.32")}
    by_agent = await svc.spend(cut="agent")
    assert by_agent[0]["agent"] == "researcher" and by_agent[0]["total"] == Decimal("0.84")


async def test_old_costs_fall_outside_the_window(session, seeded_world, actor_for):
    w = seeded_world
    acme = await _world(session, w)
    run = _run(w.org_a.id, acme)
    session.add(run)
    await session.flush()
    session.add(_cost(run, "exa", "9.00", at=datetime.now(timezone.utc) - timedelta(days=90)))
    await session.flush()
    rows = await ResearchLedgerService(session, actor_for(w.user_exec_a)).spend(cut="company", days=30)
    assert next(r for r in rows if r["subject_id"] == acme.id)["total"] == Decimal("0.84")


async def test_record_costs_stamps_from_the_run(session, seeded_world, actor_for):
    w = seeded_world
    acme = _subject(w.org_a.id, "Acme")
    session.add(acme)
    await session.flush()
    person = _subject(w.org_a.id, "Pat", kind="person", company_id=acme.id)
    session.add(person)
    await session.flush()
    run = _run(w.org_a.id, person, company_id=acme.id)
    session.add(run)
    await session.flush()
    rows = await ResearchLedgerService(session, actor_for(w.user_exec_a)).record_costs(
        run, [CostLine("exa", 2, "search", Decimal("0.0100"))])
    assert rows[0].subject_id == person.id and rows[0].company_subject_id == acme.id
    assert rows[0].agent == "researcher" and rows[0].org_id == w.org_a.id


async def test_a_persons_cost_counts_toward_their_company(session, seeded_world, actor_for):
    w = seeded_world
    acme = await _world(session, w)
    person = _subject(w.org_a.id, "Pat", kind="person", company_id=acme.id)
    session.add(person)
    await session.flush()
    run = _run(w.org_a.id, person, company_id=acme.id)
    session.add(run)
    await session.flush()
    session.add(_cost(run, "exa", "0.16"))
    await session.flush()
    svc = ResearchLedgerService(session, actor_for(w.user_exec_a))
    assert sum((await svc.month_spend(subject_id=acme.id)).values()) == Decimal("1.00")
    assert sum((await svc.month_spend(subject_id=person.id)).values()) == Decimal("0.16")
    rows = await svc.spend(cut="company")
    assert next(r for r in rows if r["subject_id"] == acme.id)["total"] == Decimal("1.00")
    assert all(r["subject_id"] != person.id for r in rows)


async def test_a_rep_is_refused_the_ledger_with_a_reason(session, seeded_world, actor_for):
    w = seeded_world
    with pytest.raises(PermissionDenied) as ei:
        await ResearchLedgerService(session, actor_for(w.user_rep_a1)).spend(cut="company")
    assert ei.value.message


async def test_a_sales_manager_reads_it(session, seeded_world, actor_for):
    w = seeded_world
    await _world(session, w)
    mgr = await _manager(session, w)
    svc = ResearchLedgerService(session, actor_for(mgr))
    assert svc.can_see_money is True
    assert (await svc.spend(cut="service"))


async def test_the_subject_cap_raises_capped_with_scope_subject(session, seeded_world, actor_for):
    w = seeded_world
    acme = await _world(session, w)
    w.org_a.settings = {"research_budget_usd_month": 50, "research_subject_cap_usd_month": 0.5}
    await session.flush()
    with pytest.raises(ResearchCapped) as ei:
        await ResearchLedgerService(session, actor_for(w.user_rep_a1)).assert_can_spend(acme.id)
    assert ei.value.scope == "subject" and ei.value.message


async def test_the_org_budget_raises_capped_with_scope_org(session, seeded_world, actor_for):
    w = seeded_world
    acme = await _world(session, w)
    w.org_a.settings = {"research_budget_usd_month": 0.8, "research_subject_cap_usd_month": 5}
    await session.flush()
    with pytest.raises(ResearchCapped) as ei:
        await ResearchLedgerService(session, actor_for(w.user_rep_a1)).assert_can_spend(acme.id)
    assert ei.value.scope == "org"


async def test_under_the_limits_may_spend(session, seeded_world, actor_for):
    w = seeded_world
    acme = await _world(session, w)
    await ResearchLedgerService(session, actor_for(w.user_rep_a1)).assert_can_spend(acme.id)


async def test_spend_line_is_none_for_a_rep_and_money_for_leadership(session, seeded_world, actor_for):
    w = seeded_world
    acme = await _world(session, w)
    assert await ResearchLedgerService(session, actor_for(w.user_rep_a1)).spend_line_for(acme.id) is None
    line = await ResearchLedgerService(session, actor_for(w.user_exec_a)).spend_line_for(acme.id)
    assert line == {"exa": Decimal("0.52"), "claude": Decimal("0.32")}


async def test_a_cross_org_subject_never_appears(session, seeded_world, actor_for):
    w = seeded_world
    other = _subject(w.org_b.id, "Rival", account_id=w.account_b1.id)
    session.add(other)
    await session.flush()
    run = _run(w.org_b.id, other)
    session.add(run)
    await session.flush()
    session.add(_cost(run, "exa", "7.00"))
    await session.flush()
    svc = ResearchLedgerService(session, actor_for(w.user_exec_a))
    assert all(r["subject_id"] != other.id for r in await svc.spend(cut="company"))
    assert await svc.month_spend(subject_id=other.id) == {}
    assert await svc.month_spend() == {}


async def test_month_spend_window_is_the_calendar_month_with_both_bounds(
    session, seeded_world, actor_for
):
    w = seeded_world
    acme = _subject(w.org_a.id, "Acme")
    session.add(acme)
    await session.flush()
    run = _run(w.org_a.id, acme)
    session.add(run)
    await session.flush()
    utc = timezone.utc
    session.add_all([
        _cost(run, "exa", "1.00", at=datetime(2026, 3, 31, 23, 59, 59, tzinfo=utc)),
        _cost(run, "exa", "2.00", at=datetime(2026, 4, 1, 0, 0, 0, tzinfo=utc)),
        _cost(run, "exa", "4.00", at=datetime(2026, 4, 30, 23, 59, 59, tzinfo=utc)),
        _cost(run, "exa", "8.00", at=datetime(2026, 5, 1, 0, 0, 0, tzinfo=utc)),
    ])
    await session.flush()
    svc = ResearchLedgerService(session, actor_for(w.user_exec_a))
    # last second of March: only March
    assert await svc.month_spend(now=datetime(2026, 3, 31, 23, 59, 59, tzinfo=utc)) == {
        "exa": Decimal("1.00")}
    # first instant of April: April only; later months excluded, a line on the 1st included
    assert await svc.month_spend(now=datetime(2026, 4, 1, 0, 0, 0, tzinfo=utc)) == {
        "exa": Decimal("6.00")}
    assert await svc.month_spend(now=datetime(2026, 4, 30, 23, 59, 59, tzinfo=utc)) == {
        "exa": Decimal("6.00")}
    assert await svc.month_spend(now=datetime(2026, 5, 1, 0, 0, 0, tzinfo=utc)) == {
        "exa": Decimal("8.00")}


async def test_month_spend_december_to_january(session, seeded_world, actor_for):
    w = seeded_world
    acme = _subject(w.org_a.id, "Acme")
    session.add(acme)
    await session.flush()
    run = _run(w.org_a.id, acme)
    session.add(run)
    await session.flush()
    utc = timezone.utc
    session.add_all([
        _cost(run, "exa", "1.00", at=datetime(2026, 12, 31, 23, 59, 59, tzinfo=utc)),
        _cost(run, "exa", "2.00", at=datetime(2027, 1, 1, 0, 0, 0, tzinfo=utc)),
    ])
    await session.flush()
    svc = ResearchLedgerService(session, actor_for(w.user_exec_a))
    assert await svc.month_spend(now=datetime(2026, 12, 15, tzinfo=utc)) == {"exa": Decimal("1.00")}
    assert await svc.month_spend(now=datetime(2027, 1, 1, tzinfo=utc)) == {"exa": Decimal("2.00")}


# ── the Spend tab and the export (Task 22) ──


async def _switch_on(session, w, actor_for):
    from src.services.org_settings_service import OrgSettingsService

    await OrgSettingsService(session, actor_for(w.user_exec_a)).update_settings(
        {"research_enabled": True}
    )


async def test_spend_by_company_matches_the_ledger(session, seeded_world, actor_for):
    from src.routers import research as research_router

    w = seeded_world
    await _switch_on(session, w, actor_for)
    acme = await _world(session, w)
    exec_ = actor_for(w.user_exec_a)
    body = await research_router.spend(
        exec_, session, cut="company", days=30, page=1, page_size=500
    )
    ledger = await ResearchLedgerService(session, exec_).spend(cut="company")
    assert body["page_size"] == 50 and body["total"] == len(ledger)
    assert body["rows"] == ledger[:50]
    assert next(r for r in body["rows"] if r["subject_id"] == acme.id)["total"] == Decimal("0.84")
    with pytest.raises(PermissionDenied):
        await research_router.spend(
            actor_for(w.user_rep_a1), session, cut="company", days=30, page=1, page_size=20
        )


async def test_the_spend_export_refuses_a_rep_and_audits_a_manager_download(
    session, seeded_world, actor_for
):
    import csv
    import io

    from sqlalchemy import select

    from src.models.audit_log import AuditLog
    from src.routers import exports as exports_router

    w = seeded_world
    await _switch_on(session, w, actor_for)
    await _world(session, w)
    with pytest.raises(PermissionDenied):
        await exports_router.export_research_spend(
            actor_for(w.user_rep_a1), session, fmt="csv", cut="company", days=30
        )
    manager = actor_for(await _manager(session, w))
    resp = await exports_router.export_research_spend(
        manager, session, fmt="csv", cut="company", days=30
    )
    text = b"".join([c async for c in resp.body_iterator]).decode()
    reader = csv.DictReader(io.StringIO(text))
    rows = list(reader)
    assert reader.fieldnames == ["Name", "In StaffMind", "By service", "Total (USD)"]
    acme = next(r for r in rows if r["Name"] == "Acme")
    assert acme["Total (USD)"] == "0.84" and "Exa=0.52" in acme["By service"]
    audits = (await session.execute(
        select(AuditLog).where(AuditLog.action == "export.generated")
        .where(AuditLog.org_id == w.org_a.id)
    )).scalars().all()
    ctx = [a.context for a in audits if (a.context or {}).get("dataset") == "research_spend"]
    assert len(ctx) == 1 and ctx[0]["row_count"] == len(rows)
    assert ctx[0]["filters"] == {"cut": "company", "days": "30"}


async def test_with_the_switch_off_a_rep_gets_not_found_on_spend_and_its_export(
    session, seeded_world, actor_for
):
    from src.core.exceptions import NotFound
    from src.routers import exports as exports_router
    from src.routers import research as research_router

    rep = actor_for(seeded_world.user_rep_a1)
    with pytest.raises(NotFound):
        await research_router.spend(rep, session, cut="company", days=30, page=1, page_size=20)
    with pytest.raises(NotFound):
        await exports_router.export_research_spend(rep, session, fmt="csv", cut="company", days=30)


async def test_a_followed_persons_spend_row_never_carries_their_name(
    session, seeded_world, actor_for
):
    w = seeded_world
    ola = ResearchSubject(
        org_id=w.org_a.id, kind="person", display_name="Ola Fenn",
        normalized_name="ola fenn", origin="followed", followed_by_user_id=w.user_exec_a.id,
    )
    session.add(ola)
    await session.flush()
    run = _run(w.org_a.id, ola)
    run.subject_label = None
    session.add(run)
    await session.flush()
    session.add(_cost(run, "exa", "0.12"))
    await session.flush()
    svc = ResearchLedgerService(session, actor_for(w.user_exec_a))
    row = next(r for r in await svc.spend(cut="company") if r["subject_id"] == ola.id)
    assert row["name"] == "Person (followed)" and row["total"] == Decimal("0.12")
    from src.routers import exports as exports_router

    await _switch_on(session, w, actor_for)
    resp = await exports_router.export_research_spend(
        actor_for(w.user_exec_a), session, fmt="csv", cut="company", days=30
    )
    body = b"".join([c async for c in resp.body_iterator]).decode()
    assert "Ola" not in body and "Person (followed)" in body


async def test_a_narrowed_manager_sees_the_numbers_but_not_the_names_they_cannot_open(
    session, seeded_world
):
    from src.core.access_policy import AccessPolicy
    from src.services.base import ActorContext

    w = seeded_world
    acme = await _world(session, w)  # on account_a1 (region A1)
    beta = _subject(w.org_a.id, "Beta Freight", account_id=w.account_a2.id)  # region A2
    session.add(beta)
    await session.flush()
    run = _run(w.org_a.id, beta)
    session.add(run)
    await session.flush()
    session.add(_cost(run, "exa", "0.40"))
    await session.flush()
    manager = await _manager(session, w)
    narrowed = ActorContext(
        org_id=w.org_a.id, user_id=manager.id, role="sales_manager",
        region_id=w.region_a1.id, is_restricted_partner=False,
        access_policy=AccessPolicy(region_ids=frozenset({w.region_a1.id})),
    )
    rows = await ResearchLedgerService(session, narrowed).spend(cut="company")
    names = {r["name"] for r in rows}
    assert "Acme" in names and "Beta Freight" not in names
    hidden = next(r for r in rows if r["name"] == "Not visible to you")
    assert hidden["total"] == Decimal("0.40") and hidden["subject_id"] is None
    by_service = await ResearchLedgerService(session, narrowed).spend(cut="service")
    assert sum(r["total"] for r in rows) == sum(r["total"] for r in by_service)
    assert any(r["subject_id"] == acme.id for r in rows)
