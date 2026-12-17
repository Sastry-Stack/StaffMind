
from __future__ import annotations

import inspect
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def test_p4_bob_writer_role_is_delivery_pmo_system() -> None:
    from src.services.bob_snapshot_service import BobSnapshotService
    assert BobSnapshotService.WRITER_ROLE == "delivery_pmo_system"


def test_p4_bob_service_refuses_non_writer_roles() -> None:
    from src.services import bob_snapshot_service
    src = inspect.getsource(bob_snapshot_service.BobSnapshotService.upsert_from_delivery)
    assert "self.actor.role" in src
    assert "WRITER_ROLE" in src
    assert "PermissionDenied" in src


def test_p4_no_other_service_writes_bob_snapshot() -> None:
    services_dir = REPO / "src" / "services"
    bad: list[str] = []
    for f in services_dir.glob("*.py"):
        if f.name == "bob_snapshot_service.py":
            continue
        if "BobSnapshot(" in f.read_text(encoding="utf-8"):
            bad.append(f.name)
    assert not bad, f"IR-3 regression: BobSnapshot( in {bad}"


def test_p4_claim_adapter_has_no_write_functions() -> None:
    src = (REPO / "src" / "integrations" / "claim.py").read_text(encoding="utf-8")
    for forbidden in ("def update_", "def create_", "def write_", "def post_to_claim"):
        assert forbidden not in src, (
            f"IR-2 regression: claim adapter has {forbidden!r}; "
            "StaffMind must NEVER write contract content to Claim."
        )


def test_p4_claim_service_uses_scoped_opportunity_get() -> None:
    from src.services import claim_status_service
    src = inspect.getsource(claim_status_service.ClaimStatusService)
    assert "OpportunityService" in src
    assert ".get(opportunity_id)" in src or ".get(opp.id)" in src


def test_clm_status_is_read_only_in_staffmind() -> None:
    from src.services.claim_status_service import ClaimStatusService

    assert not hasattr(ClaimStatusService, "manual_set"), (
        "StaffMind/CLM boundary regression: ClaimStatusService.manual_set lets the "
        "StaffMind act as a legal-status system of record. Contract status syncs "
        "from CLM only."
    )
    router_src = (REPO / "src" / "routers" / "opportunities.py").read_text(
        encoding="utf-8"
    )
    assert "clm-status" not in router_src, (
        "StaffMind/CLM boundary regression: a clm-status write route exists on the "
        "opportunities router."
    )
    fe = REPO.parent / "frontend" / "src"
    offenders = [
        str(p.relative_to(REPO))
        for p in fe.rglob("*.ts*")
        if "setClmStatus" in p.read_text(encoding="utf-8", errors="ignore")
    ]
    assert not offenders, (
        f"StaffMind/CLM boundary regression: frontend still edits CLM status: {offenders}"
    )


def test_p4_agt11_is_read_only() -> None:
    from src.agents.agt_11_contract_status import ContractStatusAgent
    assert ContractStatusAgent.agent_id == "AGT-11"
    assert ContractStatusAgent.requires_hitl is False


def test_p4_agt11_registered() -> None:
    from src.agents.registry import REGISTRY
    spec = REGISTRY["AGT-11"]
    assert spec.phase == "3", (
        "AGT-11 should be 'live' to satisfy registry consistency."
    )


def test_p4_fx_service_convert_path() -> None:
    from src.services import fx_rate_service
    src = inspect.getsource(fx_rate_service.FxRateService.convert)
    assert "snap.rates" in src
    assert "is_stale" in src or "is_mock" in src


import pytest


def _build_service_with_synthetic_snapshot(rates: dict[str, str], is_mock: bool = True):
    from datetime import date
    from decimal import Decimal as D
    from src.services.fx_rate_service import CachedFxSnapshot, FxRateService

    svc = FxRateService.__new__(FxRateService)

    async def fake_current() -> CachedFxSnapshot:
        return CachedFxSnapshot(
            base="USD",
            on=date.today(),
            rates={k: D(v) for k, v in rates.items()},
            is_stale=False,
            is_mock=is_mock,
        )

    svc.current = fake_current  # type: ignore[method-assign]
    return svc


@pytest.mark.asyncio
async def test_RA5_H1_convert_eur_to_usd_with_oxr_convention() -> None:
    from decimal import Decimal as D
    svc = _build_service_with_synthetic_snapshot(
        {"USD": "1.00", "EUR": "1.08"},
    )
    converted, indicative = await svc.convert(
        amount=D("100.00"),
        from_currency="EUR",
        to_currency="USD",
    )
    assert converted == D("92.59"), (
        f"RA5-H1 regression: FX direction inverted. Expected 92.59 USD, got {converted}."
    )
    assert indicative is True


@pytest.mark.asyncio
async def test_RA5_H1_convert_usd_to_eur() -> None:
    from decimal import Decimal as D
    svc = _build_service_with_synthetic_snapshot(
        {"USD": "1.00", "EUR": "1.08"},
    )
    converted, _ = await svc.convert(
        amount=D("100.00"),
        from_currency="USD",
        to_currency="EUR",
    )
    assert converted == D("108.00")


@pytest.mark.asyncio
async def test_RA5_H1_convert_same_currency_is_noop() -> None:
    from decimal import Decimal as D
    svc = _build_service_with_synthetic_snapshot({"USD": "1.00"})
    converted, indicative = await svc.convert(
        amount=D("250.00"),
        from_currency="USD",
        to_currency="USD",
    )
    assert converted == D("250.00")
    assert indicative is False


def test_p4_fx_adapter_mock_returns_documented_synthetic() -> None:
    src = (REPO / "src" / "integrations" / "fx_rates.py").read_text(encoding="utf-8")
    assert "_MOCK_RATES_USD" in src
    assert "is_mock=True" in src


def test_p4_reports_router_has_report_endpoints() -> None:
    src = (REPO / "src" / "routers" / "reports.py").read_text(encoding="utf-8")
    for endpoint in (
        "/goal-rollup",
        "/multi-currency-rollup",
    ):
        assert endpoint in src, f"missing report endpoint: {endpoint}"


def test_p4_reports_route_through_scoped_services() -> None:
    src = (REPO / "src" / "routers" / "reports.py").read_text(encoding="utf-8")
    import re as _re
    assert not _re.search(r"select\(Opportunity[,)\s.]", src), "RA-4 regression"
    assert "_scoped_opportunities" in src


def test_p4_fe_pages_registered() -> None:
    app = (REPO.parent / "frontend" / "src" / "App.tsx").read_text(encoding="utf-8")
    assert '"/reports"' in app
    assert "Reports" in app


def test_p4_beat_schedules() -> None:
    src = (REPO / "src" / "jobs" / "celery_app.py").read_text(encoding="utf-8")
    for sched in (
        "bob-snapshot-refresh-nightly",
        "claim-status-refresh-every-30-min",
        "fx-rate-refresh-daily",
    ):
        assert sched in src, f"missing beat schedule: {sched}"


def test_p4_close_won_pushes_to_delivery() -> None:
    from src.services import opportunity_service
    src = inspect.getsource(opportunity_service.OpportunityService.close_won)
    assert "push_closed_won" in src or "BobSnapshotService" in src
