"""Sales+Pre-Sales pairing schemas — V&R Closure #2 (FR-T-03).

Backs the /api/v1/sales-pairings router. Iron Rule 4 — schemas are
unaware of org_id; the actor provides it via JWT.
"""

from __future__ import annotations

import uuid

from pydantic import BaseModel


class SalesPairingCreateRequest(BaseModel):
    sales_user_id: uuid.UUID
    pre_sales_user_id: uuid.UUID
    service_offering_id: uuid.UUID


class SalesPairingResponse(BaseModel):
    id: uuid.UUID
    sales_user_id: uuid.UUID
    pre_sales_user_id: uuid.UUID
    service_offering_id: uuid.UUID
    is_active: bool
    # Denormalised display names — populated by the router so the UI does
    # not need a fan-out of user/offering lookups.
    sales_user_name: str | None = None
    pre_sales_user_name: str | None = None
    service_offering_name: str | None = None
