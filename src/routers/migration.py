"""Migration routes — Dynamics 365 ingester. Spec: §04.16."""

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

# Migration tools are sales-ops / admin territory. RBAC sweep gap #4 —
# previously /reconciliation was leaking org-wide row counts to restricted_partner.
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
    """Ingest contacts CSV. H-14 closure: Pydantic-validated body."""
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
    """Import D365 leads from CSV. Company matched to an existing account →
    existing-account lead; unmatched company → net-new-company lead; no
    company at all is an honest error. Role-gated in the service."""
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
    """F-07 closure — import D365 opportunities so the migrated pipeline
    lights up Coach / forecast / actuals. Role-gated in the service."""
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
    """OData connector — P0-M-5. Streams accounts directly from a configured
    Dynamics 365 tenant. Uses the same dedup + audit + tenancy rules as
    the CSV path. ONE-TIME first sync: a second pull for the same org
    returns 409 (migration_runs guardrail); corrections go via CSV."""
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
    """Live pull of Dynamics contacts. ONE-TIME first sync (409 on re-run).
    Contacts link to already-imported accounts by parent-account name —
    pull accounts first; unmatched rows are honest errors."""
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
    """Live pull of OPEN Dynamics leads. ONE-TIME first sync (409 on
    re-run). Company matched to an existing account → existing-account
    lead; otherwise net-new-company lead with the typed person; no company
    and no match is an honest error."""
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
    """Live pull of Dynamics opportunities. ONE-TIME first sync (409 on
    re-run). Stage remapped onto the governed machine; historical Won/Lost
    set under migration authority; source keys (migration 0055) make each
    row idempotent at the database."""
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
    """Connection + one-time-slot state for the Settings → D365 Migration UI.

    Never returns secrets — only WHETHER the connector is configured, the
    target host, mock flag, and this org's consumed pull slots."""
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
    # Newest first: pulls are REPEATABLE since 0064, so there can be many runs
    # per entity and the UI shows the latest. `runs` therefore carries the most
    # recent run per entity, plus how many times it has run — "last pulled on
    # <date>" is the useful fact now, not "slot consumed".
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
            # An unfinished row means a pull is in flight right now — the one
            # state that blocks pressing the button again.
            "running": r.completed_at is None,
        }
    for entity, summary in latest.items():
        summary["run_count"] = counts[entity]
    return {
        "configured": configured,
        "mock": bool(getattr(cfg, "DYNAMICS_DEV_MOCK", True)),
        "base_url": getattr(cfg, "DYNAMICS_BASE_URL", "") or None,
        # Repeatable: the UI must not present a completed pull as a used-up slot.
        "repeatable": True,
        "runs": list(latest.values()),
    }


@router.get("/record-counts", response_model=RecordCountsResponse)
async def record_counts(
    actor: CurrentActor, session: DbSession
) -> RecordCountsResponse:
    """How many records the ORG holds, per entity.

    Was `/reconciliation` until 2026-09-08, and renamed because it never was
    one: it counts records that existed before any import and returns the same
    figure whether 1,019 rows landed or twelve did. Useful as a headcount,
    useless as proof — and a route called "reconciliation" that cannot answer
    "did everything arrive?" is worse than no route, because someone will
    believe it.
    """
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
                    "is nothing to compare the StaffMind against.",
    )],
) -> ReconciliationReport:
    """The migration's deliverable (006 §6) — did everything arrive?

    Compares the import LEDGER against the LIVE records and shows where they
    disagree. Deliberately NOT gated by `_gate_migration`: the service applies
    its own, stricter gate (admin only, since this exposes every import in the
    org and its signature is the evidence a cutover rests on), and letting
    sales_ops through here only to be refused a layer down would produce the
    wrong error message.
    """
    report = await MigrationReconciliationService(session, actor).report(
        source_system=source_system,
    )
    return ReconciliationReport(**report)


@router.post("/reconciliation/sign", response_model=ReconciliationReport)
async def sign_reconciliation(
    actor: CurrentActor, session: DbSession, body: ReconciliationSignRequest,
) -> ReconciliationReport:
    """Record the sign-off, and return the report as signed.

    Refuses while rows are unaccounted for or still in flight. Refusals do NOT
    block it: a migration may leave rows behind that the org has looked at and
    chosen not to fix — that decision is exactly what the signature records.
    """
    report = await MigrationReconciliationService(session, actor).sign(
        source_system=body.source_system, note=body.note,
    )
    return ReconciliationReport(**report)
