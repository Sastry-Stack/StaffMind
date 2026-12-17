
from __future__ import annotations

import pytest

from src.core.exceptions import PermissionDenied
from src.routers.onboarding import onboarding_checklist
from src.services.base import ActorContext

pytestmark = pytest.mark.integration


def _actor(user, role: str) -> ActorContext:
    return ActorContext(
        org_id=user.org_id, user_id=user.id, role=role,
        region_id=user.region_id, is_restricted_partner=False,
    )


@pytest.mark.asyncio
async def test_checklist_provisions_catalogs_and_flags_targets_pending(session, seeded_world):
    admin = _actor(seeded_world.user_exec_a, "org_admin")
    result = await onboarding_checklist(admin, session)
    await session.flush()

    assert result.total == 7
    by_key = {i.key: i for i in result.items}

    for key in ("regions", "lead_sources", "lead_statuses"):
        assert by_key[key].done is True, f"{key} should be provisioned/done"
        assert by_key[key].auto is True
        assert by_key[key].href.startswith("/settings")

    offerings_item = by_key["service_offerings"]
    assert offerings_item.done is False
    assert offerings_item.auto is False
    assert offerings_item.action == "Add offerings"
    assert offerings_item.detail == "Add the services you sell"
    assert offerings_item.href.startswith("/settings")

    assert by_key["fiscal_year"].done is True
    assert "Starts" in by_key["fiscal_year"].detail

    assert by_key["targets"].done is False
    assert by_key["targets"].auto is False
    assert by_key["targets"].action == "Set targets"
    assert by_key["targets"].href == "/revenue-attainment/targets"

    assert result.complete is False
    assert result.done_count == sum(1 for i in result.items if i.done)
    assert result.done_count < result.total


@pytest.mark.asyncio
async def test_checklist_forbidden_for_rep(session, seeded_world):
    rep = _actor(seeded_world.user_rep_a1, "sales_rep")
    with pytest.raises(PermissionDenied):
        await onboarding_checklist(rep, session)
