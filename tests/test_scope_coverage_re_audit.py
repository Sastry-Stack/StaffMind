"""Re-audit closures — RA-1..RA-4. Iron Rule 4 / 9 regression tests.

These pure-Python tests guard the SECOND-PASS audit findings:

  RA-1  goal_service.py    list / get / rollup  → scope helpers
  RA-2  target_forecast    list_targets / quarterly_report / recompute_all
                           → region scope; restricted-partner blocked from
                           the forecast report
  RA-3  opportunity_service.convert_lead  → routes through LeadService.get
  RA-4  reports.py          all 3 endpoints  → route through scoped
                           OpportunityService.list (no raw selects)
  RA-5  scripts/audit_tenancy.py  → has a second lint that catches future
                           "list/get without scope helper" regressions.

If any of these fail, the closure regressed.
"""

from __future__ import annotations

import inspect


def test_RA1_goal_service_references_scope_helpers() -> None:
    from src.services import goal_service
    src = inspect.getsource(goal_service)
    assert "apply_region_scope" in src or "is_region_scoped" in src, (
        "RA-1 regression: goal_service must reference a region scope helper."
    )
    assert "apply_restricted_partner_scope" in src, (
        "RA-1 regression: goal_service must apply restricted-partner overlay."
    )


def test_RA2_target_forecast_blocks_restricted_partner_from_report() -> None:
    from src.services import target_forecast_service
    src = inspect.getsource(target_forecast_service.ForecastService.quarterly_report)
    assert "is_restricted_partner" in src, (
        "RA-2 regression: quarterly_report must check is_restricted_partner."
    )
    assert "PermissionDenied" in src, (
        "RA-2 regression: quarterly_report must raise PermissionDenied for RP actors."
    )


def test_RA2_target_forecast_recompute_all_applies_region_scope() -> None:
    from src.services import target_forecast_service
    src = inspect.getsource(target_forecast_service.ForecastService.recompute_all)
    assert "apply_region_scope" in src, (
        "RA-2 regression: recompute_all must filter by region."
    )


def test_RA2_target_forecast_list_targets_scopes_by_region() -> None:
    from src.services import target_forecast_service
    src = inspect.getsource(target_forecast_service.TargetService.list_targets)
    assert "is_region_scoped" in src, (
        "RA-2 regression: list_targets must check is_region_scoped."
    )
    assert "is_restricted_partner" in src, (
        "RA-2 regression: list_targets must short-circuit restricted-partner."
    )


def test_RA3_convert_lead_routes_through_scoped_lead_get() -> None:
    from src.services import opportunity_service
    src = inspect.getsource(opportunity_service.OpportunityService.convert_lead)
    assert "LeadService" in src, (
        "RA-3 regression: convert_lead must defer to LeadService.get for scope."
    )
    # AND must NOT contain a raw select on Lead anymore.
    assert "select(Lead)" not in src, (
        "RA-3 regression: convert_lead must NOT raw-select Lead — defer to LeadService.get."
    )


def test_RA4_reports_router_routes_through_opportunity_service() -> None:
    from src.routers import reports
    src = inspect.getsource(reports)
    # The router must NOT raw-select Opportunity any more; it must defer to
    # the scoped OpportunityService.
    assert "select(Opportunity)" not in src, (
        "RA-4 regression: reports.py must NOT raw-select Opportunity. "
        "Route through OpportunityService.list."
    )
    assert "OpportunityService" in src, (
        "RA-4 regression: reports.py must use OpportunityService."
    )


def test_RA5_audit_tenancy_has_scope_helper_lint() -> None:
    """The second lint added in this re-audit must remain in place."""
    from pathlib import Path
    here = Path(__file__).resolve().parent.parent
    script = (here / "scripts" / "audit_tenancy.py").read_text(encoding="utf-8")
    assert "_service_has_scope_helper" in script, (
        "RA-5 regression: audit_tenancy must keep the scope-helper lint."
    )
    assert "SCOPE_HELPER_MARKERS" in script, (
        "RA-5 regression: audit_tenancy must keep SCOPE_HELPER_MARKERS table."
    )
