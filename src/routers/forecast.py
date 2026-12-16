"""Target + Forecast routes. Spec: §04.7."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Query, status

from src.core.deps import CurrentActor, DbSession
from src.routers._filters import parse_single_region
from src.schemas.target_forecast import (
    CloneFromPriorFiscalRequest,
    NewVersionRequest,
    QuarterlyForecastCumulative,
    QuarterlyForecastResponse,
    QuarterlyForecastRow,
    SowAttachRequest,
    TargetBulkUpsertRequest,
    TargetResponse,
    TargetUpdateRequest,
    TargetUpsertRequest,
)
from src.services.target_forecast_service import (
    ForecastService,
    SowService,
    TargetService,
)

router = APIRouter(prefix="/api/v1", tags=["forecast"])


# ---- Targets ----


@router.get("/targets", response_model=list[TargetResponse], tags=["targets"])
async def list_targets(
    actor: CurrentActor, session: DbSession,
    fiscal_year: Annotated[int | None, Query()] = None,
    quarter: Annotated[int | None, Query(ge=1, le=4)] = None,
    salesperson_user_id: Annotated[uuid.UUID | None, Query()] = None,
    service_offering_id: Annotated[uuid.UUID | None, Query()] = None,
    region_id: Annotated[uuid.UUID | None, Query()] = None,
) -> list[TargetResponse]:
    """List GTM targets, scope-aware, with optional dimension filters.

    Returns the RAW rows (collapse_quarters=False) so the management grid
    sees every real, editable/deletable row — both annual (quarter=null)
    and any per-quarter rows. The annual-collapse behaviour is reserved for
    internal aggregators (bob-cockpit, dashboards) that call the service
    method directly.

    V&R Closure #2 (FR-T-03): each row is enriched with the paired pre-sales
    user when one exists for (salesperson, service_offering). The underlying
    target row is unchanged — this is read-only attribution.
    """
    from sqlalchemy import select as _select

    from src.models.sales_pairing import SalesPairing
    from src.models.user import User

    svc = TargetService(session, actor)
    targets = await svc.list_targets(
        fiscal_year=fiscal_year,
        quarter=quarter,
        salesperson_user_id=salesperson_user_id,
        service_offering_id=service_offering_id,
        region_id=region_id,
        collapse_quarters=False,
    )

    # One-shot pairing lookup keyed by (sales_user_id, service_offering_id).
    pairing_idx: dict[tuple, tuple] = {}
    if targets:
        pair_rows = (
            await session.execute(
                _select(
                    SalesPairing.sales_user_id,
                    SalesPairing.service_offering_id,
                    SalesPairing.pre_sales_user_id,
                    User.first_name,
                    User.last_name,
                )
                .join(User, User.id == SalesPairing.pre_sales_user_id)
                .where(SalesPairing.org_id == actor.org_id)
                .where(SalesPairing.is_active.is_(True))
            )
        ).all()
        for sid, soid, psid, fn, ln in pair_rows:
            name = (f"{fn or ''} {ln or ''}".strip()) or None
            pairing_idx[(sid, soid)] = (psid, name)

    out: list[TargetResponse] = []
    for t in targets:
        psid, pname = pairing_idx.get(
            (t.salesperson_user_id, t.service_offering_id), (None, None)
        )
        out.append(
            TargetResponse(
                id=t.id,
                fiscal_year=t.fiscal_year,
                quarter=t.quarter,
                service_offering_id=t.service_offering_id,
                salesperson_user_id=t.salesperson_user_id,
                region_id=t.region_id,
                target_amount=t.target_amount,
                currency=t.currency,
                version=t.version,
                version_label=t.version_label,
                pre_sales_user_id=psid,
                pre_sales_user_name=pname,
            )
        )
    return out


@router.post("/targets", response_model=TargetResponse, status_code=status.HTTP_201_CREATED, tags=["targets"])
async def upsert_target(
    actor: CurrentActor, session: DbSession, payload: TargetUpsertRequest
) -> TargetResponse:
    svc = TargetService(session, actor)
    t = await svc.upsert_target(
        fiscal_year=payload.fiscal_year,
        quarter=payload.quarter,
        service_offering_id=payload.service_offering_id,
        salesperson_user_id=payload.salesperson_user_id,
        region_id=payload.region_id,
        target_amount=payload.target_amount,
        currency=payload.currency,
        version=payload.version,
        version_label=payload.version_label,
    )
    return TargetResponse.model_validate(t, from_attributes=True)


@router.post("/targets/bulk", status_code=status.HTTP_201_CREATED, tags=["targets"])
async def bulk_upsert_targets(
    actor: CurrentActor, session: DbSession, payload: TargetBulkUpsertRequest
) -> dict:
    """Bulk upsert targets in a single transaction (Plan Grid Save All).

    Applies each item via the same upsert path as POST /targets (so the
    role gate + natural-key upsert semantics are identical), then commits
    once. Returns the number of rows upserted.
    """
    svc = TargetService(session, actor)
    count = 0
    for t in payload.targets:
        await svc.upsert_target(
            fiscal_year=t.fiscal_year,
            quarter=t.quarter,
            service_offering_id=t.service_offering_id,
            salesperson_user_id=t.salesperson_user_id,
            region_id=t.region_id,
            target_amount=t.target_amount,
            currency=t.currency,
            version=t.version,
            version_label=t.version_label,
        )
        count += 1
    return {"upserted": count}


@router.patch("/targets/{target_id}", response_model=TargetResponse, tags=["targets"])
async def update_target(
    actor: CurrentActor,
    session: DbSession,
    target_id: uuid.UUID,
    payload: TargetUpdateRequest,
) -> TargetResponse:
    """In-place edit of a single target's amount / label (management grid).

    Same down-size approval gate as the re-plan path: a reduction beyond the
    org threshold requires exec / org_admin / super_admin.
    """
    svc = TargetService(session, actor)
    t = await svc.update_target(
        target_id=target_id,
        target_amount=payload.target_amount,
        version_label=payload.version_label,
    )
    return TargetResponse.model_validate(t, from_attributes=True)


@router.delete("/targets/{target_id}", status_code=status.HTTP_204_NO_CONTENT, response_model=None, tags=["targets"])
async def delete_target(
    actor: CurrentActor, session: DbSession, target_id: uuid.UUID
) -> None:
    """Hard-delete a single target row. Role-gated to leadership."""
    svc = TargetService(session, actor)
    await svc.delete_target(target_id=target_id)


@router.post(
    "/targets/clone-from-prior-fiscal",
    status_code=status.HTTP_201_CREATED,
    tags=["targets"],
)
async def clone_from_prior_fiscal(
    actor: CurrentActor,
    session: DbSession,
    payload: CloneFromPriorFiscalRequest,
) -> dict:
    """FR-T-11 — clone all GTM targets from `prior_fiscal_year` into
    `new_fiscal_year` as the starting point for the new fiscal's planning.

    Role-gated to leadership (sales_manager / sales_leader / exec /
    org_admin / super_admin). Idempotent at the natural-key level —
    re-running won't duplicate already-cloned rows.
    """
    svc = ForecastService(session, actor)
    cloned = await svc.clone_from_prior_fiscal(
        payload.prior_fiscal_year, payload.new_fiscal_year
    )
    # `version_label` on the request is accepted for forward-compatibility
    # but the service currently tags rows as `cloned_from_FY<prior>` for
    # audit-trail clarity (V&R Closure FR-T-11). If a custom label is
    # supplied, override the freshly-cloned rows.
    if payload.version_label and cloned > 0:
        from sqlalchemy import update

        from src.models.target_bob_forecast import GtmTarget as _GT

        await session.execute(
            update(_GT)
            .where(_GT.org_id == actor.org_id)
            .where(_GT.fiscal_year == payload.new_fiscal_year)
            .where(_GT.version == 1)
            .where(_GT.version_label == f"cloned_from_FY{payload.prior_fiscal_year}")
            .values(version_label=payload.version_label)
        )
        await session.flush()
    return {"cloned_count": cloned}


@router.post(
    "/targets/{target_id}/new-version",
    response_model=TargetResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["targets"],
)
async def create_new_target_version(
    actor: CurrentActor,
    session: DbSession,
    target_id: uuid.UUID,
    payload: NewVersionRequest,
) -> TargetResponse:
    """FR-T-10 — re-plan an existing GTM target as a new version row.

    Inserts a new row at version=max+1 with the supplied amount and label.
    The latest-version-wins dedup in list_targets (and quarterly_report)
    is what surfaces the new row going forward — the prior versions
    remain for audit / time-travel.

    Role-gated to leadership.
    """
    svc = TargetService(session, actor)
    t = await svc.create_new_version_for_target(
        target_id=target_id,
        new_amount=payload.new_amount,
        version_label=payload.version_label,
    )
    return TargetResponse.model_validate(t, from_attributes=True)


# ---- Forecast ----


@router.get("/forecast/quarterly-report", response_model=QuarterlyForecastResponse)
async def quarterly_report(
    actor: CurrentActor, session: DbSession,
    fiscal_year: Annotated[int, Query(ge=2020, le=2100)],
    quarter: Annotated[int, Query(ge=1, le=4)],
    region_id: Annotated[str | None, Query(
        description=(
            'Narrow to one region. The literal "unassigned" selects the deals '
            "that carry no region."
        ),
    )] = None,
) -> QuarterlyForecastResponse:
    svc = ForecastService(session, actor)
    payload = await svc.quarterly_report(
        fiscal_year=fiscal_year, quarter=quarter,
        # Single-value only (RD §F.2 -- no multi-select, same ruling as
        # Revenue Attainment): the service below selects targets by ONE
        # region, not a list, so this must never hand it one.
        region_id=parse_single_region(region_id, "region_id"),
    )
    return QuarterlyForecastResponse(
        fiscal_year=payload["fiscal_year"],
        quarter=payload["quarter"],
        period_start=payload["period_start"],
        period_end=payload["period_end"],
        rows=[QuarterlyForecastRow(**r) for r in payload["rows"]],
        cumulative=QuarterlyForecastCumulative(**payload["cumulative"]),
        bob_source_note=payload["bob_source_note"],
    )


@router.post("/forecast/recompute", status_code=status.HTTP_200_OK)
async def recompute_forecast(actor: CurrentActor, session: DbSession) -> dict:
    svc = ForecastService(session, actor)
    count = await svc.recompute_all()
    return {"opportunities_recomputed": count}


# ---- SOW attach (close-won validation Phase 1 — manual upload) ----


@router.post("/claim/sow-attach", status_code=status.HTTP_201_CREATED)
async def attach_sow(
    actor: CurrentActor, session: DbSession, body: SowAttachRequest
) -> dict:
    svc = SowService(session, actor)
    sow_id = await svc.attach_manual(
        opportunity_id=body.opportunity_id,
        total_amount=body.total_amount,
        currency=body.currency,
        signed_at_iso=body.signed_at_iso,
        payment_terms=body.payment_terms,
    )
    return {"sow_reference_id": str(sow_id)}
