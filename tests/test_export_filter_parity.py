"""Every filter a list route accepts, its export route accepts too.

WHY THIS IS STRUCTURAL AND NOT BEHAVIOURAL
------------------------------------------
`tests/integration/test_filtered_export_live.py` proves parity by DRIVING a
filter through both paths and comparing rows. That is the right test and it is
thorough — but it can only cover filters somebody thought to write a case for,
and the bug it is guarding against is precisely the one nobody thought about.

It has already happened twice in this file's history:

  * four date windows (`close_date_from/to`, `outcome_from/to`) existed on
    `GET /opportunities` and were MISSING from `export_opportunities`, so a
    KPI-drill view exported more rows than the screen showed. The comment at
    `routers/exports.py:323` records the fix.
  * `date_from`/`date_to` (the Created window) were added to the opportunity
    list and had to be added here in the same change for the same reason.

Both were invisible to the behavioural suite until somebody noticed. A file
that quietly holds MORE rows than the screen is worse than a missing feature:
the user has no reason to doubt it, and in an export that is a disclosure.

So this compares the two SIGNATURES. It cannot be satisfied by remembering.
"""

from __future__ import annotations

import inspect

import pytest

#: Parameters that legitimately differ between a list route and its export.
#: Pagination is the export's job to drain; `fmt`/`columns` are about the file,
#: not about which rows go in it.
_NOT_FILTERS = {
    "actor", "session", "request", "response",
    "page", "page_size",        # the export drains every page
    "fmt", "columns",           # file shape, not row selection
}


def _filters(fn) -> set[str]:
    """The filter names as they appear ON THE WIRE.

    Compared by wire name, not by Python parameter name, because two routes
    legitimately spell the same query parameter differently in code:
    `list_leads` takes `status_` and `list_accounts` takes `account_status`,
    both carrying `Query(alias="status")` to dodge a shadowed import. Comparing
    the Python names would report three false gaps and train whoever hits them
    to add exclusions — which is how a real gap gets excused.

    The annotations are resolved with `get_type_hints(include_extras=True)`
    rather than read off `inspect.signature`, because every router module uses
    `from __future__ import annotations`, so the raw annotation is the STRING
    "Annotated[...]" and carries no `Query` object to read an alias from.
    """
    import typing

    hints = typing.get_type_hints(fn, include_extras=True)
    out: set[str] = set()
    for name in inspect.signature(fn).parameters:
        if name in _NOT_FILTERS:
            continue
        wire = name
        for meta in getattr(hints.get(name), "__metadata__", ()):
            alias = getattr(meta, "alias", None)
            if alias:
                wire = alias
        out.add(wire)
    return out


def _pairs():
    from src.routers.accounts import list_accounts
    from src.routers.contacts import list_contacts
    from src.routers.exports import (
        export_accounts,
        export_contacts,
        export_leads,
        export_opportunities,
    )
    from src.routers.leads import list_leads
    from src.routers.opportunities import list_opportunities

    return [
        ("accounts", list_accounts, export_accounts),
        ("contacts", list_contacts, export_contacts),
        ("leads", list_leads, export_leads),
        ("opportunities", list_opportunities, export_opportunities),
    ]


@pytest.mark.parametrize("entity", [p[0] for p in _pairs()])
def test_the_export_accepts_every_filter_the_list_accepts(entity):
    """THE assertion.

    A filter the list takes and the export drops does not narrow the file —
    it WIDENS it, silently, relative to what the user is looking at.
    """
    _, list_fn, export_fn = next(p for p in _pairs() if p[0] == entity)
    missing = sorted(_filters(list_fn) - _filters(export_fn))
    assert not missing, (
        f"`{export_fn.__name__}` is missing filters that `{list_fn.__name__}` "
        f"accepts: {missing}\n\n"
        "The grid sends one filter state to BOTH the fetch and the export, so "
        "a parameter only the list understands is dropped on the export path "
        "and the downloaded file contains MORE rows than the screen showed. "
        "Add the parameter here and forward it in the `filters` dict."
    )


@pytest.mark.parametrize("entity", [p[0] for p in _pairs()])
def test_the_export_invents_no_filter_of_its_own(entity):
    """The other direction, which is a subtler problem.

    A filter only the EXPORT understands cannot be reached from the grid, so
    it is either dead or — worse — a way to pull a set of rows that no screen
    can show, which is exactly what the export audit row exists to make
    attributable.
    """
    _, list_fn, export_fn = next(p for p in _pairs() if p[0] == entity)
    extra = sorted(_filters(export_fn) - _filters(list_fn))
    assert not extra, (
        f"`{export_fn.__name__}` accepts filters `{list_fn.__name__}` does "
        f"not: {extra}. An export must be the list route rendered, not a "
        "second query surface."
    )


@pytest.mark.parametrize("entity", [p[0] for p in _pairs()])
def test_every_accepted_filter_is_actually_FORWARDED(entity):
    """Accepting a parameter is not the same as using it.

    THE HOLE THIS CLOSES, found the hour the signature check above was
    written: `export_opportunities` builds a `filters` dict AND, separately,
    calls `list_opportunities` through a lambda. The dict feeds the audit row;
    the LAMBDA fetches the rows. Adding a parameter to the signature and the
    dict but not the lambda leaves the export accepting a filter, recording it
    in the audit trail as though it applied, and returning unfiltered rows.

    Signature parity cannot see that — it is the most convincing possible
    version of the bug, because the audit log would claim the filter was used.
    So this reads the source of the export function and asserts every filter
    it accepts is also passed through to the list call.
    """
    import inspect as _i

    _, _, export_fn = next(p for p in _pairs() if p[0] == entity)
    src = _i.getsource(export_fn)
    # The forwarding call is the `lambda **p: list_<entity>(...)` block.
    start = src.find("lambda **p:")
    assert start != -1, f"{export_fn.__name__}: no list-forwarding lambda found"
    end = src.find('"""', start) if False else src.find("\n        ),", start)
    call = src[start:end if end != -1 else len(src)]

    unforwarded = sorted(
        name for name in _filters(export_fn)
        # Compare by the PARAMETER name as written in the call, not the wire
        # name: the call site uses Python names (`status_=status`).
        if f"{name}=" not in call and f"={name}" not in call
    )
    assert not unforwarded, (
        f"`{export_fn.__name__}` accepts these filters but never passes them "
        f"to the list call: {unforwarded}\n\n"
        "They are almost certainly in the `filters` dict (which only feeds the "
        "export.generated audit row), so the download is UNFILTERED while the "
        "audit trail records that a filter was applied."
    )


def test_the_pairs_are_actually_resolvable():
    """A guard on the guard: if an import broke, every test above would pass
    over an empty set."""
    pairs = _pairs()
    assert len(pairs) == 4
    for name, list_fn, export_fn in pairs:
        assert _filters(list_fn), f"{name}: no filters detected on the list route"
        assert _filters(export_fn), f"{name}: no filters detected on the export"


def test_the_opportunity_created_window_is_on_both():
    """The specific regression this file was added alongside.

    Named explicitly as well as covered generically, so a failure points at
    the change that caused it rather than at a set difference.
    """
    from src.routers.exports import export_opportunities
    from src.routers.opportunities import list_opportunities

    for fn in (list_opportunities, export_opportunities):
        params = inspect.signature(fn).parameters
        assert "date_from" in params, fn.__name__
        assert "date_to" in params, fn.__name__
