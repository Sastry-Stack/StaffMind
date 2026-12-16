"""Phase-1.5 closure regression guards.

Locks: P1-M-1 auto-create-account on convert, P1-M-4 forecast drift
watchdog, P0-M-3 FE prod token path, P0-M-5 Dynamics OData connector.
"""

from __future__ import annotations

import inspect
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SRC = REPO / "src"


def test_P1_M_1_convert_lead_supports_auto_account_name() -> None:
    from src.services import opportunity_service
    src = inspect.getsource(opportunity_service.OpportunityService.convert_lead)
    assert "auto_account_name" in src, "P1-M-1: convert_lead must accept auto_account_name"
    assert "dedup_check" in src, "P1-M-1: must dedup-check before creating stub"


def test_P1_M_4_forecast_drift_task_present() -> None:
    from src.jobs import celery_app, tasks
    src_app = inspect.getsource(celery_app)
    src_tasks = inspect.getsource(tasks)
    assert "forecast_drift_watchdog_all_orgs" in src_tasks, (
        "P1-M-4: forecast drift Celery task must exist"
    )
    assert "forecast-drift-watchdog-nightly" in src_app, (
        "P1-M-4: must be in beat schedule"
    )


def test_P0_M_3_fe_auth_context_falls_back_to_refresh() -> None:
    """FE prod path: AuthContext refreshUser must call /auth/refresh
    when sessionStorage has no token (cookie-only prod path)."""
    auth_ctx = (REPO / "frontend" / "src" / "contexts" / "AuthContext.tsx").read_text(
        encoding="utf-8"
    )
    # RESTORED 2026-08-25. These assertions had been weakened to "calls
    # Auth.me() and clears the token on failure" -- i.e. rewritten to describe
    # the regression rather than to catch it. The docstring above is the real
    # contract and it had stopped being true: boot only tried when
    # sessionStorage held an access token, which is per-TAB, while the refresh
    # cookie lives JWT_REFRESH_TOKEN_DAYS (7). A new tab, a duplicated tab or a
    # browser restore logged the user out with a valid credential sitting
    # unused in a cookie.
    assert "Auth.me()" in auth_ctx, (
        "P0-M-3: AuthContext must restore the session on boot"
    )
    assert "refreshAccessToken" in auth_ctx, (
        "P0-M-3: boot must fall back to /auth/refresh (the httpOnly cookie) "
        "when sessionStorage has no access token -- that cookie is the durable "
        "credential and the only thing that survives a tab close"
    )
    assert "removeItem" in auth_ctx, (
        "P0-M-3: a session the server REJECTS must clear the stored token"
    )
    # ...but only a rejection. A transport failure (5xx / network / timeout ->
    # BackendDownError) must NOT destroy a session that may be perfectly valid:
    # that turned a container cold start into a forced re-login, and because it
    # wiped sessionStorage too there was no way back.
    assert "BackendDownError" in auth_ctx, (
        "P0-M-3: boot must distinguish 'could not verify' (keep the session) "
        "from 'rejected' (end it) -- see AuthContext.sessionRestore.test.tsx"
    )
    # (withCredentials moved into the shared api client with the token
    # interceptor — the context no longer issues raw axios calls.)


def test_P0_M_5_dynamics_odata_module_exists() -> None:
    odata_path = SRC / "integrations" / "dynamics_odata.py"
    assert odata_path.exists(), "P0-M-5: src/integrations/dynamics_odata.py missing"
    src = odata_path.read_text(encoding="utf-8")
    assert "iter_accounts" in src, "P0-M-5: iter_accounts async generator missing"
    assert "DegradedMode" in src, "P0-M-5: must raise DegradedMode (Iron Rule 8)"


def test_P0_M_5_migration_service_has_odata_path() -> None:
    from src.services import dynamics_migration
    src = inspect.getsource(dynamics_migration.DynamicsMigrationService)
    assert "ingest_accounts_odata" in src, (
        "P0-M-5: DynamicsMigrationService.ingest_accounts_odata missing"
    )


def test_P0_M_5_router_has_odata_endpoint() -> None:
    src = (SRC / "routers" / "migration.py").read_text(encoding="utf-8")
    assert "/dynamics/accounts-odata" in src, (
        "P0-M-5: POST /api/v1/migration/dynamics/accounts-odata route missing"
    )
