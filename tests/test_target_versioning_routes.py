"""V&R Closure FR-T-10 / FR-T-11 route tests.

Wave-2 Agent B closure:
  * POST /api/v1/targets/clone-from-prior-fiscal — creates rows in the new FY.
  * POST /api/v1/targets/{target_id}/new-version — bumps the version on a
    single target while preserving the prior row(s).

Both routes go through TargetService / ForecastService so we mock the
async session and exercise the service methods directly (Phase-5 pattern —
see tests/test_phase5.py:RA6-H12). No live DB required.
"""

from __future__ import annotations

import asyncio
import uuid
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock

import pytest


def _mk_actor(role: str = "sales_manager"):
    from src.services.base import ActorContext

    return ActorContext(
        org_id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        role=role,
        region_id=uuid.uuid4(),
        is_restricted_partner=False,
    )


def test_clone_from_prior_fiscal_creates_rows() -> None:
    """FR-T-11 — clone_from_prior_fiscal duplicates every prior-FY target
    into the new FY and returns the count cloned."""
    from src.models.target_bob_forecast import GtmTarget
    from src.services.target_forecast_service import ForecastService

    actor = _mk_actor(role="sales_leader")
    so_a, so_b = uuid.uuid4(), uuid.uuid4()
    sp_a, sp_b = uuid.uuid4(), uuid.uuid4()
    prior_fy, new_fy = 2025, 2026

    # Two targets in the prior FY.
    prior_rows = [
        GtmTarget(
            id=uuid.uuid4(),
            org_id=actor.org_id,
            fiscal_year=prior_fy,
            service_offering_id=so_a,
            salesperson_user_id=sp_a,
            target_amount=Decimal("3000000"),
            currency="USD",
            version=1,
            version_label=None,
        ),
        GtmTarget(
            id=uuid.uuid4(),
            org_id=actor.org_id,
            fiscal_year=prior_fy,
            service_offering_id=so_b,
            salesperson_user_id=sp_b,
            target_amount=Decimal("1500000"),
            currency="USD",
            version=1,
            version_label=None,
        ),
    ]

    # 1st execute(): TargetService.list_targets returns prior_rows.
    # Then per cloned row: 1x select for idempotency (returns None) +
    # final session.flush(). Plus an audit write at the end (write_audit
    # adds + flushes; no execute).
    list_res = MagicMock()
    list_res.scalars = MagicMock(return_value=MagicMock(
        all=MagicMock(return_value=prior_rows)
    ))
    none_res_a = MagicMock(); none_res_a.scalar_one_or_none = MagicMock(return_value=None)
    none_res_b = MagicMock(); none_res_b.scalar_one_or_none = MagicMock(return_value=None)

    session = AsyncMock()
    session.execute.side_effect = [list_res, none_res_a, none_res_b]
    session.add = MagicMock()
    session.flush = AsyncMock()

    svc = ForecastService(session, actor)

    loop = asyncio.new_event_loop()
    try:
        cloned = loop.run_until_complete(
            svc.clone_from_prior_fiscal(prior_fy, new_fy)
        )
    finally:
        loop.close()

    assert cloned == 2, f"expected 2 rows cloned, got {cloned}"
    # Two new GtmTarget rows added.
    added_targets = [c.args[0] for c in session.add.call_args_list
                     if isinstance(c.args[0], GtmTarget)]
    assert len(added_targets) == 2
    for t in added_targets:
        assert t.fiscal_year == new_fy
        assert t.version == 1
        assert t.version_label == f"cloned_from_FY{prior_fy}"
        assert t.target_amount in (Decimal("3000000"), Decimal("1500000"))


def test_clone_from_prior_fiscal_role_gated() -> None:
    """Non-leadership roles cannot clone — role gate enforced at service."""
    from src.core.exceptions import PermissionDenied
    from src.services.target_forecast_service import ForecastService

    actor = _mk_actor(role="sales_rep")
    session = AsyncMock()
    svc = ForecastService(session, actor)

    loop = asyncio.new_event_loop()
    try:
        with pytest.raises(PermissionDenied):
            loop.run_until_complete(svc.clone_from_prior_fiscal(2025, 2026))
    finally:
        loop.close()


