"""Org settings over HTTP — the four research keys (real Postgres).

The router builds `OrgSettingsRead` field by field, so a key the service knows
is invisible to the Settings page and to `useResearchEnabled` until the schema
and the router carry it. This pins the GET and PATCH routes for the research
switches and budgets, and that a switch is never coerced from a string.
"""

from __future__ import annotations

import uuid

import pytest
from pydantic import ValidationError

from src.models.user import User, UserRole
from src.routers.org_settings import get_settings, patch_settings
from src.schemas.org_settings import OrgSettingsRead, OrgSettingsUpdate

async def _admin(session, w) -> User:
    u = User(org_id=w.org_a.id, email=f"u-{uuid.uuid4().hex[:6]}@ex.com",
             first_name="U", last_name="R", role=UserRole.ORG_ADMIN, region_id=w.region_a1.id)
    session.add(u)
    await session.flush()
    return u


@pytest.mark.asyncio
async def test_get_carries_the_research_keys_with_their_defaults(session, seeded_world, actor_for):
    actor = actor_for(await _admin(session, seeded_world))
    out = await get_settings(actor, session)
    assert out.research_enabled is False
    assert out.person_research_enabled is True
    assert out.research_budget_usd_month == 50.0
    assert out.research_subject_cap_usd_month == 5.0


@pytest.mark.asyncio
async def test_patch_sets_the_research_keys_and_returns_them(session, seeded_world, actor_for):
    actor = actor_for(await _admin(session, seeded_world))
    out = await patch_settings(actor, session, OrgSettingsUpdate(
        research_enabled=True, person_research_enabled=False,
        research_budget_usd_month=120.0, research_subject_cap_usd_month=8.0,
    ))
    assert out.research_enabled is True
    assert out.person_research_enabled is False
    assert out.research_budget_usd_month == 120.0
    assert out.research_subject_cap_usd_month == 8.0
    again = await get_settings(actor, session)
    assert again == out
    # A patch that leaves a switch out leaves it as it was (False is not "unset").
    out = await patch_settings(actor, session, OrgSettingsUpdate(research_budget_usd_month=60.0))
    assert out.research_enabled is True and out.person_research_enabled is False


@pytest.mark.asyncio
async def test_switch_off_round_trips(session, seeded_world, actor_for):
    actor = actor_for(await _admin(session, seeded_world))
    await patch_settings(actor, session, OrgSettingsUpdate(research_enabled=True))
    out = await patch_settings(actor, session, OrgSettingsUpdate(research_enabled=False))
    assert out.research_enabled is False


def test_a_switch_is_never_coerced_and_the_budget_has_a_ceiling():
    with pytest.raises(ValidationError):
        OrgSettingsUpdate.model_validate({"research_enabled": "false"})
    with pytest.raises(ValidationError):
        OrgSettingsUpdate.model_validate({"person_research_enabled": 1})
    with pytest.raises(ValidationError):
        OrgSettingsUpdate.model_validate({"research_budget_usd_month": 501})
    with pytest.raises(ValidationError):
        OrgSettingsUpdate.model_validate({"research_subject_cap_usd_month": -1})
    assert "research_enabled" in OrgSettingsRead.model_fields
