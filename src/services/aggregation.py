"""Shared plumbing for service-level aggregates.

``OpportunityService.summarize`` and ``LeadService.summarize`` group a SCOPED,
FILTERED population in SQL and hand the resulting buckets here to be labelled,
ordered, capped and totalled. One home so the two cannot drift apart: the same
FX law, the same truncation disclosure, the same row shape.

**No revenue formula lives here** (rule 5). Money is summed only WITHIN one
currency — the callers group by currency and this module keeps the currencies
apart, reporting each separately and saying so. Converting or adding across
them belongs to ``FxRateService`` and the Formula Library; the weighting
formula is consumed from ``revenue_formulas``, never re-derived.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from typing import Any

from sqlalchemy import select

#: How many buckets a summary returns before it declares truncation. Not a
#: storage limit — past a few dozen rows a breakdown stops being an answer and
#: becomes a table the reader has to re-aggregate themselves. The full bucket
#: COUNT and the full-population TOTALS are always reported alongside, so a
#: capped summary never understates the whole the way the old 2,000-row fetch
#: did (D26): the cap here hides rows, it never hides magnitude.
DEFAULT_MAX_BUCKETS = 50

#: The label for a group key that is NULL — no account, no close date, no
#: currency set. Rendered as its own bucket rather than dropped, because "17
#: deals have no expected close date" is an answer, and silently omitting them
#: would make every other bucket look like a larger share than it is.
NO_VALUE = "(none)"

_CENT = Decimal("0.01")


@dataclass(frozen=True)
class SummaryDimension:
    """One thing a population may be grouped by."""

    #: Builds the SQL expression to GROUP BY. A callable because the services
    #: import their model columns lazily.
    expr: Callable[[], Any]
    #: Which record table labels the key, when the bucket IS a record
    #: ("account" / "user" / "region" / "offering"). None ⇒ the key labels
    #: itself: an enum value, a currency code, a month.
    labels: str | None = None
    #: The citation kind whose route opens the bucket's record. Set ONLY where
    #: the id identifies what that route opens — the rule D28 was written for.
    cite_kind: str | None = None
    #: Natural row order for a small closed set: a stage machine reads in stage
    #: order, never in size order. Empty ⇒ ordered by size, largest first.
    order: tuple[str, ...] = ()
    #: What a NULL key means on THIS dimension. A deal with no close_outcome is
    #: "open", not "(none)" — the absence is the answer, and naming it "(none)"
    #: would read as missing data.
    null_label: str = NO_VALUE


@dataclass
class Bucket:
    """One (group key x currency) aggregate row, straight from SQL."""

    key: Any
    currency: str | None
    count: int
    value: Decimal
    weighted: Decimal | None = None
    #: What the WON deals in this bucket actually closed at (RD §H) — a
    #: different number from `value`, which is the pursuit estimate. A won deal
    #: that captured a real amount books that amount; summing the estimate
    #: instead would answer "what did we win" with what we hoped to win.
    booked: Decimal | None = None
    #: How many of the bucket's records are won. `booked` is only reported when
    #: this is non-zero, so a pipeline breakdown never grows a closed-amount
    #: column of zeroes.
    won_count: int = 0


def bucket_label(key: Any) -> str:
    """The human name for a group key that labels itself."""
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
    """Name the records a set of bucket keys point at.

    Read in ONE statement per summary rather than per row. These ids came out
    of a population the caller already scoped, so reading their names leaks
    nothing the list they came from does not already show — a grid displays
    every one of these names in its Account column.
    """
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
        # Phase 11: regions are org-scoped. This branch used to carry the
        # comment "no org_id column to filter on" while every sibling branch
        # filtered on the `org_id` this function already receives.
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
    """Turn (key x currency) SQL aggregates into one honest summary payload.

    Every number here is over the FULL scoped population: the database did the
    grouping, so ``totals`` and ``bucket_count`` describe everything that
    matched, and ``truncated`` only ever means "there are more ROWS than are
    printed" — never "the numbers are a sample".
    """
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

    # Totals span EVERY bucket, including the ones the cap is about to drop.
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

    # Size order decides WHICH buckets survive the cap, always — keeping the
    # largest is the only defensible basis for dropping rows. A dimension with
    # a natural order then gets that order back for the survivors, so a stage
    # breakdown still reads qualifying → closing rather than biggest-first.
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
