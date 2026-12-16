"""Business divisions — the pure half (Services vs Staffing).

WHAT THIS IS
------------
One organisation, two lines of business. Pinacca sells SERVICES (projects,
managed services — StaffMind this codebase was built for) and STAFFING
(placing people against a client's open roles). Each person works in exactly
one division, chosen by an administrator in Settings → Users; Services is the
default, so every user that existed before this module is a Services user and
sees exactly what they saw before.

A division is a HARD PARTITION inside the tenant, enforced the same way the
tenant is: every division-owned row carries `division`, and every ORM read in a
request is filtered to the caller's division (`src/db/division_scope.py`). A
Staffing user can no more read a Services account than a user of another org
can — the org asked for it to work "like a separate StaffMind".

Everything about what a division MEANS lives here — no database, no ORM, no
request. `core/tenant_state.py` reads the user's division, `core/deps.py`
applies it to the request, `db/division_scope.py` turns it into SQL.

WHAT A DIVISION DOES NOT DO
---------------------------
* It does not replace tenancy, region or per-user scope. It is a fifth layer,
  AND-ed with the other four; most restrictive still wins.
* It does not give Staffing any Services surface. A Staffing user may reach
  only the API routes listed in `STAFFING_ROUTE_PREFIXES` (deny by default), so
  a Services capability added tomorrow is closed to Staffing until somebody
  decides otherwise — the safe direction for a new screen to fail.
"""

from __future__ import annotations

SERVICES = "services"
STAFFING = "staffing"

DIVISIONS: frozenset[str] = frozenset({SERVICES, STAFFING})

#: What people call each division (the frontend's DIVISION_LABEL mirrors it).
#: The KEY `staffing` stays; "Talent Solutions" is the name (2026-11-30).
DIVISION_LABELS: dict[str, str] = {SERVICES: "Services", STAFFING: "Talent Solutions"}

#: What every user, record and system actor is unless told otherwise.
DEFAULT_DIVISION = SERVICES

#: The Staffing roles (2026-11-25, at the org's request). Distinct values, not
#: re-used Services roles: a Services role carries Services permissions in ~300
#: places, and a Staffing user must inherit none of them by accident.
STAFFING_HEAD = "staffing_head"
ACCOUNT_MANAGER = "account_manager"
RECRUITER = "recruiter"

STAFFING_ROLES: frozenset[str] = frozenset({STAFFING_HEAD, ACCOUNT_MANAGER, RECRUITER})

#: The divisions company research (Market Intelligence — the brief, Following,
#: the news watch) is open to. Staffing first, at the org's request
#: (2026-12-02); Services joins by adding it HERE, and nowhere else — every
#: research gate reads `research_open`, so one line opens or closes it.
#:
#: This narrows the org's `research_enabled` switch; it never widens it. An
#: org with research off has it off in every division.
RESEARCH_DIVISIONS: frozenset[str] = frozenset({STAFFING})


def research_open(division: str | None) -> bool:
    """Is company research available to a request in `division`?"""
    return division in RESEARCH_DIVISIONS

#: Roles that administer the WHOLE org and may therefore look at either
#: division. They choose which one per request (the admin division switcher);
#: everybody else is pinned to their own.
DIVISION_SWITCH_ROLES: frozenset[str] = frozenset({"org_admin", "super_admin"})

#: Header an administrator's client sends to pick the division it is viewing.
#: Ignored for every other role — a rep cannot read Staffing by adding a header.
DIVISION_HEADER = "X-StaffMind-Division"

#: Who may undo a WON position (it changes the leaderboard), delete Staffing
#: records, and see the whole team's numbers. Mirrors DELETE_ROLES' "manager+".
STAFFING_MANAGER_ROLES: frozenset[str] = frozenset({STAFFING_HEAD, "org_admin", "super_admin"})

