"""Org settings — bool switches (real Postgres). A bool setting round-trips
and refuses strings: bool("false") is True, so a value is never coerced."""

from __future__ import annotations

import uuid

import pytest

from src.core.exceptions import Validation
from src.models.user import User, UserRole
from src.services.org_settings_service import OrgSettingsService

pytestmark = pytest.mark.asyncio


async def _user(session, w, role: UserRole) -> User:
    u = User(org_id=w.org_a.id, email=f"u-{uuid.uuid4().hex[:6]}@ex.com",
             first_name="U", last_name="R", role=role, region_id=w.region_a1.id)
    session.add(u)
    await session.flush()
    return u


async def test_a_bool_setting_round_trips_and_refuses_strings(session, seeded_world, actor_for):
    admin = await _user(session, seeded_world, UserRole.ORG_ADMIN)
    svc = OrgSettingsService(session, actor_for(admin))

    s = await svc.get_settings()
    assert s.research_enabled is False
    assert s.person_research_enabled is True
    assert s.research_budget_usd_month == 50.0
    assert s.research_subject_cap_usd_month == 5.0

    s = await svc.update_settings({"research_enabled": True})
    assert s.research_enabled is True
    s = await svc.update_settings({"research_enabled": False})
    assert s.research_enabled is False

    with pytest.raises(Validation):
        await svc.update_settings({"research_enabled": "false"})
    with pytest.raises(Validation):
        await svc.update_settings({"research_enabled": 1})
    with pytest.raises(Validation):
        await svc.update_settings({"research_budget_usd_month": 501})
