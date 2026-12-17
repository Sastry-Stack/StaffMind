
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
    except Exception as exc:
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
        version="0.1.0",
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
        version="0.1.0",
        docs_url="/api/v1/docs" if not settings.is_production else None,
        redoc_url=None,
        openapi_url="/api/v1/openapi.json" if not settings.is_production else None,
        lifespan=lifespan,
    )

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
            "X-StaffMind-Division",
        ],
        expose_headers=["X-Request-Id"],
    )

    app.add_middleware(TenancyContextMiddleware)
    app.add_middleware(RequestIdMiddleware)

    register_exception_handlers(app)

    app.include_router(health_router.router)
    app.include_router(auth_router.router)
    app.include_router(accounts_router.router)
    app.include_router(contacts_router.router)
    app.include_router(leads_router.router)
    app.include_router(leads_inbound_router.router)
    app.include_router(opportunities_router.router)
    app.include_router(goals_router.router)
    app.include_router(knowledge_router.router)
    app.include_router(email_templates_router.router)
    app.include_router(forecast_router.router)
    app.include_router(reports_router.router)
    app.include_router(recycle_bin_router.router)
    app.include_router(search_router.router)
    app.include_router(bulk_import_router.router)
    app.include_router(documents_router.router)
    app.include_router(approval_requests_router.router)
    app.include_router(audit_router.router)
    app.include_router(digests_router.router)
    app.include_router(exports_router.router)
    app.include_router(activities_router.router)
    app.include_router(agents_router.router)
    app.include_router(transcripts_router.router)
    app.include_router(meetings_router.router)
    app.include_router(revenue_actuals_router.router)
    app.include_router(webhooks_router.router)
    app.include_router(org_settings_router.router)
    app.include_router(platform_orgs_router.router)
    app.include_router(email_integration_router.router)
    app.include_router(service_offerings_router.router)
    app.include_router(llm_config_router.router)
    app.include_router(regions_router.router)
    app.include_router(industry_types_router.router)
    app.include_router(onboarding_router.router)
    app.include_router(lead_statuses_display_router.router)
    app.include_router(lead_sources_router.router)
    app.include_router(lead_sub_channels_router.router)
    app.include_router(sales_pairings_router.router)
    app.include_router(telemetry_router.router)
    app.include_router(users_router.router)
    app.include_router(handoff_router.router)
    app.include_router(admin_bob_router.router)
    app.include_router(migration_router.router)
    app.include_router(notifications_router.router)
    app.include_router(bookmarks_router.router)
    app.include_router(saved_views_router.router)
    app.include_router(staffmind_router.router)
    app.include_router(analyst_router.router)
    app.include_router(research_router.router)
    app.include_router(deal_coach_router.router)
    app.include_router(today_router.router)
    app.include_router(entity_kpis_router.router)
    app.include_router(quotes_router.router)
    app.include_router(opportunity_workspace_router.router)
    app.include_router(revenue_controller_router.router)
    app.include_router(revenue_intelligence_router.router)
    app.include_router(mission_control_router.router)
    app.include_router(customer_workspace_router.router)
    app.include_router(operations_router.router)
    app.include_router(staffing_router.router)

    return app


app = create_app()