#: The API surface a Staffing user may reach. DENY BY DEFAULT: anything not
#: listed is refused for a Staffing actor, so a Services route added later is
#: closed to Staffing until somebody deliberately opens it.
#:
#: Each prefix is matched on a path-segment boundary (see `route_allowed`).
STAFFING_ROUTE_PREFIXES: tuple[str, ...] = (
    "/api/v1/auth",
    "/api/v1/staffing",
    "/api/v1/accounts",
    "/api/v1/contacts",
    "/api/v1/activities",
    "/api/v1/action-items",
    # Attachments. Safe to open: every document read and upload authorises
    # through its PARENT record's own service (AccountService / LeadService
    # .get), which the division partition already confines.
    "/api/v1/documents",
    "/api/v1/notifications",
    "/api/v1/regions",
    "/api/v1/industry-types",
    "/api/v1/saved-views",
    "/api/v1/bookmarks",
    "/api/v1/exports/accounts",
    "/api/v1/exports/contacts",
    "/api/v1/exports/requirements",
    # The Today BOARD LAYOUT only — never `/api/v1/today`, which is the
    # Services queue and has no Staffing meaning. The prefix match is exact or
    # followed by `/`, so opening this one does not open its parent.
    #
    # One route for both boards rather than a second under `/staffing`:
    # `TodayLayoutService` resolves the catalog from the actor's division
    # (0106), and the hard part — reconciling a saved layout against a catalog
    # that ships new widgets — is what must not exist twice (rule 12).
    "/api/v1/today/layout",
    "/api/v1/search",
    "/api/v1/users/share-targets",
    "/api/v1/users/staffing-team",
    "/api/v1/org/settings",
    "/api/v1/kpis/accounts",
    "/api/v1/telemetry",
    "/api/v1/recycle-bin",
    # Import (accounts and contacts). The commit runs inside the request, so
    # every imported row is stamped with the importer's division.
    "/api/v1/bulk-import",
    # Company research (the brief, Following, the news) — open to Staffing
    # first (RESEARCH_DIVISIONS). Every research read gates through the
    # record's own service, which the division partition already confines,
    # and the research tables carry the division themselves (0111).
    "/api/v1/research",
    "/api/v1/exports/research-spend",
)


#: The RECRUITER's surface — narrower than Staffing's, and the same
#: deny-by-default mechanism one level in.
#:
#: Srikanth, 2026-11-30: "The other persona is recruiters. They only will see
#: — they won't see any of these, they will just see the positions assigned to
#: them, and a leaderboard."
#:
#: So a recruiter does not browse accounts, contacts or leads. They are not
#: untrusted; those screens are simply not their job, and a list of every
#: client the firm has is not something a seat-filling role needs in order to
#: fill seats.
#:
#: What they keep: the Staffing requirement surface (narrowed further by
#: ASSIGNMENT in `StaffingService`, so they see the roles they are on rather
#: than all of them), the dashboard that carries the leaderboard, their own
#: notifications and attachments, and the shared read-only catalogues the
#: screens need to render at all.
RECRUITER_ROUTE_PREFIXES: tuple[str, ...] = (
    "/api/v1/auth",
    # 2026-12-10 (at the org's request): NOT the whole of /api/v1/staffing.
    # That prefix also carried the Staffing leads list, lead detail and
    # discovery, the account / contact / lead summaries and stats, and the
    # account placements - so a recruiter whose menu had no Leads page could
    # still read all 77 leads from the API. Only what their two screens need
    # (Today: Your work + the leaderboard; Opportunities: the roles they are
    # on) is listed, and a Staffing route added later stays closed to them.
    "/api/v1/staffing/requirements",
    "/api/v1/staffing/summary/requirements",
    "/api/v1/staffing/my-work",
    "/api/v1/staffing/dashboard",  # trimmed to the leaderboard for a recruiter
    "/api/v1/staffing/timeline",  # opportunity kind only for a recruiter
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
    # A recruiter arranges their own board too. Their dashboard is the one
    # they are told to live on, so being unable to put "Your work" where they
    # want it is the person this feature is most for being left out of it.
    "/api/v1/today/layout",
)


def normalize_division(value: str | None) -> str:
    """Coerce a stored division to one this code understands.

    `None` (a row written before divisions existed) is Services — that is what
    every such row was.

    An unrecognised value is REFUSED. It used to become Services, defended on
    the grounds that a Staffing role is "empty of anything they may write" in
    the Services partition — and the same branch that wrote that sentence put
    `staffing_head`, `account_manager` and `recruiter` into
    `PIPELINE_WRITE_ROLES`, `LEAD_WRITE_ROLES` and `DELETE_ROLES`, which made
    it false. A corrupt `users.division` would then have produced a full-route,
    org-wide Services writer.

    The two safety arguments cited each other in a circle (see
    `tests/test_division_fails_closed.py`), and this coercion was holding the
    circle up. A division this code cannot read is not a division: it is a
    refusal, which `core/deps.py` turns into "contact your administrator".
    That is the law the codebase already states for `data_scope` — a control
    that fails open on input it does not understand is not a control.
    """
    if value is None:
        return DEFAULT_DIVISION
    v = value.strip().lower()
    if v not in DIVISIONS:
        # Loud, not silently empty. A sentinel that matched no rows would hand
        # the person a blank product with nothing to act on — the failure the
        # restricted-partner overlay already demonstrates (L-3).
        raise ValueError(f"Unrecognised division: {value!r}")
    return v


