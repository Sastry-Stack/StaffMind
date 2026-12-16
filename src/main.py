"""FastAPI app entry — StaffMind.

Spec: docs/02-architecture.md, docs/04-api-contract.md.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from src.core.config import get_settings
from src.core.exceptions import register_exception_handlers
from src.core.logging import configure_logging, get_logger
from src.core.middleware import RequestIdMiddleware, TenancyContextMiddleware
from src.db.session import close_engine
from src.routers import accounts as accounts_router
from src.routers import activities as activities_router
from src.routers import admin_bob as admin_bob_router
from src.routers import agents as agents_router
from src.routers import analyst as analyst_router
from src.routers import approval_requests as approval_requests_router
from src.routers import audit as audit_router
from src.routers import auth as auth_router
from src.routers import bookmarks as bookmarks_router
from src.routers import bulk_import as bulk_import_router
from src.routers import staffmind as staffmind_router
from src.routers import contacts as contacts_router
from src.routers import customer_workspace as customer_workspace_router
from src.routers import deal_coach as deal_coach_router
from src.routers import research as research_router
from src.routers import digests as digests_router
from src.routers import documents as documents_router
from src.routers import email_integration as email_integration_router
from src.routers import email_templates as email_templates_router
from src.routers import entity_kpis as entity_kpis_router
from src.routers import exports as exports_router
from src.routers import forecast as forecast_router
from src.routers import goals as goals_router
from src.routers import handoff as handoff_router
from src.routers import health as health_router
from src.routers import industry_types as industry_types_router
from src.routers import knowledge as knowledge_router
from src.routers import lead_sources as lead_sources_router
from src.routers import lead_statuses_display as lead_statuses_display_router
from src.routers import lead_sub_channels as lead_sub_channels_router
from src.routers import leads as leads_router
from src.routers import leads_inbound as leads_inbound_router
from src.routers import llm_config as llm_config_router
from src.routers import meetings as meetings_router
from src.routers import migration as migration_router
from src.routers import mission_control as mission_control_router
from src.routers import notifications as notifications_router
from src.routers import onboarding as onboarding_router
from src.routers import operations as operations_router
from src.routers import opportunities as opportunities_router
from src.routers import opportunity_workspace as opportunity_workspace_router
from src.routers import org_settings as org_settings_router
from src.routers import platform_orgs as platform_orgs_router
from src.routers import quotes as quotes_router
from src.routers import recycle_bin as recycle_bin_router
from src.routers import regions as regions_router
from src.routers import reports as reports_router
from src.routers import revenue_actuals as revenue_actuals_router
from src.routers import revenue_controller as revenue_controller_router
from src.routers import revenue_intelligence as revenue_intelligence_router
from src.routers import sales_pairings as sales_pairings_router
from src.routers import saved_views as saved_views_router
from src.routers import search as search_router
from src.routers import service_offerings as service_offerings_router
from src.routers import staffing as staffing_router
from src.routers import telemetry as telemetry_router
from src.routers import today as today_router
from src.routers import transcripts as transcripts_router
from src.routers import users as users_router
from src.routers import webhooks as webhooks_router

configure_logging()
log = get_logger(__name__)


async def _assert_runtime_db_role() -> None:
    """SEC-06: the runtime role must not be superuser and must not BYPASSRLS.

    Checked on EVERY boot and logged on every boot, but only FATAL in
    production. That asymmetry is the point rather than a compromise.

    A superuser bypasses row-level security unconditionally. Today this
    deployment connects as the postgres image's bootstrap superuser in compose,
    so RLS policies — when they land — would be a silent no-op locally: they
    could be written, the whole suite could pass, and nothing would have been
    proven. Failing the boot locally would just stop everyone working; saying
    so on every startup makes the gap visible to whoever next asks "is RLS
    actually doing anything here?".

    In production it is fatal, because there the same fact means the tenancy
    backstop does not exist.

    This runs before the app serves traffic and never blocks boot on a
    connection problem — an unreachable database is the health endpoint's
    business, not this check's.
    """
    settings = get_settings()
    try:
        from sqlalchemy import text

        from src.db.session import get_engine

        async with get_engine().connect() as conn:
            row = (
                await conn.execute(
                    text(
                        "SELECT current_user, rolsuper, rolbypassrls "
                        "FROM pg_roles WHERE rolname = current_user"
                    )
                )
            ).first()
    except Exception as exc:  # never block boot on a transient DB problem
        log.warning("db_role.check_failed", error=str(exc))
        return

    if row is None:
        log.warning("db_role.not_found")
        return

    user, is_super, bypass = row[0], bool(row[1]), bool(row[2])
    privileged = is_super or bypass
    log.info(
        "db_role.checked",
        db_user=user, superuser=is_super, bypassrls=bypass,
        rls_effective=not privileged,
    )
    if privileged and settings.APP_ENV == "production":
        raise RuntimeError(
            f"Refusing to start: the runtime database role {user!r} is "
            f"{'a superuser' if is_super else 'BYPASSRLS'}. Row-level security "
            "cannot constrain it, so the store-level tenancy backstop would be "
            "inert. Use a dedicated NOSUPERUSER NOBYPASSRLS runtime role, "
            "separate from the migration role (SEC-06)."
        )
    if privileged:
        log.warning(
            "db_role.privileged_outside_production",
            db_user=user,
            detail="RLS would be a no-op against this role; it is fatal in production.",
        )


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    await _assert_runtime_db_role()
    log.info(
        "app.startup",
        env=settings.APP_ENV,
        version="0.1.0-phase0",
    )
    yield
    log.info("app.shutdown")
    await close_engine()


def create_app() -> FastAPI:
    settings = get_settings()

    app = FastAPI(
        title="StaffMind",
        description=(
            "StaffMind — an AI-native Revenue Operating System. "
            "Governing docs: docs/transformation/."
        ),
        version="0.1.0-phase0",
        docs_url="/api/v1/docs" if not settings.is_production else None,
        redoc_url=None,
        openapi_url="/api/v1/openapi.json" if not settings.is_production else None,
        lifespan=lifespan,
    )

    # CORS — restrict to configured origins.
    # allow_headers is enumerated (not "*") because we set
    # allow_credentials=True. The pairing of wildcard headers with
    # credentials broadens the attack surface — clients that inject
    # arbitrary custom headers would still succeed against an origin
    # the browser has already cleared.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=[
            "Authorization",
            "Content-Type",
            "Accept",
            "X-Request-Id",
            "X-Requested-With",
            # Admin division switcher (core/division.py). Honoured only for
            # org_admin / super_admin; carries no authority for anyone else.
            "X-StaffMind-Division",
        ],
        expose_headers=["X-Request-Id"],
    )

    # Order: tenancy ← request-id ← request flow
    app.add_middleware(TenancyContextMiddleware)
    app.add_middleware(RequestIdMiddleware)

    register_exception_handlers(app)

    # Routers
    app.include_router(health_router.router)
    app.include_router(auth_router.router)
    app.include_router(accounts_router.router)
    app.include_router(contacts_router.router)
    app.include_router(leads_router.router)
    app.include_router(leads_inbound_router.router)  # H-2 — POST /leads/from-email
    app.include_router(opportunities_router.router)
    app.include_router(goals_router.router)
    app.include_router(knowledge_router.router)
    app.include_router(email_templates_router.router)
    app.include_router(forecast_router.router)
    app.include_router(reports_router.router)
    app.include_router(recycle_bin_router.router)
    app.include_router(search_router.router)        # FR-S-01 — global cross-entity search
    app.include_router(bulk_import_router.router)   # FR-B-05 — CSV bulk import
    app.include_router(documents_router.router)      # Document Management — Azure Blob
    app.include_router(approval_requests_router.router)  # FR-AP-* — business approvals inbox
    app.include_router(audit_router.router)              # Audit history — record + org-wide log
    app.include_router(digests_router.router)            # FR-R-17 — scheduled email digests
    app.include_router(exports_router.router)        # Phase 5 — FR-R-11 exports
    app.include_router(activities_router.router)     # H-5
    app.include_router(agents_router.router)         # Phase 2a — AGT-01/02/04
    app.include_router(transcripts_router.router)    # Phase 2b — transcripts + tags
    app.include_router(meetings_router.router)        # Manual Meeting Capture (Scribe door)
    app.include_router(revenue_actuals_router.router)  # Ledger 4 — Actuals (RD §H)
    app.include_router(webhooks_router.router)       # Phase 2a/2b — Teams hooks
    app.include_router(org_settings_router.router)   # M-1..M-4
    # Platform control plane — separate namespace from tenant admin (API-07).
    app.include_router(platform_orgs_router.router)
    app.include_router(email_integration_router.router)  # Contacts banner — per-org email integration config
    app.include_router(service_offerings_router.router)  # Pass-2 A1 — FM-022
    app.include_router(llm_config_router.router)        # ADR-010 Ph2 — per-org AI model config
    app.include_router(regions_router.router)            # Phase 0 — region picker for Lead/Opp forms
    app.include_router(industry_types_router.router)     # UAT fix 2026-08-25 — searchable Industry Type catalog
    app.include_router(onboarding_router.router)         # Day-0 onboarding checklist (org_admin)
    app.include_router(lead_statuses_display_router.router)  # Phase 1 thin-slice — admin-editable lead status display config
    app.include_router(lead_sources_router.router)           # Phase 1 slice 2 — admin-editable lead source config
    app.include_router(lead_sub_channels_router.router)      # FR-L-06 — admin-editable sub-channel catalog (LinkedIn / Google Ads / Webinar / …)
    app.include_router(sales_pairings_router.router)     # V&R Closure #2 — FR-T-03
    app.include_router(telemetry_router.router)          # V&R Closure #6 — SC #10 adoption telemetry
    app.include_router(users_router.router)              # V&R Closure #2 — directory picker
    app.include_router(handoff_router.router)            # V&R § 3.2 SC #9 — salesperson hand-off
    app.include_router(admin_bob_router.router)          # V&R FR-T-04 — manual BoB CSV upload
    app.include_router(migration_router.router)
    app.include_router(notifications_router.router)     # MISSION-001 F-04 — the real bell feed
    app.include_router(bookmarks_router.router)          # personal top-nav bookmarks
    app.include_router(saved_views_router.router)         # personal saved list views
    app.include_router(staffmind_router.router)             # MISSION-003 — Ask StaffMind sessions
    app.include_router(analyst_router.router)            # ADR-009 — the Analyst (researcher)
    app.include_router(research_router.router)           # company research — the Researcher
    app.include_router(deal_coach_router.router)          # MISSION-004 — the Deal Coach
    app.include_router(today_router.router)               # MISSION-005 — the front door
    app.include_router(entity_kpis_router.router)         # slim funnel-complement insights
    app.include_router(quotes_router.router)              # MVP-1 — proposals/quotes (RD §D)
    app.include_router(opportunity_workspace_router.router)  # MVP-2 — living workspace
    app.include_router(revenue_controller_router.router)  # MISSION-006 — the revenue brain
    app.include_router(revenue_intelligence_router.router)  # MVP-3 — exec briefing + scenarios
    app.include_router(mission_control_router.router)     # MISSION-007 — leadership's face
    app.include_router(customer_workspace_router.router)  # MVP-4 — the Customer Workspace
    app.include_router(operations_router.router)          # MVP-5 — Autonomous Revenue Operations
    app.include_router(staffing_router.router)            # Staffing division — requirements, leaderboard

    return app


app = create_app()
