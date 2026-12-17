
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query, status

from src.core.deps import CurrentActor, DbSession
from src.core.exceptions import PermissionDenied
from src.schemas.migration import (
    ContactsCsvIngestRequest,
    CsvIngestRequest,
    DedupResolveRequest,
    LeadsCsvIngestRequest,
    MigrationReportResponse,
    OdataAccountsIngestRequest,
    OdataContactsIngestRequest,
    OdataLeadsIngestRequest,
    OdataOpportunitiesIngestRequest,
    OpportunitiesCsvIngestRequest,
    ReconciliationReport,
    ReconciliationSignRequest,
    RecordCountsResponse,
)
from src.services.dynamics_migration import DynamicsMigrationService
from src.services.migration_reconciliation_service import (
    MigrationReconciliationService,
)

router = APIRouter(prefix="/api/v1/migration", tags=["migration"])

_MIGRATION_ROLES: frozenset[str] = frozenset({
    "sales_ops", "org_admin", "super_admin",
})


def _gate_migration(actor: CurrentActor) -> None:
    if actor.role not in _MIGRATION_ROLES:
        raise PermissionDenied(
            "Migration tools require sales_ops or admin role.",
            details={"actor_role": actor.role, "required_any_of": sorted(_MIGRATION_ROLES)},
        )


@router.post(
    "/dynamics/accounts",
    response_model=MigrationReportResponse,
    status_code=status.HTTP_200_OK,
)
async def ingest_accounts(
    actor: CurrentActor, session: DbSession, body: CsvIngestRequest
) -> MigrationReportResponse:
    svc = DynamicsMigrationService(session, actor)
    report = await svc.ingest_accounts_csv(csv_text=body.csv_text, region_id=body.region_id)
    return MigrationReportResponse(
        total_rows=report.total_rows,
        accounts_created=report.accounts_created,
        accounts_dedup_skipped=report.accounts_dedup_skipped,
        errors=report.errors,
        dedup_queue_size=len(report.dedup_queue),
    )


@router.post(
    "/dynamics/contacts",
    response_model=MigrationReportResponse,
)
async def ingest_contacts(
    actor: CurrentActor,
    session: DbSession,
    body: ContactsCsvIngestRequest,
) -> MigrationReportResponse:
    svc = DynamicsMigrationService(session, actor)
    report = await svc.ingest_contacts_csv(
        csv_text=body.csv_text,
        default_account_id=body.default_account_id,
    )
    return MigrationReportResponse(
        total_rows=report.total_rows,
        contacts_created=report.contacts_created,
        contacts_dedup_skipped=report.contacts_dedup_skipped,
        errors=report.errors,
    )


@router.post(
    "/dynamics/leads",
    response_model=MigrationReportResponse,
    status_code=status.HTTP_200_OK,
)
async def ingest_leads(
    actor: CurrentActor,
    session: DbSession,
    body: LeadsCsvIngestRequest,
) -> MigrationReportResponse:
    svc = DynamicsMigrationService(session, actor)
    report = await svc.ingest_leads_csv(
        csv_text=body.csv_text, region_id=body.region_id
    )
    return MigrationReportResponse(
        total_rows=report.total_rows,
        leads_created=report.leads_created,
        leads_dedup_skipped=report.leads_dedup_skipped,
        errors=report.errors,
    )


@router.post(
    "/dynamics/opportunities",
    response_model=MigrationReportResponse,
    status_code=status.HTTP_200_OK,
)
async def ingest_opportunities(
    actor: CurrentActor,
    session: DbSession,
    body: OpportunitiesCsvIngestRequest,
) -> MigrationReportResponse:
    svc = DynamicsMigrationService(session, actor)
    report = await svc.ingest_opportunities_csv(
        csv_text=body.csv_text,
        region_id=body.region_id,
        default_service_offering_id=body.default_service_offering_id,
    )
    return MigrationReportResponse(
        total_rows=report.total_rows,
        opportunities_created=report.opportunities_created,
        errors=report.errors,
    )


@router.post("/dedup/resolve", response_model=MigrationReportResponse)
async def resolve_dedup(
    actor: CurrentActor, session: DbSession, body: DedupResolveRequest
) -> MigrationReportResponse:
    svc = DynamicsMigrationService(session, actor)
    result_id = await svc.resolve_dedup(
        action=body.action,
        target_account_id=body.target_account_id,
        incoming_row=body.incoming_row,
        region_id=body.region_id,
    )
    return MigrationReportResponse(
        total_rows=1,
        accounts_created=1 if (body.action == "create_new" and result_id) else 0,
    )


@router.post(
    "/dynamics/accounts-odata",
    response_model=MigrationReportResponse,
    status_code=status.HTTP_200_OK,
)
async def ingest_accounts_via_odata(
    actor: CurrentActor,
    session: DbSession,
    body: OdataAccountsIngestRequest,
) -> MigrationReportResponse:
    svc = DynamicsMigrationService(session, actor)
    report = await svc.ingest_accounts_odata(region_id=body.region_id)
    return MigrationReportResponse(
        total_rows=report.total_rows,
        accounts_created=report.accounts_created,
        accounts_dedup_skipped=report.accounts_dedup_skipped,
        errors=report.errors,
        dedup_queue_size=len(report.dedup_queue),
    )


