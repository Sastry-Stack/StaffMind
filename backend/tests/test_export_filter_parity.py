
from __future__ import annotations

import inspect

import pytest

_NOT_FILTERS = {
    "actor", "session", "request", "response",
    "page", "page_size",
    "fmt", "columns",
}


def _filters(fn) -> set[str]:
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
    _, list_fn, export_fn = next(p for p in _pairs() if p[0] == entity)
    extra = sorted(_filters(export_fn) - _filters(list_fn))
    assert not extra, (
        f"`{export_fn.__name__}` accepts filters `{list_fn.__name__}` does "
        f"not: {extra}. An export must be the list route rendered, not a "
        "second query surface."
    )


@pytest.mark.parametrize("entity", [p[0] for p in _pairs()])
def test_every_accepted_filter_is_actually_FORWARDED(entity):
    import inspect as _i

    _, _, export_fn = next(p for p in _pairs() if p[0] == entity)
    src = _i.getsource(export_fn)
    start = src.find("lambda **p:")
    assert start != -1, f"{export_fn.__name__}: no list-forwarding lambda found"
    end = src.find('"""', start) if False else src.find("\n        ),", start)
    call = src[start:end if end != -1 else len(src)]

    unforwarded = sorted(
        name for name in _filters(export_fn)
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
    pairs = _pairs()
    assert len(pairs) == 4
    for name, list_fn, export_fn in pairs:
        assert _filters(list_fn), f"{name}: no filters detected on the list route"
        assert _filters(export_fn), f"{name}: no filters detected on the export"


def test_the_opportunity_created_window_is_on_both():
    from src.routers.exports import export_opportunities
    from src.routers.opportunities import list_opportunities

    for fn in (list_opportunities, export_opportunities):
        params = inspect.signature(fn).parameters
        assert "date_from" in params, fn.__name__
        assert "date_to" in params, fn.__name__
