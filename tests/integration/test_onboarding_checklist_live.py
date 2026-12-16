"""Live-Postgres tests — Day-0 onboarding checklist.

The checklist provisions the org's catalogs on view (so the seeded items read
"done") and reports the genuinely-actionable human items (targets, team) with
their real state. Admin-only.
"""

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

    # Auto-seeded catalogs are provisioned on view → done + "review" affordance.
    for key in ("regions", "lead_sources", "lead_statuses"):
        assert by_key[key].done is True, f"{key} should be provisioned/done"
        assert by_key[key].auto is True
        assert by_key[key].href.startswith("/settings")

    # Service offerings are NOT in that list any more, and the change is
    # deliberate. The defaults are the vendor's own product lines (Integration,
    # Artchestra, Cloud); seeding those into a customer's tenant fills their
    # pickers with services they do not sell and discloses the vendor's
    # portfolio. So for a customer org this is a human-judgment item like
    # targets — and `auto` says so, because a checklist that promises an
    # automatic step which never arrives leaves the org stuck at "6 of 7" with
    # no explanation of what it is waiting for.
    offerings_item = by_key["service_offerings"]
    assert offerings_item.done is False
    assert offerings_item.auto is False
    assert offerings_item.action == "Add offerings"
    assert offerings_item.detail == "Add the services you sell"
    assert offerings_item.href.startswith("/settings")

    # Fiscal year always resolves (defaults to January).
    assert by_key["fiscal_year"].done is True
    assert "Starts" in by_key["fiscal_year"].detail

    # Human-judgment item: org_a has no GTM targets → actionable, not done.
    assert by_key["targets"].done is False
    assert by_key["targets"].auto is False
    assert by_key["targets"].action == "Set targets"
    assert by_key["targets"].href == "/revenue-attainment/targets"

    # Not complete while targets are unset; done_count is consistent.
    assert result.complete is False
    assert result.done_count == sum(1 for i in result.items if i.done)
    assert result.done_count < result.total


@pytest.mark.asyncio
async def test_checklist_forbidden_for_rep(session, seeded_world):
    rep = _actor(seeded_world.user_rep_a1, "sales_rep")
    with pytest.raises(PermissionDenied):
        await onboarding_checklist(rep, session)
