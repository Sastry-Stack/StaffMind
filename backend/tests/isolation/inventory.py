
from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import lru_cache

PLATFORM = "platform"
ANONYMOUS = "anonymous"
TENANT = "tenant"

ACTOR_DEPENDENCIES: frozenset[str] = frozenset(
    {"get_current_actor", "get_actor_allow_pending"}
)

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
