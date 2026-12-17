
from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
SRC = REPO / "src"


def _read_all(*globs: str) -> str:
    out = []
    for g in globs:
        for f in REPO.glob(g):
            out.append(f.read_text(encoding="utf-8"))
    return "\n".join(out)


ADMIN_ONLY_METHODS = {
    "src/services/dynamics_migration.py": [
        "ingest_accounts_csv", "ingest_contacts_csv", "resolve_dedup",
    ],
    "src/services/target_forecast_service.py": [
        "upsert_target", "recompute_all",
    ],
    "src/services/org_settings_service.py": [
        "update_settings",
    ],
    "src/services/lead_service.py": [
        "mql_approve", "mql_reject", "reassign",
    ],
    "src/services/goal_service.py": [
        "set_status",
    ],
}


@pytest.mark.parametrize(
    "path,methods", sorted(ADMIN_ONLY_METHODS.items())
)
def test_admin_methods_have_require_role(path: str, methods: list[str]) -> None:
    src = (REPO / path).read_text(encoding="utf-8")
    for method in methods:
        m = re.search(rf"async def {method}\b[^(]*\([^)]*\)[^:]*:(.*?)(?=\n    async def |\n    def |\nclass |\Z)", src, re.DOTALL)
        assert m, f"{path}: method {method} not found"
        body = m.group(1)
        assert "require_role" in body, (
            f"{path}::{method} lacks a require_role guard — admin paths "
            "must declare allowed roles explicitly."
        )


def test_every_protected_route_carries_current_actor() -> None:
    router_files = list((SRC / "routers").glob("*.py"))
    exempted_endpoints = {
        ("/api/v1/health/liveness", "get"),
        ("/api/v1/health/readiness", "get"),
        ("/api/v1/health/version", "get"),
        ("/auth/sso/start", "post"),
        ("/auth/sso/callback", "get"),
        ("/auth/refresh", "post"),
        ("/leads/from-email", "post"),
    }
    findings: list[str] = []
    for rf in router_files:
        src = rf.read_text(encoding="utf-8")
        prefix_match = re.search(r'prefix\s*=\s*"([^"]+)"', src)
        prefix = prefix_match.group(1) if prefix_match else ""
        pattern = re.compile(
            r'@router\.(get|post|put|patch|delete)\(\s*"([^"]*)"[^)]*\)\s*\n(?:[^\n]*\n)*?\s*async def (\w+)\(([^)]*)\)',
            re.MULTILINE,
        )
        for m in pattern.finditer(src):
            method, route, fn, params = m.group(1), m.group(2), m.group(3), m.group(4)
            full = (prefix + route).replace("/api/v1", "/api/v1") if prefix else route
            full = full.replace("//", "/")
            normalised = full.replace("/api/v1", "")
            normalised = ("/auth" + normalised) if "/auth" in full else normalised
            AUTHENTICATED_ACTORS = ("CurrentActor", "PlatformActor", "ActorAllowPending")
            if not any(a in params for a in AUTHENTICATED_ACTORS):
                key1 = (full, method)
                key2 = (normalised, method)
                if key1 not in exempted_endpoints and key2 not in exempted_endpoints:
                    findings.append(f"{rf.name}: {method.upper()} {full} ({fn}) has no CurrentActor")
    suspicious = [
        f for f in findings
        if not any(x in f for x in (
            "/health", "/sso/", "/refresh", "/from-email", "/version",
            "/webhooks/teams-message", "/webhooks/teams-meeting",
            "/webhooks/clm",
            "/webhooks/pmo-actuals",
            "/webhooks/lead-capture",
            "/from-teams",
            "/auth/local-login", "/auth/register",
            "/auth/forgot-password", "/auth/reset-password",
        ))
    ]
    assert not suspicious, (
        f"Unexpected unauthenticated endpoints: {suspicious}"
    )


def test_every_role_has_a_defined_region_scope() -> None:
    from src.models.user import UserRole
    from src.services.base import LEADERSHIP_ROLES, REGION_SCOPED_ROLES

    CROSS_REGION_SALES = {"sales_rep", "sales_manager"}

    NOT_TENANT_SCOPED = {"platform_admin"}

    from src.core.division import STAFFING_ROLES

    all_role_values = {r.value for r in UserRole}
    covered = (
        LEADERSHIP_ROLES | REGION_SCOPED_ROLES | CROSS_REGION_SALES | NOT_TENANT_SCOPED
        | STAFFING_ROLES
    )
    uncovered = all_role_values - covered
    assert not uncovered, (
        f"These UserRole values have no defined region scope — not leadership, "
        f"not region-scoped, and not in the cross-region sales bucket: "
        f"{sorted(uncovered)}"
    )
    assert not (CROSS_REGION_SALES & REGION_SCOPED_ROLES)
    assert {"pre_sales", "restricted_partner"} <= REGION_SCOPED_ROLES


def test_restricted_partner_cannot_run_quarterly_report() -> None:
    from src.services import target_forecast_service
    import inspect
    src = inspect.getsource(target_forecast_service.ForecastService.quarterly_report)
    assert "is_restricted_partner" in src
    assert "PermissionDenied" in src


def test_the_staffing_bucket_asserts_what_it_claims() -> None:
    from src.core.division import SERVICES, STAFFING, STAFFING_ROLES, role_fits_division
    from src.services.base import REGION_SCOPED_ROLES

    assert STAFFING_ROLES, "the bucket is empty — the matrix is covering nothing"
    for role in sorted(STAFFING_ROLES):
        assert role not in REGION_SCOPED_ROLES, (
            f"{role} is in the cross-region bucket but is region-scoped"
        )
        assert role_fits_division(role, STAFFING), f"{role} cannot hold its own division"
        assert not role_fits_division(role, SERVICES), (
            f"{role} is allowed in Services — being cross-region is only safe "
            "because the division partition bounds it"
        )
