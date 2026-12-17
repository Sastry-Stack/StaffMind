
from __future__ import annotations

import uuid
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from typing import Any

from sqlalchemy import select

DEFAULT_MAX_BUCKETS = 50

NO_VALUE = "(none)"

_CENT = Decimal("0.01")


@dataclass(frozen=True)
class SummaryDimension:

    expr: Callable[[], Any]
    labels: str | None = None
    cite_kind: str | None = None
    order: tuple[str, ...] = ()
    null_label: str = NO_VALUE


@dataclass
class Bucket:

    key: Any
    currency: str | None
    count: int
    value: Decimal
    weighted: Decimal | None = None
    booked: Decimal | None = None
    won_count: int = 0


def bucket_label(key: Any) -> str:
    if key is None:
        return NO_VALUE
    if isinstance(key, Enum):
        return str(key.value)
    if isinstance(key, datetime | date):
        return key.strftime("%Y-%m")
    return str(key)


async def resolve_bucket_labels(
    session: Any, *, kind: str, ids: Iterable[Any], org_id: uuid.UUID
) -> dict[uuid.UUID, str]:
    wanted = [i for i in ids if isinstance(i, uuid.UUID)]
    if not wanted:
        return {}
    if kind == "account":
        from src.models.account import Account

        rows = await session.execute(
            select(Account.id, Account.name)
            .where(Account.org_id == org_id)
            .where(Account.id.in_(wanted))
        )
        return {i: n for i, n in rows.all()}
    if kind == "user":
        from src.models.user import User

        rows = await session.execute(
            select(User.id, User.first_name, User.last_name)
            .where(User.org_id == org_id)
            .where(User.id.in_(wanted))
        )
        return {
            i: (f"{first or ''} {last or ''}".strip() or NO_VALUE)
            for i, first, last in rows.all()
        }
    if kind == "region":
        from src.models.region import Region

        rows = await session.execute(
            select(Region.id, Region.name)
            .where(Region.org_id == org_id)
            .where(Region.id.in_(wanted))
        )
        return {i: n for i, n in rows.all()}
    if kind == "offering":
        from src.models.service_offering import ServiceOffering

        rows = await session.execute(
            select(ServiceOffering.id, ServiceOffering.name)
            .where(ServiceOffering.org_id == org_id)
            .where(ServiceOffering.id.in_(wanted))
        )
        return {i: n for i, n in rows.all()}
    raise ValueError(f"no label resolver for {kind!r}")


def _money(v: Decimal | None) -> str:
    return str((v or Decimal("0")).quantize(_CENT))