@router.post(
    "/dynamics/contacts-odata",
    response_model=MigrationReportResponse,
    status_code=status.HTTP_200_OK,
)
async def ingest_contacts_via_odata(
    actor: CurrentActor,
    session: DbSession,
    body: OdataContactsIngestRequest,
) -> MigrationReportResponse:
    svc = DynamicsMigrationService(session, actor)
    report = await svc.ingest_contacts_odata(
        default_account_id=body.default_account_id,
    )
    return MigrationReportResponse(
        total_rows=report.total_rows,
        contacts_created=report.contacts_created,
        contacts_dedup_skipped=report.contacts_dedup_skipped,
        errors=report.errors,
    )


@router.post(
    "/dynamics/leads-odata",
    response_model=MigrationReportResponse,
    status_code=status.HTTP_200_OK,
)
async def ingest_leads_via_odata(
    actor: CurrentActor,
    session: DbSession,
    body: OdataLeadsIngestRequest,
) -> MigrationReportResponse:
    svc = DynamicsMigrationService(session, actor)
    report = await svc.ingest_leads_odata(region_id=body.region_id)
    return MigrationReportResponse(
        total_rows=report.total_rows,
        leads_created=report.leads_created,
        leads_dedup_skipped=report.leads_dedup_skipped,
        errors=report.errors,
    )


@router.post(
    "/dynamics/opportunities-odata",
    response_model=MigrationReportResponse,
    status_code=status.HTTP_200_OK,
)
async def ingest_opportunities_via_odata(
    actor: CurrentActor,
    session: DbSession,
    body: OdataOpportunitiesIngestRequest,
) -> MigrationReportResponse:
    svc = DynamicsMigrationService(session, actor)
    report = await svc.ingest_opportunities_odata(
        region_id=body.region_id,
        default_service_offering_id=body.default_service_offering_id,
    )
    return MigrationReportResponse(
        total_rows=report.total_rows,
        opportunities_created=report.opportunities_created,
        opportunities_dedup_skipped=report.opportunities_dedup_skipped,
        errors=report.errors,
    )


@router.get("/status")
async def migration_status(actor: CurrentActor, session: DbSession) -> dict:
    _gate_migration(actor)
    from sqlalchemy import select

    from src.core.config import get_settings
    from src.models.migration_run import ODATA_CONNECTOR, MigrationRun

    cfg = get_settings()
    configured = all((
        getattr(cfg, "DYNAMICS_TENANT_ID", ""),
        getattr(cfg, "DYNAMICS_CLIENT_ID", ""),
        getattr(cfg, "DYNAMICS_CLIENT_SECRET", ""),
        getattr(cfg, "DYNAMICS_BASE_URL", ""),
    ))
    rows = (
        await session.execute(
            select(MigrationRun)
            .where(MigrationRun.org_id == actor.org_id)
            .where(MigrationRun.connector == ODATA_CONNECTOR)
            .order_by(MigrationRun.created_at.desc())
        )
    ).scalars().all()
    latest: dict[str, dict] = {}
    counts: dict[str, int] = {}
    for r in rows:
        counts[r.entity] = counts.get(r.entity, 0) + 1
        if r.entity in latest:
            continue
        latest[r.entity] = {
            "entity": r.entity,
            "completed_at": r.completed_at.isoformat() if r.completed_at else None,
            "rows_total": r.rows_total,
            "rows_created": r.rows_created,
            "rows_skipped": r.rows_skipped,
            "error_count": r.error_count,
            "running": r.completed_at is None,
        }
    for entity, summary in latest.items():
        summary["run_count"] = counts[entity]
    return {
        "configured": configured,
        "mock": bool(getattr(cfg, "DYNAMICS_DEV_MOCK", True)),
        "base_url": getattr(cfg, "DYNAMICS_BASE_URL", "") or None,
        "repeatable": True,
        "runs": list(latest.values()),
    }


@router.get("/record-counts", response_model=RecordCountsResponse)
async def record_counts(
    actor: CurrentActor, session: DbSession
) -> RecordCountsResponse:
    _gate_migration(actor)
    svc = DynamicsMigrationService(session, actor)
    counts = await svc.reconciliation_report()
    return RecordCountsResponse(counts=counts)


@router.get("/reconciliation", response_model=ReconciliationReport)
async def reconciliation(
    actor: CurrentActor,
    session: DbSession,
    source_system: Annotated[str, Query(
        min_length=1, max_length=64,
        description="Which source system to reconcile, e.g. 'dynamics'. This "
                    "is the value declared on the imports; without it there "
                    "is nothing to compare the CRM against.",
    )],
) -> ReconciliationReport:
    report = await MigrationReconciliationService(session, actor).report(
        source_system=source_system,
    )
    return ReconciliationReport(**report)


@router.post("/reconciliation/sign", response_model=ReconciliationReport)
async def sign_reconciliation(
    actor: CurrentActor, session: DbSession, body: ReconciliationSignRequest,
) -> ReconciliationReport:
    report = await MigrationReconciliationService(session, actor).sign(
        source_system=body.source_system, note=body.note,
    )
    return ReconciliationReport(**report)