def test_create_new_version_for_target_increments_version() -> None:
    """FR-T-10 — re-planning a target inserts a new row at version=max+1
    with the new amount and preserves the prior row."""
    from src.models.target_bob_forecast import GtmTarget
    from src.services.target_forecast_service import TargetService

    actor = _mk_actor(role="sales_manager")
    target_id = uuid.uuid4()
    so_id = uuid.uuid4()
    sp_id = uuid.uuid4()
    base = GtmTarget(
        id=target_id,
        org_id=actor.org_id,
        fiscal_year=2026,
        service_offering_id=so_id,
        salesperson_user_id=sp_id,
        target_amount=Decimal("3000000"),
        currency="USD",
        version=1,
        version_label=None,
    )

    # Call order (FR-T-10 v2): 1st execute loads the Organization for the
    # down-size gate settings; 2nd looks up the base row by target_id;
    # 3rd takes max(version) in the natural-key family; 4th reads the
    # latest amount for the down-size magnitude check. Then session.add +
    # flush and an audit write (adds + flushes; no execute).
    org = MagicMock(); org.settings = {}
    org_res = MagicMock(); org_res.scalar_one_or_none = MagicMock(return_value=org)
    base_res = MagicMock(); base_res.scalar_one_or_none = MagicMock(return_value=base)
    max_res = MagicMock(); max_res.scalar_one = MagicMock(return_value=1)
    latest_res = MagicMock()
    latest_res.scalar_one_or_none = MagicMock(return_value=Decimal("3000000"))

    session = AsyncMock()
    session.execute.side_effect = [org_res, base_res, max_res, latest_res]
    session.add = MagicMock()
    session.flush = AsyncMock()

    svc = TargetService(session, actor)

    loop = asyncio.new_event_loop()
    try:
        new_row = loop.run_until_complete(
            svc.create_new_version_for_target(
                target_id=target_id,
                new_amount=Decimal("4000000"),
                version_label="Oct GTM re-plan",
            )
        )
    finally:
        loop.close()

    assert new_row.version == 2, (
        f"FR-T-10: re-plan must bump version from 1 to 2; got {new_row.version}"
    )
    assert new_row.target_amount == Decimal("4000000")
    assert new_row.version_label == "Oct GTM re-plan"
    assert new_row.fiscal_year == base.fiscal_year
    assert new_row.service_offering_id == base.service_offering_id
    assert new_row.salesperson_user_id == base.salesperson_user_id
    assert new_row.currency == base.currency
    # The base row is untouched (still in the session — we did NOT replace).
    assert base.version == 1
    assert base.target_amount == Decimal("3000000")


def test_create_new_version_for_target_role_gated() -> None:
    """Non-leadership roles cannot re-plan a target."""
    from src.core.exceptions import PermissionDenied
    from src.services.target_forecast_service import TargetService

    actor = _mk_actor(role="sales_rep")
    session = AsyncMock()
    svc = TargetService(session, actor)

    loop = asyncio.new_event_loop()
    try:
        with pytest.raises(PermissionDenied):
            loop.run_until_complete(
                svc.create_new_version_for_target(
                    target_id=uuid.uuid4(),
                    new_amount=Decimal("100"),
                    version_label="x",
                )
            )
    finally:
        loop.close()


def test_clone_route_registered() -> None:
    """POST /api/v1/targets/clone-from-prior-fiscal is on the app."""
    from src.main import app

    paths = {r.path for r in app.routes}
    assert "/api/v1/targets/clone-from-prior-fiscal" in paths


def test_new_version_route_registered() -> None:
    """POST /api/v1/targets/{target_id}/new-version is on the app."""
    from src.main import app

    paths = {r.path for r in app.routes}
    assert "/api/v1/targets/{target_id}/new-version" in paths
