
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
    sales_user_name: str | None = None
    pre_sales_user_name: str | None = None
    service_offering_name: str | None = None