def assemble_summary(
    buckets: Iterable[Bucket],
    *,
    group_by: str,
    dimension: SummaryDimension,
    labels: Mapping[uuid.UUID, str] | None = None,
    max_buckets: int = DEFAULT_MAX_BUCKETS,
    measure: str = "value",
    weighted_measure: str | None = None,
    booked_measure: str | None = None,
    bucket_noun: str = "groups",
) -> dict[str, Any]:
    labels = labels or {}
    merged: dict[Any, dict[str, Any]] = {}
    for b in buckets:
        entry = merged.setdefault(
            b.key,
            {
                "count": 0,
                "won_count": 0,
                "by_ccy": {},
                "weighted_by_ccy": {},
                "booked_by_ccy": {},
            },
        )
        entry["count"] += int(b.count or 0)
        entry["won_count"] += int(b.won_count or 0)
        ccy = b.currency.upper() if b.currency else NO_VALUE
        entry["by_ccy"][ccy] = entry["by_ccy"].get(ccy, Decimal("0")) + (
            b.value or Decimal("0")
        )
        if b.weighted is not None:
            entry["weighted_by_ccy"][ccy] = (
                entry["weighted_by_ccy"].get(ccy, Decimal("0")) + b.weighted
            )
        if b.booked is not None:
            entry["booked_by_ccy"][ccy] = (
                entry["booked_by_ccy"].get(ccy, Decimal("0")) + b.booked
            )

    total_count = sum(e["count"] for e in merged.values())
    total_won = sum(e["won_count"] for e in merged.values())
    total_by_ccy: dict[str, Decimal] = {}
    total_weighted_by_ccy: dict[str, Decimal] = {}
    total_booked_by_ccy: dict[str, Decimal] = {}
    for entry in merged.values():
        for ccy, amount in entry["by_ccy"].items():
            total_by_ccy[ccy] = total_by_ccy.get(ccy, Decimal("0")) + amount
        for ccy, amount in entry["weighted_by_ccy"].items():
            total_weighted_by_ccy[ccy] = (
                total_weighted_by_ccy.get(ccy, Decimal("0")) + amount
            )
        for ccy, amount in entry["booked_by_ccy"].items():
            total_booked_by_ccy[ccy] = (
                total_booked_by_ccy.get(ccy, Decimal("0")) + amount
            )

    labelled: list[tuple[str, Any, dict[str, Any]]] = []
    for key, entry in merged.items():
        if key is None:
            label = dimension.null_label
        elif isinstance(key, uuid.UUID):
            label = labels.get(key) or bucket_label(key)
        else:
            label = bucket_label(key)
        labelled.append((label, key, entry))

    labelled.sort(key=lambda t: (-t[2]["count"], t[0]))
    kept = labelled[: max(1, max_buckets)]
    if dimension.order:
        rank = {v: i for i, v in enumerate(dimension.order)}
        kept.sort(key=lambda t: (rank.get(t[0], len(rank)), t[0]))

    rows: list[dict[str, Any]] = []
    for label, key, entry in kept:
        row: dict[str, Any] = {"bucket": label, "count": entry["count"]}
        if isinstance(key, uuid.UUID):
            row["bucket_id"] = str(key)
            if dimension.cite_kind:
                row["cite"] = f"{dimension.cite_kind}:{key}"
        row[f"{measure}_by_currency"] = {
            c: _money(v) for c, v in sorted(entry["by_ccy"].items())
        }
        if weighted_measure and entry["weighted_by_ccy"]:
            row[f"{weighted_measure}_by_currency"] = {
                c: _money(v) for c, v in sorted(entry["weighted_by_ccy"].items())
            }
        if booked_measure and entry["won_count"]:
            row["won_count"] = entry["won_count"]
            row[f"{booked_measure}_by_currency"] = {
                c: _money(v) for c, v in sorted(entry["booked_by_ccy"].items())
            }
        rows.append(row)

    currencies = sorted(total_by_ccy)
    out: dict[str, Any] = {
        "group_by": group_by,
        "rows": rows,
        "bucket_count": len(merged),
        "basis": "full population, grouped in the database",
        "totals": {
            "count": total_count,
            f"{measure}_by_currency": {
                c: _money(v) for c, v in sorted(total_by_ccy.items())
            },
        },
        "currencies": currencies,
    }
    if weighted_measure and total_weighted_by_ccy:
        out["totals"][f"{weighted_measure}_by_currency"] = {
            c: _money(v) for c, v in sorted(total_weighted_by_ccy.items())
        }
    if booked_measure and total_won:
        out["totals"]["won_count"] = total_won
        out["totals"][f"{booked_measure}_by_currency"] = {
            c: _money(v) for c, v in sorted(total_booked_by_ccy.items())
        }
    if len([c for c in currencies if c != NO_VALUE]) > 1:
        out["fx_note"] = (
            "Amounts are reported per currency and are NOT converted or added "
            "together. For an FX-converted total see Revenue Attainment."
        )
    if len(merged) > len(rows):
        out["truncated"] = True
        out["note"] = (
            f"Showing the {len(rows)} largest of {len(merged):,} {bucket_noun}. "
            f"The totals above cover all {len(merged):,}."
        )
    return out