def role_fits_division(role: str, division: str) -> bool:
    """May a user hold `role` in `division`?

    * Staffing roles exist only in Staffing.
    * Admins may sit in either (it is only their default view).
    * Every other role is a Services role.
    """
    if role in DIVISION_SWITCH_ROLES:
        return True
    if role in STAFFING_ROLES:
        return division == STAFFING
    return division == SERVICES


def requested_division(role: str, home: str, header_value: str | None) -> str:
    """The division THIS request reads and writes.

    Only an administrator may override their home division, and only to a real
    division. For everyone else the header is ignored rather than refused — it
    is not an error to send it, it simply carries no authority.
    """
    if role in DIVISION_SWITCH_ROLES and header_value:
        v = header_value.strip().lower()
        if v in DIVISIONS:
            return v
    return home


# ── Which divisions an organisation has (migration 0112) ──────────────────────────
#
# The Platform Admin turns Services and/or Talent Solutions on per org. The
# division partition already keeps the two apart inside an org; this decides
# whether the org has the other one AT ALL — so an org that bought one StaffMind can
# neither see nor reach the other, admins and their switcher included.

#: The order an administrator falls back through when their home division is
#: off. Services first only because it is the default division.
DIVISION_ORDER: tuple[str, ...] = (SERVICES, STAFFING)


def enabled_divisions(values) -> frozenset[str]:
    """An org's enabled divisions as a set of KNOWN divisions. Unknown values
    are dropped; an empty result means the org has no StaffMind (refused upstream)."""
    return frozenset(v for v in (values or ()) if v in DIVISIONS)


def resolve_division(
    role: str, home: str, header_value: str | None, enabled: frozenset[str]
) -> str | None:
    """The division THIS request reads and writes, within the org's enabled
    ones — or None when there is none for this person.

    * An administrator's header choice counts only for an ENABLED division,
      and an admin whose home division is off lands in the first enabled one:
      they administer the org, so they always have somewhere to be.
    * Anyone else works in their home division, and only while it is enabled.
      None is refused by the caller: the person is in a StaffMind the org no longer
      has (`organizations.enabled_divisions`), and nothing of it may be served.
    """
    chosen = requested_division(role, home, header_value)
    if chosen in enabled:
        return chosen
    if role in DIVISION_SWITCH_ROLES:
        if home in enabled:
            return home
        return next((d for d in DIVISION_ORDER if d in enabled), None)
    return None


def route_allowed(division: str, role: str, path: str) -> bool:
    """May this actor reach `path`?

    Services actors: every route, exactly as before (the gate is a no-op for
    them, which is what keeps Services unchanged).

    Administrators: every route — they administer the org, and in Staffing view
    the division filter still keeps Services rows out of what they read.

    Staffing actors: only `STAFFING_ROUTE_PREFIXES` — and a RECRUITER only
    `RECRUITER_ROUTE_PREFIXES`, which is narrower again.

    Anything else: nothing. This read "not Staffing ⇒ allow", which is the same
    fail-open as the old `normalize_division` one layer further down — it would
    wave an unreadable division straight through to every Services route. The
    gate now opens for a division it recognises, and for no other.
    """
    if role in DIVISION_SWITCH_ROLES:
        return True
    if division == SERVICES:
        return True
    if division != STAFFING:
        return False
    # A recruiter gets a narrower allow-list than the rest of Staffing. Same
    # deny-by-default shape, one level in: a Staffing route added later is
    # closed to recruiters until somebody decides otherwise, which is the safe
    # direction for a new screen to fail.
    allowed = RECRUITER_ROUTE_PREFIXES if role == RECRUITER else STAFFING_ROUTE_PREFIXES
    for prefix in allowed:
        if path == prefix or path.startswith(prefix + "/") or path.startswith(prefix + "?"):
            return True
        # A file-format suffix on the SAME route: the export routes are
        # `/exports/accounts.csv`, not `/exports/accounts/csv`. Without this
        # every listed export was refused (403). Only a bare extension counts
        # — `accounts.csv/anything` and `accountsx` stay outside the list.
        rest = path[len(prefix) :] if path.startswith(prefix) else ""
        if rest.startswith(".") and len(rest) > 1 and "/" not in rest and rest[1:].isalnum():
            return True
    return False
