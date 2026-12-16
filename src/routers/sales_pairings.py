"""Sales+Pre-Sales pairing routes — V&R Closure #2 (FR-T-03 Must).

Spec: V&R Table 9 row 3 — visibility/attribution at the service-offering
level. Iron Rule 4 — every read/write is org + role gated inside the
service layer.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, status
from sqlalchemy import select

from src.core.deps import CurrentActor, DbSession
from src.models.sales_pairing import SalesPairing
from src.models.service_offering import ServiceOffering
from src.models.user import User
from src.schemas.sales_pairing import (
    SalesPairingCreateRequest,
    SalesPairingResponse,
)
from src.services.sales_pairing_service import SalesPairingService

router = APIRouter(prefix="/api/v1/sales-pairings", tags=["sales-pairings"])


async def _hydrate(
    session, pairings: list[SalesPairing]
) -> list[SalesPairingResponse]:
    """Resolve user + offering display names in one round trip each."""
    user_ids: set[uuid.UUID] = set()
    so_ids: set[uuid.UUID] = set()
    for p in pairings:
        user_ids.add(p.sales_user_id)
        user_ids.add(p.pre_sales_user_id)
        so_ids.add(p.service_offering_id)

    user_names: dict[uuid.UUID, str] = {}
    if user_ids:
        rows = (
            await session.execute(
                select(User.id, User.first_name, User.last_name).where(
                    User.id.in_(user_ids)
                )
            )
        ).all()
        for uid, fn, ln in rows:
            user_names[uid] = (f"{fn or ''} {ln or ''}".strip()) or str(uid)

    so_names: dict[uuid.UUID, str] = {}
    if so_ids:
        rows = (
            await session.execute(
                select(ServiceOffering.id, ServiceOffering.name).where(
                    ServiceOffering.id.in_(so_ids)
                )
            )
        ).all()
        so_names = {soid: name for soid, name in rows}

    return [
        SalesPairingResponse(
            id=p.id,
            sales_user_id=p.sales_user_id,
            pre_sales_user_id=p.pre_sales_user_id,
            service_offering_id=p.service_offering_id,
            is_active=p.is_active,
            sales_user_name=user_names.get(p.sales_user_id),
            pre_sales_user_name=user_names.get(p.pre_sales_user_id),
            service_offering_name=so_names.get(p.service_offering_id),
        )
        for p in pairings
    ]


@router.get("", response_model=list[SalesPairingResponse])
async def list_sales_pairings(
    actor: CurrentActor, session: DbSession
) -> list[SalesPairingResponse]:
    """List pairings visible to the actor (Iron Rule 4 via service)."""
    svc = SalesPairingService(session, actor)
    rows = await svc.list_all()
    return await _hydrate(session, rows)


@router.post(
    "",
    response_model=SalesPairingResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_sales_pairing(
    actor: CurrentActor,
    session: DbSession,
    payload: SalesPairingCreateRequest,
) -> SalesPairingResponse:
    """Create or upsert a pairing. Role-gated to sales_manager+."""
    svc = SalesPairingService(session, actor)
    pairing = await svc.create(
        sales_user_id=payload.sales_user_id,
        pre_sales_user_id=payload.pre_sales_user_id,
        service_offering_id=payload.service_offering_id,
    )
    result = await _hydrate(session, [pairing])
    return result[0]


@router.patch(
    "/{pairing_id}/deactivate",
    response_model=SalesPairingResponse,
)
async def deactivate_sales_pairing(
    actor: CurrentActor,
    session: DbSession,
    pairing_id: uuid.UUID,
) -> SalesPairingResponse:
    """Soft-deactivate a pairing. Role-gated to sales_manager+."""
    svc = SalesPairingService(session, actor)
    pairing = await svc.deactivate(pairing_id)
    result = await _hydrate(session, [pairing])
    return result[0]
