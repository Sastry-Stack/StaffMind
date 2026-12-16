"""Every route in the application, enumerated from the app object itself.

WHY FROM THE APP OBJECT AND NEVER FROM A REGEX
----------------------------------------------
Finding H-10 is that the existing tenancy tests assert on SOURCE TEXT — they
check that a service module contains the string `apply_region_scope`, not that
a request is actually scoped. A test like that passes for a route that was
deleted, and passes for a route whose decorator was changed, and most
importantly it cannot see a route that was ADDED.

`app.routes` is what FastAPI will actually serve. A route cannot be in the
served application and absent from this list, which is the only property that
makes "every route is covered" a statement rather than a hope.

THE CLASSIFICATION IS THE POINT
-------------------------------
Each route lands in exactly one of three buckets, decided by its flattened
DEPENDENCY TREE rather than by its path:

  platform   — depends on `require_platform_admin`. Operates across tenants by
               design, and is gated on the actor's org carrying `is_platform`,
               a column no API can set.
  anonymous  — resolves no actor at all (neither `get_current_actor` nor
               `get_actor_allow_pending`). There is no actor, so there is no
               tenant to scope to. Every one of these must appear in
               `ANONYMOUS_ALLOWLIST` with a reason.
  tenant     — everything else. These are the routes the isolation matrix
               drives, in both directions.

An unclassifiable route is a FAILURE, not a skip. That is how "a new route
without coverage fails CI" is actually implemented: adding a route that takes
no actor, without justifying it here, breaks the build.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import lru_cache

PLATFORM = "platform"
ANONYMOUS = "anonymous"
TENANT = "tenant"

#: The dependencies that produce an `ActorContext`. BOTH confer an identity and
#: therefore a tenant; they differ only in whether they additionally require
#: that an administrator has approved the principal.
#:
#: `get_actor_allow_pending` exists so a signed-in-but-unapproved person can be
#: TOLD they have no role. It must stay in this set, because a route using it
#: is emphatically not anonymous — it has an actor and is tenant-scoped, and
#: classifying it as anonymous would quietly drop it out of the isolation
#: matrix that drives every tenant route.
ACTOR_DEPENDENCIES: frozenset[str] = frozenset(
    {"get_current_actor", "get_actor_allow_pending"}
)

#: The ONLY routes permitted to skip the approval gate, each with the reason.
#:
#: Every other authenticated route refuses a principal no administrator has
#: granted a role to. These two cannot, and the reasons are narrow on purpose:
#: without `/me` the application cannot discover that it should draw the
#: "ask your administrator" wall, and without `/logout` the person it is drawn
#: for cannot leave.
#:
#: Adding a third entry is a security decision. This list is here to make it
#: one, rather than something that happens because a route was convenient to
#: reach from the wall.
APPROVAL_EXEMPT_ALLOWLIST: dict[str, str] = {
    "GET /api/v1/auth/me":
        "The wall is rendered FROM this answer. Gate it and an unapproved "
        "session is indistinguishable from a broken one. Returns the caller's "
        "own identity and nothing belonging to the business.",
    "POST /api/v1/auth/logout":
        "Somebody held on the wall must be able to end the session. Gating "
        "this strands them in one they can neither use nor leave.",
    "POST /api/v1/auth/me/role-request":
        "The only thing a person on the wall can DO. It grants nothing: it "
        "writes `requested_role` / `requested_role_note` on the caller's own "
        "row, which no authorization path reads, and an administrator still "
        "decides what is granted. Self-scoped by construction — it takes no "
        "user id, so there is no target to tamper with.",
}

#: Routes that legitimately serve without an authenticated actor, each with the
#: reason it cannot have one. A route is not allowed here because it is
#: inconvenient to authenticate — it is allowed because an actor is impossible
#: at that point in the request.
#:
#: The webhook and inbound-lead entries are the load-bearing ones: they ARE
#: authenticated, by a per-tenant shared secret rather than a JWT, and the org
#: comes from the credential (finding C-1's fix). They are listed as anonymous
#: because they carry no `ActorContext`, not because they are unguarded.
ANONYMOUS_ALLOWLIST: dict[str, str] = {
    "POST /api/v1/auth/local-login":
        "Authenticating. There is no actor until this succeeds.",
    "POST /api/v1/auth/register":
        "Creating the account that would be the actor.",
    "POST /api/v1/auth/refresh":
        "Exchanges a refresh cookie; the membership check is inside.",
    "POST /api/v1/auth/forgot-password":
        "Anonymous by necessity — the caller is the person who cannot sign in.",
    "POST /api/v1/auth/reset-password":
        "Keyed by a single-use high-entropy token hash, which IS the credential.",
    "POST /api/v1/auth/sso/start":
        "Begins the IdP handshake; identity is not known yet.",
    "GET /api/v1/auth/sso/callback":
        "Completes the handshake; this is where identity first exists.",
    "GET /api/v1/health":
        "Liveness for the load balancer. Returns no tenant data.",
    "GET /api/v1/health/liveness":
        "Container liveness probe. Must answer before the app can authenticate "
        "anyone, and returns a fixed body.",
    "GET /api/v1/health/readiness":
        "Orchestrator readiness probe. Reports dependency status (database, "
        "cache) and no tenant data; an actor here would make the probe depend "
        "on the thing it is probing.",
    "GET /api/v1/version":
        "Build metadata. No tenant data.",
    "POST /api/v1/leads/from-email":
        "Inbound capture. Authenticated by a per-tenant webhook secret; the "
        "org comes from the credential, never from the body (C-1).",
    "POST /api/v1/leads/from-teams":
        "Inbound capture from Teams. Authenticated by a per-tenant webhook "
        "secret; the org comes from the credential, never from the body (C-1).",
    "POST /api/v1/webhooks/clm":
        "CLM reports a contract executed. Authenticated by the tenant's own "
        "webhook secret, which is what names the org (C-1).",
    "POST /api/v1/webhooks/pmo-actuals":
        "Delivery PMO posts realised revenue. Per-tenant webhook secret names "
        "the org; the body never does (C-1).",
    "POST /api/v1/webhooks/lead-capture":
        "Marketing form posts a lead. Per-tenant webhook secret names the org "
        "(C-1).",
    "POST /api/v1/webhooks/teams-message":
        "Teams bot relays a message. Per-tenant webhook secret names the org "
        "(C-1).",
    "POST /api/v1/webhooks/teams-meeting":
        "Teams posts a finished meeting transcript. Per-tenant webhook secret "
        "names the org (C-1).",
}


@dataclass(frozen=True)
class RouteInfo:
    path: str
    method: str
    endpoint_name: str
    module: str
    kind: str
    deps: frozenset[str] = field(default_factory=frozenset)

    @property
    def key(self) -> str:
        return f"{self.method} {self.path}"

    @property
    def path_params(self) -> tuple[str, ...]:
        return tuple(
            seg[1:-1] for seg in self.path.split("/")
            if seg.startswith("{") and seg.endswith("}")
        )

    @property
    def is_single_resource(self) -> bool:
        """A route addressing ONE row by id — the cross-tenant read shape.

        These are the routes where asking for another tenant's id must answer
        404: not 403, because a 403 confirms the row exists.
        """
        return any(p.endswith("_id") or p == "id" for p in self.path_params)


def _flatten_dependencies(route) -> frozenset[str]:
    names: set[str] = set()
    stack = list(route.dependant.dependencies)
    while stack:
        dep = stack.pop()
        if dep.call is not None:
            names.add(getattr(dep.call, "__name__", repr(dep.call)))
        stack.extend(dep.dependencies)
    return frozenset(names)


def _classify(deps: frozenset[str]) -> str:
    if "require_platform_admin" in deps:
        return PLATFORM
    if not (deps & ACTOR_DEPENDENCIES):
        return ANONYMOUS
    return TENANT


@lru_cache(maxsize=1)
def all_routes() -> tuple[RouteInfo, ...]:
    """Every APIRoute the application serves, classified.

    Cached because building the app is not cheap and nothing here mutates it.
    """
    os.environ.setdefault("TESTING", "1")
    from fastapi.routing import APIRoute

    from src.main import create_app

    out: list[RouteInfo] = []
    for route in create_app().routes:
        if not isinstance(route, APIRoute):
            continue
        deps = _flatten_dependencies(route)
        kind = _classify(deps)
        endpoint = route.endpoint
        for method in sorted(route.methods - {"HEAD", "OPTIONS"}):
            out.append(
                RouteInfo(
                    path=route.path,
                    method=method,
                    endpoint_name=getattr(endpoint, "__name__", "?"),
                    module=getattr(endpoint, "__module__", "?"),
                    kind=kind,
                    deps=deps,
                )
            )
    return tuple(sorted(out, key=lambda r: (r.path, r.method)))


def routes_of(kind: str) -> tuple[RouteInfo, ...]:
    return tuple(r for r in all_routes() if r.kind == kind)
