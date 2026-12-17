
from __future__ import annotations

from functools import lru_cache

import pytest

from tests.isolation.inventory import (
    ACTOR_DEPENDENCIES,
    ANONYMOUS,
    ANONYMOUS_ALLOWLIST,
    APPROVAL_EXEMPT_ALLOWLIST,
    PLATFORM,
    TENANT,
    all_routes,
    routes_of,
)


def test_the_application_actually_has_routes():
    routes = all_routes()
    assert len(routes) > 250, (
        f"only {len(routes)} routes enumerated; the application serves far "
        "more. The enumeration is broken, and every other test in this file "
        "is passing vacuously."
    )


def test_every_route_is_classified():
    for route in all_routes():
        assert route.kind in (TENANT, PLATFORM, ANONYMOUS), (
            f"{route.key} classified as {route.kind!r}"
        )


def test_every_anonymous_route_is_justified():
    unjustified = [
        r.key for r in routes_of(ANONYMOUS) if r.key not in ANONYMOUS_ALLOWLIST
    ]
    assert not unjustified, (
        "These routes serve without an authenticated actor and nothing says "
        f"why: {unjustified}\n\n"
        "If that is deliberate, add each to ANONYMOUS_ALLOWLIST in "
        "tests/isolation/inventory.py with the reason an actor is impossible "
        "there — not merely inconvenient. If it is not deliberate, the route "
        "is missing `CurrentActor` and is serving tenant data to anyone."
    )


def test_the_allowlist_has_no_stale_entries():
    live = {r.key for r in routes_of(ANONYMOUS)}
    stale = sorted(set(ANONYMOUS_ALLOWLIST) - live)
    assert not stale, (
        f"ANONYMOUS_ALLOWLIST justifies routes that are no longer anonymous "
        f"(or no longer exist): {stale}. Remove them."
    )


def test_every_justification_actually_says_something():
    for key, reason in ANONYMOUS_ALLOWLIST.items():
        assert len(reason.strip()) > 20, f"{key}: the reason is not a reason"


def test_every_tenant_route_resolves_an_actor():
    for route in routes_of(TENANT):
        assert route.deps & ACTOR_DEPENDENCIES, route.key


def test_only_the_named_routes_skip_the_approval_gate():
    exempt = {
        r.key for r in all_routes() if "get_actor_allow_pending" in r.deps
    }
    unjustified = sorted(exempt - set(APPROVAL_EXEMPT_ALLOWLIST))
    assert not unjustified, (
        "These routes skip the approval gate and nothing says why: "
        f"{unjustified}\n\n"
        "A route using `get_actor_allow_pending` serves a principal NO "
        "ADMINISTRATOR HAS GRANTED A ROLE TO. If that is genuinely required, "
        "add it to APPROVAL_EXEMPT_ALLOWLIST in tests/isolation/inventory.py "
        "with the reason — and be sure it returns nothing belonging to the "
        "business. If it is not required, use `CurrentActor` instead."
    )


def test_the_approval_exemption_list_has_no_stale_entries():
    exempt = {
        r.key for r in all_routes() if "get_actor_allow_pending" in r.deps
    }
    stale = sorted(set(APPROVAL_EXEMPT_ALLOWLIST) - exempt)
    assert not stale, (
        f"APPROVAL_EXEMPT_ALLOWLIST names routes that no longer skip the "
        f"approval gate (or no longer exist): {stale}. Remove them."
    )


def test_the_approval_gate_actually_covers_the_application():
    gated = [r for r in routes_of(TENANT) if "get_current_actor" in r.deps]
    tenant_total = len(routes_of(TENANT))
    assert tenant_total > 250, tenant_total
    assert len(gated) >= tenant_total - len(APPROVAL_EXEMPT_ALLOWLIST), (
        f"only {len(gated)} of {tenant_total} tenant routes pass through the "
        "approval gate. Every tenant route except the named exemptions must, "
        "or an unapproved session reaches business data."
    )


def test_platform_routes_live_in_their_own_namespace():
    for route in routes_of(PLATFORM):
        assert route.path.startswith("/api/v1/platform/"), (
            f"{route.key} is platform-gated but sits outside /api/v1/platform/"
        )


def test_nothing_under_the_platform_namespace_is_merely_tenant_gated():
    leaked = [
        r.key for r in all_routes()
        if r.path.startswith("/api/v1/platform/") and r.kind != PLATFORM
    ]
    assert not leaked, (
        f"These sit under /api/v1/platform/ without require_platform_admin: "
        f"{leaked}. Any tenant admin could reach them."
    )


@pytest.mark.parametrize("kind", [TENANT, PLATFORM, ANONYMOUS])
def test_each_bucket_is_non_empty(kind):
    assert routes_of(kind), f"no routes classified as {kind}"


def test_the_single_resource_routes_are_found():
    single = [r for r in routes_of(TENANT) if r.is_single_resource]
    assert len(single) > 80, (
        f"only {len(single)} single-resource routes detected out of "
        f"{len(routes_of(TENANT))} tenant routes. `is_single_resource` has "
        "stopped recognising the path-parameter convention, and the "
        "behavioural matrix is now driving a fraction of what it reports."
    )


def test_every_route_dependency_can_actually_be_resolved():
    import typing

    broken: list[str] = []
    for route in all_routes():
        for callable_ in _dependency_callables(route):
            try:
                typing.get_type_hints(callable_, include_extras=True)
            except Exception as exc:  # noqa: BLE001 - reporting, not handling
                broken.append(
                    f"{route.key} -> "
                    f"{getattr(callable_, '__name__', callable_)}: "
                    f"{type(exc).__name__}: {exc}"
                )

    assert not broken, (
        "These dependency callables have annotations FastAPI cannot resolve. "
        "It does not raise — it demotes the parameter to a query field, and "
        "the route starts answering 422 for a field no caller ever sends:\n  "
        + "\n  ".join(sorted(set(broken)))
    )


def _dependency_callables(route):
    for r in _api_routes():
        if r.path != route.path or route.method not in r.methods:
            continue
        stack = list(r.dependant.dependencies)
        seen: set[int] = set()
        while stack:
            dep = stack.pop()
            if dep.call is not None and id(dep.call) not in seen:
                seen.add(id(dep.call))
                yield dep.call
            stack.extend(dep.dependencies)
        return


@lru_cache(maxsize=1)
def _api_routes():
    import os

    os.environ.setdefault("TESTING", "1")
    from fastapi.routing import APIRoute

    from src.main import create_app

    return tuple(r for r in create_app().routes if isinstance(r, APIRoute))
