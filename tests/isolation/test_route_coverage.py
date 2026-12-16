"""Every route is accounted for. No database required — this tier is structural.

WHAT THIS TIER IS FOR
---------------------
The behavioural half of the isolation matrix lives in
`tests/integration/test_isolation_matrix_live.py` and drives real requests. It
is the one that proves isolation. This file is what makes the word "every"
in that sentence true.

Finding H-10: the tenancy tests that existed before this asserted on SOURCE
TEXT — that a module contains the string `apply_region_scope`. Such a test
passes for a deleted route, passes for a renamed one, and cannot see a route
that was added. These assertions read `app.routes`, so a route cannot be served
and invisible here.

The rule that gives it teeth: **an unclassified or unjustified route fails.**
Adding an endpoint that takes no actor, without saying why, breaks the build.
"""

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
    """A guard on the guard.

    Every assertion below is a loop over `all_routes()`. If the enumeration
    silently returned nothing — an import failure swallowed, a changed app
    factory — every one of them would pass while checking nothing. That is the
    exact shape of `enforce_guardrails._enumerate_tenant_tables` returning an
    empty set, which Phase 2 found.
    """
    routes = all_routes()
    assert len(routes) > 250, (
        f"only {len(routes)} routes enumerated; the application serves far "
        "more. The enumeration is broken, and every other test in this file "
        "is passing vacuously."
    )


def test_every_route_is_classified():
    """Three buckets, and nothing outside them."""
    for route in all_routes():
        assert route.kind in (TENANT, PLATFORM, ANONYMOUS), (
            f"{route.key} classified as {route.kind!r}"
        )


def test_every_anonymous_route_is_justified():
    """THE test of this file.

    A route that serves without an authenticated actor is not wrong — seven of
    ours authenticate, five take a per-tenant webhook secret, four return no
    tenant data at all. What would be wrong is one nobody noticed.

    So each must carry a written reason. The failure message names the route
    and tells the author what to do, because the person who trips this is
    adding a feature and has no reason to have read this file first.
    """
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
    """A justification for a route that no longer exists is noise that makes
    the real entries harder to audit."""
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
    """True by construction of `_classify`, asserted anyway.

    If the classifier is ever changed so that something reaches the TENANT
    bucket without resolving an actor, the behavioural matrix would try to
    drive it with a token it ignores and report a pass.
    """
    for route in routes_of(TENANT):
        assert route.deps & ACTOR_DEPENDENCIES, route.key


def test_only_the_named_routes_skip_the_approval_gate():
    """THE drift guard for the approval gate.

    A directory identity that nobody has approved still gets a session — it
    has to, or there is nowhere to tell them they have no role. What keeps
    that session harmless is that `get_current_actor` refuses every route
    carrying business data, which works precisely because essentially every
    authenticated route depends on it.

    `get_actor_allow_pending` is the deliberate exception, and this is what
    stops it spreading. The failure mode it guards against is not malice: it
    is somebody building a feature for the pending screen, finding the gate in
    the way, and reaching for the dependency that makes it go away.
    """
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
    """An exemption for a route that no longer takes it reads as a live hole
    in the gate when somebody audits this file."""
    exempt = {
        r.key for r in all_routes() if "get_actor_allow_pending" in r.deps
    }
    stale = sorted(set(APPROVAL_EXEMPT_ALLOWLIST) - exempt)
    assert not stale, (
        f"APPROVAL_EXEMPT_ALLOWLIST names routes that no longer skip the "
        f"approval gate (or no longer exist): {stale}. Remove them."
    )


def test_the_approval_gate_actually_covers_the_application():
    """A guard on the guard above.

    Both exemption tests pass vacuously if `get_current_actor` stopped being
    the thing nearly every route depends on — if, say, a refactor moved the
    gate somewhere narrower. This asserts the gate's REACH, which is the
    property the whole design rests on: the comment in `core/deps.py` claims
    54 of 59 routers reach it, and that claim is load-bearing.
    """
    gated = [r for r in routes_of(TENANT) if "get_current_actor" in r.deps]
    tenant_total = len(routes_of(TENANT))
    assert tenant_total > 250, tenant_total
    assert len(gated) >= tenant_total - len(APPROVAL_EXEMPT_ALLOWLIST), (
        f"only {len(gated)} of {tenant_total} tenant routes pass through the "
        "approval gate. Every tenant route except the named exemptions must, "
        "or an unapproved session reaches business data."
    )


def test_platform_routes_live_in_their_own_namespace():
    """API-07: platform administration is a separate surface from tenant
    administration, so neither can be reached by guessing the other's path."""
    for route in routes_of(PLATFORM):
        assert route.path.startswith("/api/v1/platform/"), (
            f"{route.key} is platform-gated but sits outside /api/v1/platform/"
        )


def test_nothing_under_the_platform_namespace_is_merely_tenant_gated():
    """The inverse, and the one that matters.

    A route under `/api/v1/platform/` that checks only `get_current_actor`
    would be reachable by any tenant's own administrator. The platform gate is
    role AND an `is_platform` organization; ordinary authentication is not a
    substitute for it.
    """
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
    """A classifier that put everything in one bucket would satisfy every
    other assertion here."""
    assert routes_of(kind), f"no routes classified as {kind}"


def test_the_single_resource_routes_are_found():
    """The behavioural matrix drives these specifically — the shape where
    asking for another tenant's id must answer 404 rather than 403.

    Asserted here so that a change to path-parameter naming cannot quietly
    empty the set the matrix iterates over.
    """
    single = [r for r in routes_of(TENANT) if r.is_single_resource]
    assert len(single) > 80, (
        f"only {len(single)} single-resource routes detected out of "
        f"{len(routes_of(TENANT))} tenant routes. `is_single_resource` has "
        "stopped recognising the path-parameter convention, and the "
        "behavioural matrix is now driving a fraction of what it reports."
    )


def test_every_route_dependency_can_actually_be_resolved():
    """A dependency whose annotation does not resolve is silently demoted.

    THE DEFECT THIS EXISTS FOR. `rate_limit_per_actor` imported `CurrentActor`
    inside its factory. With `from __future__ import annotations` the parameter
    was stored as the STRING "CurrentActor", and FastAPI resolves that with
    `get_type_hints` against the MODULE's globals — where the name was not.
    Resolution failed, FastAPI fell back to treating `actor` as a QUERY
    PARAMETER, and all eight export routes answered

        422  Field required: query.actor

    in the running application. Every one of them. The whole test suite stayed
    green, because the export tests call the router functions directly and
    dependency injection never ran.

    That is the shape of bug this assertion catches: not a wrong answer, but a
    dependency that quietly stopped being one. It runs over every route in the
    application and costs nothing.
    """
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
    """Every callable in a route's flattened dependency tree.

    Reads the app ONCE via the cached accessor. The first draft called
    `create_app()` inside this helper, so running it over 342 routes built the
    application 342 times and the test timed out rather than failing — which
    is its own kind of silent.
    """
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
