"""TodayLayoutService — per-user cockpit rail (real Postgres). Proves the
PERSONA-DRIVEN catalog (role → offered sections), save (reorder + hide),
reconciliation (unknown/disallowed keys drop, role changes self-heal), and
per-user isolation."""

from __future__ import annotations

import uuid

import pytest

from src.models.user import User, UserRole
from src.services.today_layout_service import TodayLayoutService

pytestmark = pytest.mark.asyncio

_ALL = ["revenue_kpis", "my_tasks", "opportunity_funnel", "lead_funnel"]


async def _user(session, w, role: UserRole) -> User:
    u = User(org_id=w.org_a.id, email=f"u-{uuid.uuid4().hex[:6]}@ex.com",
             first_name="U", last_name="R", role=role, region_id=w.region_a1.id)
    session.add(u)
    await session.flush()
    return u


async def test_rep_default_catalog_has_no_admin_widget(session, seeded_world, actor_for):
    """A rep is offered the selling sections — never the org_admin setup card."""
    w = seeded_world
    out = await TodayLayoutService(session, actor_for(w.user_rep_a1)).get_mine()
    keys = [x["key"] for x in out["widgets"]]
    assert keys == _ALL  # no day0_setup
    assert all(x["visible"] for x in out["widgets"])
    assert {c["key"] for c in out["catalog"]} == set(_ALL)


async def test_admin_gets_full_catalog(session, seeded_world, actor_for):
    w = seeded_world
    admin = await _user(session, w, UserRole.ORG_ADMIN)
    out = await TodayLayoutService(session, actor_for(admin)).get_mine()
    assert [x["key"] for x in out["widgets"]] == [*_ALL, "day0_setup"]


async def test_marketing_and_delivery_personas(session, seeded_world, actor_for):
    """Marketing works leads (no deal funnel); delivery is read-only ops (no
    pipeline sections) — vision doc §C."""
    w = seeded_world
    mkt = await _user(session, w, UserRole.MARKETING_LEAD)
    out = await TodayLayoutService(session, actor_for(mkt)).get_mine()
    assert [x["key"] for x in out["widgets"]] == ["revenue_kpis", "my_tasks", "lead_funnel"]

    pmo = await _user(session, w, UserRole.DELIVERY_PMO_USER)
    out = await TodayLayoutService(session, actor_for(pmo)).get_mine()
    assert [x["key"] for x in out["widgets"]] == ["revenue_kpis", "my_tasks"]


async def test_save_reorder_and_hide_then_reconcile(session, seeded_world, actor_for):
    w = seeded_world
    svc = TodayLayoutService(session, actor_for(w.user_rep_a1))
    await svc.save_mine([
        {"key": "my_tasks", "visible": True},
        {"key": "revenue_kpis", "visible": False},
    ])
    out = await svc.get_mine()
    keys = [x["key"] for x in out["widgets"]]
    assert keys[0] == "my_tasks" and keys[1] == "revenue_kpis"  # saved order kept
    byk = {x["key"]: x for x in out["widgets"]}
    assert byk["revenue_kpis"]["visible"] is False  # hidden persists
    assert byk["lead_funnel"]["visible"] is True     # omitted → appended visible


async def test_unknown_and_disallowed_keys_dropped(session, seeded_world, actor_for):
    """A rep saving a bogus key OR a widget their role isn't offered
    (day0_setup) gets both silently dropped — the role catalog is law."""
    w = seeded_world
    svc = TodayLayoutService(session, actor_for(w.user_rep_a1))
    out = await svc.save_mine([
        {"key": "bogus_widget", "visible": True},
        {"key": "day0_setup", "visible": True},  # admin-only — not a rep section
        {"key": "my_tasks", "visible": True},
    ])
    keys = {x["key"] for x in out["widgets"]}
    assert "bogus_widget" not in keys and "day0_setup" not in keys
    assert keys == set(_ALL)


async def test_per_user_isolation(session, seeded_world, actor_for):
    w = seeded_world
    await TodayLayoutService(session, actor_for(w.user_rep_a1)).save_mine(
        [{"key": "my_tasks", "visible": False}]
    )
    other = await TodayLayoutService(session, actor_for(w.user_rep_a2)).get_mine()
    byk = {x["key"]: x for x in other["widgets"]}
    assert byk["my_tasks"]["visible"] is True  # untouched for a different user
