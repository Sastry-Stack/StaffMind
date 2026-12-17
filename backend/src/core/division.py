
from __future__ import annotations

SERVICES = "services"
STAFFING = "staffing"

DIVISIONS: frozenset[str] = frozenset({SERVICES, STAFFING})

DIVISION_LABELS: dict[str, str] = {SERVICES: "Services", STAFFING: "Talent Solutions"}

DEFAULT_DIVISION = SERVICES

STAFFING_HEAD = "staffing_head"
ACCOUNT_MANAGER = "account_manager"
RECRUITER = "recruiter"

STAFFING_ROLES: frozenset[str] = frozenset({STAFFING_HEAD, ACCOUNT_MANAGER, RECRUITER})

RESEARCH_DIVISIONS: frozenset[str] = frozenset({STAFFING})


def research_open(division: str | None) -> bool:
    return division in RESEARCH_DIVISIONS

DIVISION_SWITCH_ROLES: frozenset[str] = frozenset({"org_admin", "super_admin"})

DIVISION_HEADER = "X-StaffMind-Division"

STAFFING_MANAGER_ROLES: frozenset[str] = frozenset({STAFFING_HEAD, "org_admin", "super_admin"})

STAFFING_ROUTE_PREFIXES: tuple[str, ...] = (
    "/api/v1/auth",
    "/api/v1/staffing",
    "/api/v1/accounts",
    "/api/v1/contacts",
    "/api/v1/activities",
    "/api/v1/action-items",
    "/api/v1/documents",
    "/api/v1/notifications",
    "/api/v1/regions",
    "/api/v1/industry-types",
    "/api/v1/saved-views",
    "/api/v1/bookmarks",
    "/api/v1/exports/accounts",
    "/api/v1/exports/contacts",
    "/api/v1/exports/requirements",
    "/api/v1/today/layout",
    "/api/v1/search",
    "/api/v1/users/share-targets",
    "/api/v1/users/staffing-team",
    "/api/v1/org/settings",
    "/api/v1/kpis/accounts",
    "/api/v1/telemetry",
    "/api/v1/recycle-bin",
    "/api/v1/bulk-import",
    "/api/v1/research",
    "/api/v1/exports/research-spend",
)


RECRUITER_ROUTE_PREFIXES: tuple[str, ...] = (
    "/api/v1/auth",
    "/api/v1/staffing/requirements",
    "/api/v1/staffing/summary/requirements",
    "/api/v1/staffing/my-work",
    "/api/v1/staffing/dashboard",
    "/api/v1/staffing/timeline",
    "/api/v1/staffing/meeting-source/suggest",
    "/api/v1/staffing/money/preview",
    "/api/v1/activities",
    "/api/v1/action-items",
    "/api/v1/documents",
    "/api/v1/notifications",
    "/api/v1/regions",
    "/api/v1/industry-types",
    "/api/v1/saved-views",
    "/api/v1/bookmarks",
    "/api/v1/org/settings",
    "/api/v1/telemetry",
    "/api/v1/users/talent-team",
    "/api/v1/users/staffing-team",
    "/api/v1/exports/requirements",
    "/api/v1/today/layout",
)


def normalize_division(value: str | None) -> str:
    if value is None:
        return DEFAULT_DIVISION
    v = value.strip().lower()
    if v not in DIVISIONS:
        raise ValueError(f"Unrecognised division: {value!r}")
    return v


def role_fits_division(role: str, division: str) -> bool:
    if role in DIVISION_SWITCH_ROLES:
        return True
    if role in STAFFING_ROLES:
        return division == STAFFING
    return division == SERVICES


def requested_division(role: str, home: str, header_value: str | None) -> str:
    if role in DIVISION_SWITCH_ROLES and header_value:
        v = header_value.strip().lower()
        if v in DIVISIONS:
            return v
    return home


DIVISION_ORDER: tuple[str, ...] = (SERVICES, STAFFING)


def enabled_divisions(values) -> frozenset[str]:
    return frozenset(v for v in (values or ()) if v in DIVISIONS)


def resolve_division(
    role: str, home: str, header_value: str | None, enabled: frozenset[str]
) -> str | None:
    chosen = requested_division(role, home, header_value)
    if chosen in enabled:
        return chosen
    if role in DIVISION_SWITCH_ROLES:
        if home in enabled:
            return home
        return next((d for d in DIVISION_ORDER if d in enabled), None)
    return None


def route_allowed(division: str, role: str, path: str) -> bool:
    if role in DIVISION_SWITCH_ROLES:
        return True
    if division == SERVICES:
        return True
    if division != STAFFING:
        return False
    allowed = RECRUITER_ROUTE_PREFIXES if role == RECRUITER else STAFFING_ROUTE_PREFIXES
    for prefix in allowed:
        if path == prefix or path.startswith(prefix + "/") or path.startswith(prefix + "?"):
            return True
        rest = path[len(prefix) :] if path.startswith(prefix) else ""
        if rest.startswith(".") and len(rest) > 1 and "/" not in rest and rest[1:].isalnum():
            return True
    return False
