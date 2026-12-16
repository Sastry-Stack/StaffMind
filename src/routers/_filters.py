"""Query-param parsing helpers for multi-value ("filter by several values")
list filters.

Follows the existing comma-list convention (see ``src/routers/search.py`` —
``types`` is a "Comma list"): a categorical filter param arrives as a single
string that may contain one value ("closing") or several ("closing,proposing").
Splitting here and applying ``col.in_([...])`` in the service keeps a single
value byte-equivalent to the old ``col == value`` path, so every existing
single-value caller / URL is unchanged.

Kept as plain strings on the wire (not repeated params) because the frontend
axios client has no ``paramsSerializer`` and would otherwise emit ``key[]=``
bracket notation that FastAPI does not parse into a list.
"""
from __future__ import annotations

import uuid
from decimal import Decimal
from typing import TypeVar

from fastapi import HTTPException, status

# The sentinel keeps ONE definition (rule 12) -- the parser that lets it in and
# the query builder that turns it into IS NULL must agree by construction.
from src.services.opportunity_service import UNASSIGNED_REGION_ID

_E = TypeVar("_E")

# Ceilings for INCLUSIVE money-range filter params (``*_min`` / ``*_max``),
# one per column precision. They exist so an oversized number is a 422 from
# FastAPI rather than a 500: without an upper bound the value reaches asyncpg
# and Postgres raises "numeric field overflow" from inside the query, which
# surfaces as a server error for what is really bad input. Same exposure
# ``tests/test_account_revenue_bound.py`` closed for AccountUpdate.
#
# A NUMERIC(p, 2) column holds at most 10**(p-2) - 0.01.
# NUMERIC(14, 2) -- Opportunity.tcv_amount
MONEY_MAX_14_2 = Decimal("999999999999.99")
# NUMERIC(18, 2) -- Lead.estimated_value, Account.public_revenue_usd
MONEY_MAX_18_2 = Decimal("9999999999999999.99")


def parse_csv_enum(raw: str | None, enum_cls: type[_E], field: str) -> list[_E] | None:
    """Parse a comma-separated string into a list of ``enum_cls`` members.

    Returns ``None`` for an absent/blank filter (no WHERE clause). Raises 422 on
    any invalid member so a bad value fails loudly rather than silently matching
    nothing.
    """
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
    """Parse a comma-separated string into a list of trimmed strings (for a
    free-string categorical like a lead source channel). Returns None if empty.
    """
    if raw is None:
        return None
    out = [p.strip() for p in raw.split(",") if p.strip()]
    return out or None


def parse_csv_uuid(raw: str | None, field: str) -> list[uuid.UUID] | None:
    """Parse a comma-separated string into a list of UUIDs (422 on invalid)."""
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
    """Like ``parse_csv_uuid``, but the ONE extra literal ``UNASSIGNED_REGION_ID``
    is a legal value.

    "No region" is a real filter value, not a missing one -- on the production
    book it is the majority of the deals -- and SQL ``IN`` can never express it,
    so it travels as a sentinel string and is translated to ``IS NULL`` exactly
    once, in ``region_filter_condition`` (``services/opportunity_service.py``).
    Without this the by-region breakdown could offer an "unassigned" drill-through
    that answered 422.

    Deliberately a THIRD parser rather than a loosening of ``parse_csv_uuid``:
    that one still guards ``account_id``/``owner_user_id`` on this same route and
    the region params on Accounts / Contacts / Leads / Audit, none of which has an
    unassigned bucket. The sentinel is legal on exactly one param of one route.
    """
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
    """Validate ONE region filter value (a UUID or the ``UNASSIGNED_REGION_ID``
    sentinel) and return it un-listed.

    Some routes narrow to exactly one region by design -- Forecast and the BoB
    cockpit -- because mixed region coverage inflates attainment (numerator
    grows, denominator covers one region: RD §F.2, the same ruling behind
    dropping multi-select on Revenue Attainment). Reuses ``parse_csv_region``
    for the per-value legality check (still 422 on garbage, still accepts the
    sentinel) but a comma-list is itself a 422 here rather than being silently
    narrowed to its first value -- silently accepting one would relitigate a
    decision already made on purpose.
    """
    parsed = parse_csv_region(raw, field)
    if parsed is None:
        return None
    if len(parsed) > 1:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"{field} takes a single region, not a list; got {len(parsed)} values.",
        )
    return parsed[0]
