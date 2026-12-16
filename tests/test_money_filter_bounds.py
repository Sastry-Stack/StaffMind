"""Range filter params are BOUNDED, and bounded to the thing they measure.

Covers both scales the product filters on: MONEY (`tcv_min`, `value_min`,
`revenue_min`, …), whose ceiling comes from the column precision, and
PERCENTAGE (`prob_min`/`prob_max`), which is a real 0..100 range. Confusing the
two is the failure this file exists to prevent: a money ceiling on probability
would accept 5000%, and a percentage ceiling on money would refuse a $200k deal.

Two failure modes this closes, both of which look like a server bug to a user:

1. **No ceiling.** An unbounded ``tcv_min`` reaches asyncpg, Postgres raises
   "numeric field overflow" from inside the query, and a 20-digit typo becomes
   an HTTP 500 for what is plainly bad input. ``tests/test_account_revenue_bound``
   closed the same hole on the WRITE side for ``public_revenue_usd``; these
   params are the read side of it.

2. **A ceiling that drifts from the column.** The constants live in
   ``src/routers/_filters.py`` as ``MONEY_MAX_14_2`` / ``MONEY_MAX_18_2``. If
   someone widens ``Opportunity.tcv_amount`` to NUMERIC(16, 2), a stale ceiling
   silently refuses values the column can now hold. So the expected ceiling is
   DERIVED from the mapped column here, never typed twice.

The route sweep is deliberately structural: it walks every registered route and
requires a ceiling on anything named ``*_min`` / ``*_max``. That way a FOURTH
grid gaining a money filter — or an export route that declares the param but
forgets the ``le`` — fails here instead of in production.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from src.models.account import Account
from src.models.lead import Lead
from src.models.opportunity import Opportunity
from src.routers._filters import MONEY_MAX_14_2, MONEY_MAX_18_2


def _ceiling_for(column) -> Decimal:
    """The largest value a NUMERIC(precision, scale) column can hold."""
    t = column.type
    precision, scale = t.precision, t.scale
    return Decimal(10) ** (precision - scale) - Decimal(10) ** -scale


@pytest.mark.parametrize(
    "column,constant",
    [
        (Opportunity.__table__.c.tcv_amount, MONEY_MAX_14_2),
        # The CLOSED amount (0071) mirrors tcv_amount's precision deliberately
        # -- a figure that fits the estimate must fit the outcome -- so
        # `booked_min`/`booked_max` share its ceiling. Listed separately rather
        # than assumed: if someone widens one column and not the other, the
        # shared constant becomes wrong for one of them and this says which.
        (Opportunity.__table__.c.won_amount, MONEY_MAX_14_2),
        (Lead.__table__.c.estimated_value, MONEY_MAX_18_2),
        (Account.__table__.c.public_revenue_usd, MONEY_MAX_18_2),
    ],
    ids=[
        "opportunity.tcv_amount",
        "opportunity.won_amount",
        "lead.estimated_value",
        "account.public_revenue_usd",
    ],
)
def test_the_ceiling_matches_the_column_it_guards(column, constant):
    assert constant == _ceiling_for(column), (
        f"{column.name} is {column.type!r} but the filter ceiling is {constant}. "
        "Widening a money column means widening its filter ceiling, or the "
        "filter refuses values the column can hold."
    )


def _money_range_params():
    """Every ``*_min`` / ``*_max`` query param on every registered route."""
    from fastapi.routing import APIRoute

    from src.main import create_app

    found = []
    for route in create_app().routes:
        if not isinstance(route, APIRoute):
            continue
        for field in route.dependant.query_params:
            if field.name.endswith(("_min", "_max")):
                found.append((route.path, field.name, field.field_info))
    return found


def test_every_money_range_param_declares_a_floor_and_a_ceiling():
    # Probability is a 0..100 scale, not an amount — it has its own test below.
    params = [p for p in _money_range_params() if not p[1].startswith("prob_")]
    # Three list routes + three export routes, two bounds each -- plus the
    # closed-amount pair on the opportunities list and its export (0071).
    assert len(params) >= 14, f"expected the six routes' bounds, found {params}"

    for path, name, info in params:
        meta = {type(m).__name__: m for m in getattr(info, "metadata", [])}
        ge = getattr(meta.get("Ge"), "ge", None)
        le = getattr(meta.get("Le"), "le", None)
        assert ge == 0, f"{path} {name} has no ge=0 — a negative amount is not a filter"
        assert le in (MONEY_MAX_14_2, MONEY_MAX_18_2), (
            f"{path} {name} has le={le!r}. Every money bound needs a ceiling from "
            "_filters.py, or an oversized number is a 500 instead of a 422."
        )


def test_probability_is_bounded_to_a_real_percentage():
    """prob_min/prob_max are a 0..100 scale, NOT a money ceiling. A money bound
    here would accept 5000% and a percentage bound on money would refuse a
    $200k deal, so the two must not be confused."""
    found = {
        (path, name): info
        for path, name, info in _money_range_params()
        if name.startswith("prob_")
    }
    assert found, "no probability bounds are registered"
    for (path, name), info in found.items():
        meta = {type(m).__name__: m for m in getattr(info, "metadata", [])}
        assert getattr(meta.get("Ge"), "ge", None) == 0, f"{path} {name} needs ge=0"
        assert getattr(meta.get("Le"), "le", None) == 100, (
            f"{path} {name} must cap at 100 — a percentage, not an amount"
        )


def test_the_list_route_and_its_export_agree_on_the_bounds():
    """An export is the list route rendered, so the two must accept the same
    params with the same limits. A ceiling on the list but not the export means
    a number the screen refuses the file accepts."""
    by_route: dict[str, dict[str, object]] = {}
    for path, name, info in _money_range_params():
        meta = {type(m).__name__: m for m in getattr(info, "metadata", [])}
        by_route.setdefault(path, {})[name] = getattr(meta.get("Le"), "le", None)

    pairs = [
        ("/api/v1/opportunities", "/api/v1/exports/opportunities.{fmt}"),
        ("/api/v1/leads", "/api/v1/exports/leads.{fmt}"),
        ("/api/v1/accounts", "/api/v1/exports/accounts.{fmt}"),
    ]
    for list_path, export_path in pairs:
        assert list_path in by_route, f"{list_path} declares no money bounds"
        assert export_path in by_route, f"{export_path} declares no money bounds"
        assert by_route[list_path] == by_route[export_path], (
            f"{list_path} and {export_path} disagree: "
            f"{by_route[list_path]} vs {by_route[export_path]}"
        )
