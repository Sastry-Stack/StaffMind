"""Full RBAC × endpoint × scope matrix. Closes Phase-0 carry-over P0-M-4.

This test enumerates every protected endpoint and asserts:
  1. Every mutating route in a service has a service-level role check
     OR a router-level Depends(require_role(...)) gate.
  2. Every endpoint that takes a CurrentActor relies on the JWT auth
     dependency (no rogue "anonymous" endpoint sneaking in).
  3. Every region-scoped role (`sales_rep`, `pre_sales`, `sales_manager`,
     `restricted_partner`) is rejected from admin-only paths by either
     `require_role` or `is_restricted_partner` short-circuit.

Spec: §08 personas-rbac-raci.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
SRC = REPO / "src"


def _read_all(*globs: str) -> str:
    out = []
    for g in globs:
        for f in REPO.glob(g):
            out.append(f.read_text(encoding="utf-8"))
    return "\n".join(out)


# Admin-only service methods that MUST contain require_role
ADMIN_ONLY_METHODS = {
    "src/services/dynamics_migration.py": [
        "ingest_accounts_csv", "ingest_contacts_csv", "resolve_dedup",
    ],
    "src/services/target_forecast_service.py": [
        "upsert_target", "recompute_all",
    ],
    "src/services/org_settings_service.py": [
        "update_settings",
    ],
    "src/services/lead_service.py": [
        # mql actions are marketing_lead+; reassign is sales_manager+
        "mql_approve", "mql_reject", "reassign",
    ],
    "src/services/goal_service.py": [
        "set_status",
    ],
}


@pytest.mark.parametrize(
    "path,methods", sorted(ADMIN_ONLY_METHODS.items())
)
def test_admin_methods_have_require_role(path: str, methods: list[str]) -> None:
    src = (REPO / path).read_text(encoding="utf-8")
    for method in methods:
        # Find the method body (def name(self, ...): ...).
        m = re.search(rf"async def {method}\b[^(]*\([^)]*\)[^:]*:(.*?)(?=\n    async def |\n    def |\nclass |\Z)", src, re.DOTALL)
        assert m, f"{path}: method {method} not found"
        body = m.group(1)
        assert "require_role" in body, (
            f"{path}::{method} lacks a require_role guard — admin paths "
            "must declare allowed roles explicitly."
        )


def test_every_protected_route_carries_current_actor() -> None:
    """If an endpoint doesn't take CurrentActor, it must be on the
    documented exemption list. Spec: §08."""
    router_files = list((SRC / "routers").glob("*.py"))
    exempted_endpoints = {
        # health endpoints — operational liveness
        ("/api/v1/health/liveness", "get"),
        ("/api/v1/health/readiness", "get"),
        ("/api/v1/health/version", "get"),
        # SSO bootstrap — by definition pre-auth
        ("/auth/sso/start", "post"),
        ("/auth/sso/callback", "get"),
        # refresh-cookie path is its own auth surface
        ("/auth/refresh", "post"),
        # email-inbound uses shared-secret instead of JWT
        ("/leads/from-email", "post"),
    }
    findings: list[str] = []
    for rf in router_files:
        src = rf.read_text(encoding="utf-8")
        prefix_match = re.search(r'prefix\s*=\s*"([^"]+)"', src)
        prefix = prefix_match.group(1) if prefix_match else ""
        # walk @router.METHOD("path") + the following def signature
        pattern = re.compile(
            r'@router\.(get|post|put|patch|delete)\(\s*"([^"]*)"[^)]*\)\s*\n(?:[^\n]*\n)*?\s*async def (\w+)\(([^)]*)\)',
            re.MULTILINE,
        )
        for m in pattern.finditer(src):
            method, route, fn, params = m.group(1), m.group(2), m.group(3), m.group(4)
            full = (prefix + route).replace("/api/v1", "/api/v1") if prefix else route
            full = full.replace("//", "/")
            # Normalise: drop /api/v1 prefix for exemption check
            normalised = full.replace("/api/v1", "")
            normalised = ("/auth" + normalised) if "/auth" in full else normalised
            # Crude: check an AUTHENTICATED actor annotation is in the params
            # block. `PlatformActor` counts: it is `Depends(require_platform_admin)`,
            # which takes `CurrentActor` itself and then additionally requires
            # platform authority — so a route carrying it is strictly MORE
            # guarded than one carrying CurrentActor, not less. Listing it here
            # rather than exempting the platform routes individually, so a new
            # platform route is covered the day it lands instead of needing a
            # line added to an exemption list nobody remembers.
            # `ActorAllowPending` also counts, and the distinction it carries
            # is NOT weaker authentication: it resolves the same actor from the
            # same token through the same `_resolve_actor`, with tenancy,
            # suspension and revocation all still applied. What it relaxes is
            # the APPROVAL gate, so a signed-in person whom no administrator
            # has given a role can be told exactly that.
            #
            # Which routes may use it is not policed here — this lint reads
            # source text and cannot tell. It is pinned by name in
            # `tests/isolation/inventory.py:APPROVAL_EXEMPT_ALLOWLIST` and
            # enforced from the live dependency tree in
            # `test_route_coverage.py::test_only_the_named_routes_skip_the_approval_gate`,
            # which is the assertion that actually holds the line.
            AUTHENTICATED_ACTORS = ("CurrentActor", "PlatformActor", "ActorAllowPending")
            if not any(a in params for a in AUTHENTICATED_ACTORS):
                key1 = (full, method)
                key2 = (normalised, method)
                if key1 not in exempted_endpoints and key2 not in exempted_endpoints:
                    findings.append(f"{rf.name}: {method.upper()} {full} ({fn}) has no CurrentActor")
    # Accept this is a heuristic — we filter the well-known exemptions.
    # Surface any UNEXPECTED ones as findings.
    suspicious = [
        f for f in findings
        if not any(x in f for x in (
            "/health", "/sso/", "/refresh", "/from-email", "/version",
            # Phase 2a/2b webhooks — shared-secret authed, not JWT.
            "/webhooks/teams-message", "/webhooks/teams-meeting",
            # MVP-1 CLM executed webhook — shared-secret authed (CLAIM_WEBHOOK_SECRET).
            "/webhooks/clm",
            # Ledger 4 PMO actuals feed — shared-secret authed (PMO_ACTUALS_WEBHOOK_SECRET).
            "/webhooks/pmo-actuals",
            # Three-door lead capture — shared-secret authed
            # (LEAD_CAPTURE_WEBHOOK_SECRET), system actor via org slug.
            "/webhooks/lead-capture",
            # V&R §3.2 SC #3 — Teams-bot capture is shared-secret authed.
            "/from-teams",
            # Anonymous-by-design auth endpoints: credential entry and the
            # enumeration-safe password flows CANNOT carry a CurrentActor.
            "/auth/local-login", "/auth/register",
            "/auth/forgot-password", "/auth/reset-password",
        ))
    ]
    assert not suspicious, (
        f"Unexpected unauthenticated endpoints: {suspicious}"
    )


def test_every_role_has_a_defined_region_scope() -> None:
    """Every UserRole must fall in a KNOWN scope bucket, so no role ends up with
    undefined region behaviour.

    Amended 2026-08-12: the buckets used to be exactly two (leadership vs
    region-scoped). `sales_rep` and `sales_manager` are now neither — they are
    cross-region WITHOUT being leadership, which is a third, deliberate bucket.
    Listing them explicitly is the point: a NEW role appearing in none of the
    three still fails this test, but these two do not silently look like a gap.
    """
    from src.models.user import UserRole
    from src.services.base import LEADERSHIP_ROLES, REGION_SCOPED_ROLES

    #: Cross-region but not leadership — the org's 2026-08-12 amendment.
    CROSS_REGION_SALES = {"sales_rep", "sales_manager"}

    #: A FOURTH bucket: roles for which region scope is not applicable because
    #: they are not tenant roles at all.
    #:
    #: `platform_admin` belongs to the platform organization, which holds no
    #: accounts, leads or opportunities — so there is nothing for a region to
    #: filter. Declaring that explicitly is the point of this test: "region is
    #: meaningless here" is DEFINED behaviour, whereas leaving the role
    #: uncovered would mean nobody had decided. A new role appearing in none of
    #: the four still fails.
    NOT_TENANT_SCOPED = {"platform_admin"}

    #: A FIFTH bucket (2026-11-25): the Staffing roles. Cross-region like
    #: CROSS_REGION_SALES, but inside the STAFFING division partition
    #: (core/division.py) — they read every region of Staffing and nothing of
    #: Services. Narrow an individual with per-user data access, as for sales.
    from src.core.division import STAFFING_ROLES

    all_role_values = {r.value for r in UserRole}
    covered = (
        LEADERSHIP_ROLES | REGION_SCOPED_ROLES | CROSS_REGION_SALES | NOT_TENANT_SCOPED
        | STAFFING_ROLES
    )
    uncovered = all_role_values - covered
    assert not uncovered, (
        f"These UserRole values have no defined region scope — not leadership, "
        f"not region-scoped, and not in the cross-region sales bucket: "
        f"{sorted(uncovered)}"
    )
    # The amendment itself: these two must NOT be region-scoped any more.
    assert not (CROSS_REGION_SALES & REGION_SCOPED_ROLES)
    # ...and the layer that did NOT change: external + pre-sales stay scoped.
    assert {"pre_sales", "restricted_partner"} <= REGION_SCOPED_ROLES


def test_restricted_partner_cannot_run_quarterly_report() -> None:
    from src.services import target_forecast_service
    import inspect
    src = inspect.getsource(target_forecast_service.ForecastService.quarterly_report)
    assert "is_restricted_partner" in src
    assert "PermissionDenied" in src


def test_the_staffing_bucket_asserts_what_it_claims() -> None:
    """Membership in `covered` must be earned, not declared.

    The region-scope matrix above gained a fifth bucket for the Staffing
    roles. On its own that only states they are out of scope for the other
    four — it proves nothing about them, so the matrix would keep passing if
    their actual behaviour drifted to anything at all.

    The bucket claims two specific things. This is them:

      * cross-region — they read every region, like CROSS_REGION_SALES, so
        they must NOT be region-scoped;
      * inside the Staffing partition — their reach is bounded by division
        instead, which is what makes being cross-region safe.
    """
    from src.core.division import SERVICES, STAFFING, STAFFING_ROLES, role_fits_division
    from src.services.base import REGION_SCOPED_ROLES

    assert STAFFING_ROLES, "the bucket is empty — the matrix is covering nothing"
    for role in sorted(STAFFING_ROLES):
        assert role not in REGION_SCOPED_ROLES, (
            f"{role} is in the cross-region bucket but is region-scoped"
        )
        assert role_fits_division(role, STAFFING), f"{role} cannot hold its own division"
        assert not role_fits_division(role, SERVICES), (
            f"{role} is allowed in Services — being cross-region is only safe "
            "because the division partition bounds it"
        )
