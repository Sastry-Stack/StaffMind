from __future__ import annotations

import uuid
from decimal import Decimal
from typing import TypeVar

from fastapi import HTTPException, status

from src.services.opportunity_service import UNASSIGNED_REGION_ID

_E = TypeVar("_E")

MONEY_MAX_14_2 = Decimal("999999999999.99")
MONEY_MAX_18_2 = Decimal("9999999999999999.99")


def parse_csv_enum(raw: str | None, enum_cls: type[_E], field: str) -> list[_E] | None:
    if raw is None:
        return None
    out: list[_E] = []
    for part in raw.split(","):
        p = part.strip()
        if not p:
            continue
        try:
            out.append(enum_cls(p))  # type: ignore[call-arg]
        except ValueError:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Invalid {field} value: {p!r}",
            )
    return out or None


def parse_csv_str(raw: str | None) -> list[str] | None:
    if raw is None:
        return None
    out = [p.strip() for p in raw.split(",") if p.strip()]
    return out or None


def parse_csv_uuid(raw: str | None, field: str) -> list[uuid.UUID] | None:
    if raw is None:
        return None
    out: list[uuid.UUID] = []
    for part in raw.split(","):
        p = part.strip()
        if not p:
            continue
        try:
            out.append(uuid.UUID(p))
        except ValueError:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Invalid {field} value: {p!r}",
            )
    return out or None

def parse_csv_region(raw: str | None, field: str = "region_id") -> list | None:
    if raw is None:
        return None
    out: list = []
    for part in raw.split(","):
        p = part.strip()
        if not p:
            continue
        if p == UNASSIGNED_REGION_ID:
            out.append(p)
            continue
        try:
            out.append(uuid.UUID(p))
        except ValueError:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Invalid {field} value: {p!r}",
            )
    return out or None


def parse_single_region(raw: str | None, field: str = "region_id") -> uuid.UUID | str | None:
    parsed = parse_csv_region(raw, field)
    if parsed is None:
        return None
    if len(parsed) > 1:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"{field} takes a single region, not a list; got {len(parsed)} values.",
        )
    return parsed[0]
