"""Service-layer base — Iron Rule 4 enforcement at the service boundary.

Every business-logic call site MUST construct a service with an `ActorContext`
that carries `org_id`, `user_id`, `role`, `region_id`, and `is_restricted_partner`.
The base class refuses construction with anything else.

Iron Rule 4 has THREE layers of enforcement applied uniformly on every query
that returns business data:

  1. **Tenancy** — every query filters by `actor.org_id` (a violation of this
     is detected statically by `scripts/audit_tenancy.py`).

  2. **Region** — for non-leadership roles (`sales_rep`, `pre_sales`,
     `sales_manager`, `restricted_partner`) every query is filtered by
     `actor.region_id`. Leadership roles (`exec`, `org_admin`, `super_admin`,
     `sales_ops`, `marketing_lead`, `delivery_pmo_system`) see all regions in
     their org. This is enforced via `apply_region_scope()`.

  3. **Restricted-partner overlay** — when `actor.is_restricted_partner` is
     True (e.g. App-Stack / Mano-class partners), every query is additionally
     filtered to a set of `accounts.id` resolved at runtime from
     `restricted_partners.allowed_account_ids`. A partner with no allow-list
     row, or whose row has an empty allow-list, sees NOTHING. This is enforced
     via `apply_restricted_partner_scope()`.

Spec: CLAUDE.md Iron Rule 4 + §05.18 region-scoping + §05.19
      restricted-partner-isolation + §08 personas-rbac-raci.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import Select

from src.core.access_policy import (
    UNRESTRICTED,
    AccessPolicy,
    effective_region_ids,
)
from src.core.exceptions import PermissionDenied
from src.models.audit_log import AuditLog

# --- Role policy tables ------------------------------------------------------

#: Leadership / cross-region roles — bypass region filter (still tenancy-scoped).
LEADERSHIP_ROLES: frozenset[str] = frozenset(
    {
        "exec",
        "org_admin",
        "super_admin",
        "sales_ops",
        "marketing_lead",
        "delivery_pmo_user",
        "delivery_pmo_system",
    }
)

#: Roles whose visibility is filtered by `actor.region_id`.
#:
#: AMENDED 2026-08-12 at the org's explicit request, after the consequences were
#: put in writing and accepted: `sales_rep` and `sales_manager` are NO LONGER
#: region-scoped. They read and write records in every region of the org.
#:
#: This is a deliberate narrowing of Iron Rule 4 (CLAUDE.md rule 6), not a bug
#: fix, and it is wider than a form change because this one set gates ~36 call
#: sites: accounts, contacts, leads, opportunities, activities, documents,
#: search, reports, filtered export, revenue actuals and targets/forecast. A rep
#: therefore now sees ORG-WIDE pipeline, forecast, attainment and exports — the
#: org accepted that explicitly rather than by omission.
#:
#: Why both roles moved together: a manager who saw LESS than the reps they
#: manage is incoherent, and leaving `sales_manager` behind would also have left
#: managers unable to add a region their own reps could use.
#:
#: What did NOT change, and must not without the same deliberation:
#:   * ORG scoping — every query is still `org_id`-filtered. Tenancy is intact;
#:     this only relaxes the REGION layer inside one org.
#:   * `restricted_partner` — an external actor, still region-scoped AND
#:     account-allow-listed. Iron Rule 4's third layer is untouched.
#:   * `pre_sales` — deal support, still scoped to its own region.
REGION_SCOPED_ROLES: frozenset[str] = frozenset(
    {
        "pre_sales",
        "restricted_partner",
    }
)

#: Rule 13 — ONE soft-delete standard for every business record: manager+
#: may soft-delete/restore (reps deactivate, they don't delete). Accounts is
#: the reference implementation; leads/contacts/opportunities use the SAME
#: set (frontend mirror: MANAGER_PLUS_ROLES in frontend/src/lib/roles.ts).
DELETE_ROLES: tuple[str, ...] = (
    "sales_manager",
    "exec",
    "org_admin",
    "super_admin",
    # Staffing's manager (2026-11-25). Safe to share the set: the division
    # partition means a Staffing Head can never load a Services record to
    # delete it, and no Services role can load a Staffing one.
    "staffing_head",
)

#: PERMANENT deletion (purge) — deliberately NARROWER than DELETE_ROLES, because
#: it is the one irreversible verb in the system. A manager may soft-delete and
#: undo it; only an org/super admin may destroy the row. See CLAUDE.md rule 13:
#: purge is a governed exception to soft-delete-only, reachable only from the
#: recycle bin, only for records already soft-deleted, and refused by the database
#: itself wherever the row still anchors realized revenue (revenue_actuals holds
#: a RESTRICT foreign key, so a purge that would orphan the ledger cannot commit).
PURGE_ROLES: tuple[str, ...] = ("org_admin", "super_admin")

# --- RBAC WRITE gates (2026-07-16) -------------------------------------------
#
# Closes the "any authenticated role can create/edit" gap: create/update of
# business records was UNGATED, so Marketing / Pre-Sales / Delivery PMO could
# create & edit Leads, Opportunities, Accounts, and Contacts. READS stay open
# (tenant + region scoped); only WRITES are gated here. Deletes stay manager+
# (DELETE_ROLES). Frontend mirror: the *_WRITE_ROLES arrays in
# frontend/src/lib/roles.ts — keep the two in lock-step.
#
# Policy (confirmed 2026-07-16): Marketing owns lead-gen → Leads + Contacts,
# never Opportunities/Accounts. Pre-Sales supports deals → view + Contacts,
# no pipeline create. Sales Ops keeps data clean → full write. Delivery PMO is
# post-sale → no pipeline writes at all.

#: Create/edit Accounts + Opportunities (the pipeline). `restricted_partner`
#: is kept so the existing account-scoped partner flow is unchanged — Accounts
#: still enforce their own explicit RP block, and every write is account-scoped.
PIPELINE_WRITE_ROLES: tuple[str, ...] = (
    "sales_rep",
    "sales_ops",
    "sales_manager",
    "exec",
    "org_admin",
    "super_admin",
    "restricted_partner",
    # Staffing roles (2026-11-25) write Staffing accounts, contacts and leads.
    # They can never reach a Services opportunity: Staffing actors are refused
    # every route outside core/division.STAFFING_ROUTE_PREFIXES, and the
    # division partition hides every Services row from them regardless.
    "staffing_head",
    "account_manager",
    "recruiter",
)
#: Leads add Marketing (lead generation is their job) + the system webhook
#: actor `delivery_pmo_system` — inbound web-capture / email / Teams create
#: leads ON BEHALF OF an integration, which is not a human role and is not
#: subject to human RBAC. The HUMAN `delivery_pmo_user` stays excluded.
LEAD_WRITE_ROLES: tuple[str, ...] = PIPELINE_WRITE_ROLES + ("marketing_lead", "delivery_pmo_system")
#: Contacts add Marketing (campaign contacts) + Pre-Sales (deal support).
CONTACT_WRITE_ROLES: tuple[str, ...] = PIPELINE_WRITE_ROLES + ("marketing_lead", "pre_sales")

#: ADDING a catalogue entry (service offering, lead source) while capturing a
#: record — 2026-08-12, at the org's request: the people who create leads and
#: deals were blocked behind an admin, so a rep whose offering or channel was
#: missing had no way forward and no explanation.
#:
#: Deliberately CREATE-only. Renaming or deleting an offering/source rewrites
#: how every historical opportunity reports, so PATCH and DELETE stay
#: admin-only: adding a row is additive and reversible by deactivating it,
#: while editing one changes the past.
#:
#: Two roles in LEAD_WRITE_ROLES are deliberately EXCLUDED:
#:   * `restricted_partner` — an external, account-scoped actor; the org's own
#:     catalogue is not theirs to extend.
#:   * `delivery_pmo_system` — a service actor for inbound webhooks. An
#:     integration must never invent catalogue rows as a side effect of ingest;
#:     the import paths resolve to an explicit fallback offering instead.
CATALOG_CREATE_ROLES: tuple[str, ...] = (
    "sales_rep",
    "sales_ops",
    "sales_manager",
    "marketing_lead",
    "exec",
    "org_admin",
    "super_admin",
)

#: Who may decide the MQL gate. Mirrors `LeadService.mql_approve`'s own
#: require_role — declared here so the CREATE form and the approve endpoint
#: cannot disagree about who sees the option.
MQL_APPROVE_ROLES: tuple[str, ...] = (
    "marketing_lead",
    "sales_manager",
    "exec",
    "org_admin",
    "super_admin",
)

#: Who may tick SQL Approval ON THE CREATE FORM (2026-08-13 spec §3).
#: Post-creation SQL approval keeps its own owner-or-manager rule; this set is
#: only about which option the create screen offers.
#:
#: `marketing_lead` is deliberately ABSENT even though a marketing user owns the
#: lead they create and would therefore pass the owner-lock: the org's spec puts
#: MQL with Marketing and SQL with Sales, and offering marketing an SQL tick
#: would let lead-gen sales-qualify its own leads — the exact separation the two
#: gates exist to maintain.
SQL_APPROVE_AT_CREATE_ROLES: tuple[str, ...] = (
    "sales_rep",
    "sales_ops",
    "sales_manager",
    "exec",
    "org_admin",
    "super_admin",
)

#: ADDING a REGION is deliberately NARROWER than CATALOG_CREATE_ROLES, and the
#: reason is Iron Rule 4 rather than trust: a REGION_SCOPED_ROLES actor may only
#: write records in its OWN region (`LeadService.create` /
#: `OpportunityService.create` both refuse otherwise). A rep who created a region
#: could never attach anything to it, so offering them the control would be
#: offering a button that always fails.
#:
#: Hence: the roles that can ACTUALLY use a new region — everyone in
#: CATALOG_CREATE_ROLES who is not region-locked. Derived, not re-listed, so a
#: change to REGION_SCOPED_ROLES cannot leave this stale.
REGION_CREATE_ROLES: tuple[str, ...] = tuple(
    r for r in CATALOG_CREATE_ROLES if r not in REGION_SCOPED_ROLES
)

#: Who may RECEIVE a pipeline record on reassignment (2026-08-25, UAT
#: "Opportunity Owner Should Be Editable").
#:
#: This is the TARGET of a reassignment, not the actor — the actor stays
#: manager+ (`OpportunityService.reassign` / `LeadService.reassign` gate it),
#: because ownership drives attainment, forecast credit and Book of Business.
#:
#: Why the target needs a list at all: `assert_assignable_owner` only proves the
#: user is active and in-org, which is the right rule for CONTACTS and action
#: items but too loose here. A deal handed to a role that cannot WRITE it is
#: silently orphaned — the new owner cannot advance the stage, and nothing says
#: why. So the target must be someone who can actually work the record.
#:
#: Two roles are excluded from an otherwise write-capable set:
#:   * `restricted_partner` — an external, account-scoped actor; the org's
#:     pipeline is not theirs to own.
#:   * `delivery_pmo_system` — a webhook service actor, not a person.
#: DERIVED from the write sets, never re-listed, so widening who may write
#: pipeline cannot leave this stale (same discipline as REGION_CREATE_ROLES).
_NON_OWNER_ROLES: frozenset[str] = frozenset(
    {
        "restricted_partner",
        "delivery_pmo_system",
        # Staffing roles write Staffing records but never OWN a Services deal or
        # lead: the partition would hide the record from them the moment it was
        # assigned. Staffing assignment has its own guard
        # (StaffingService._assert_staffing_owner).
        "staffing_head",
        "account_manager",
        "recruiter",
    }
)
OPPORTUNITY_OWNER_ROLES: tuple[str, ...] = tuple(
    r for r in PIPELINE_WRITE_ROLES if r not in _NON_OWNER_ROLES
)
#: Leads add Marketing — lead generation is their job, and LEAD_WRITE_ROLES
#: already lets them create one. They are deliberately NOT opportunity owners
#: (marketing owns leads, sales owns deals — the same split MQL/SQL encodes).
LEAD_OWNER_ROLES: tuple[str, ...] = tuple(r for r in LEAD_WRITE_ROLES if r not in _NON_OWNER_ROLES)

# Invariant check: every role is in exactly one bucket (or in neither for
# system actors that never reach a service).
assert LEADERSHIP_ROLES.isdisjoint(REGION_SCOPED_ROLES)
# An owner must be able to write the thing they own, or ownership is a dead end.
assert set(OPPORTUNITY_OWNER_ROLES) <= set(PIPELINE_WRITE_ROLES)
assert set(LEAD_OWNER_ROLES) <= set(LEAD_WRITE_ROLES)


#: Segments that don't title-case cleanly as an ordinary word.
_ROLE_WORD_OVERRIDES = {"pmo": "PMO"}


def humanize_role(role: str) -> str:
    """`'sales_rep'` -> `'Sales Rep'`. The ONE place a role identifier is
    turned into words a user reads — every permission-denied message routes
    through this (via `require_role`, below) instead of interpolating the
    raw enum value, so a refusal never reads as "Role 'marketing_lead' not
    permitted..." — the same job frontend/src/components/layout/AppLayout.tsx's
    `prettyRole` does for displaying the signed-in user's own role."""
    return " ".join(_ROLE_WORD_OVERRIDES.get(w, w.capitalize()) for w in role.split("_") if w)


@dataclass(frozen=True, slots=True)
class ActorContext:
    """Who is acting + which tenant they belong to. Built from the JWT."""

    org_id: uuid.UUID
    user_id: uuid.UUID
    role: str
    region_id: uuid.UUID
    is_restricted_partner: bool
    #: What an ADMINISTRATOR has decided this one person may see, on top of
    #: whatever their role already allows. Unlike every field above it, this
    #: does NOT come from the token — it is resolved per request in
    #: `core/deps.py` so that narrowing somebody's access takes effect on their
    #: next call rather than at their next sign-in. See `core/access_policy.py`.
    #:
    #: It carries a default so the handful of synthetic actors built outside
    #: the request path (`system_actor.py`, `leads_inbound.py`,
    #: `org_provisioning_service.py`) keep working untouched: a system actor has
    #: no administrator and no per-user policy, which is exactly `UNRESTRICTED`.
    access_policy: AccessPolicy = UNRESTRICTED


class TenantScopedService:
    """Base class for every service that touches business data.

    Subclasses MUST:
      * use `self.actor.org_id` in every WHERE clause for tenant tables
      * call `apply_region_scope(stmt, RegionAnchor)` on every read query
        whose primary entity is region-anchored
      * call `apply_restricted_partner_scope(stmt, AccountAnchor)` on every
        read query whose primary entity is account-anchored (i.e. accounts,
        contacts, opportunities, leads, activities, …)
    """

    def __init__(self, session: AsyncSession, actor: ActorContext) -> None:
        if not isinstance(actor, ActorContext):
            raise TypeError("actor must be an ActorContext")
        self.session = session
        self.actor = actor
        # Cache for resolved restricted-partner allowed_account_ids.
        # `None` => not yet loaded.
        # `frozenset[uuid.UUID]()` => loaded but empty (sees nothing).
        # `frozenset[uuid.UUID]({...})` => loaded with allow-list.
        # We do NOT cache across actors because each service is per-request.
        self._rp_allow_cache: frozenset[uuid.UUID] | None = None
        # ids these two guards have already CLEARED for this actor, in this
        # request (2026-09-09). An import asks the same two questions once per
        # ROW — "may this actor use account X", "is user Y an assignable
        # owner" — and a real file names ~1,000 accounts and 19 owners across
        # 4,000 rows, so a commit spent thousands of queries re-deriving
        # answers it already had. 16 ms/row against a 15-second client timeout.
        #
        # Why this is safe, in three parts:
        #   * PER REQUEST — the service is constructed per request, so nothing
        #     is shared between actors or between imports;
        #   * PER TRANSACTION — a commit runs inside one transaction, so an
        #     account cannot change region and a user cannot be deactivated
        #     underneath it;
        #   * ONLY SUCCESS IS REMEMBERED. A guard that refuses is never
        #     cached, so a refusal can never be turned into a pass by an
        #     earlier lookup, and the failing row still fails on its own.
        #     The direction of the cache is the safe one.
        self._verified_accounts: set[uuid.UUID] = set()
        self._verified_owners: set[uuid.UUID] = set()

    # ------------------------------------------------------------------ scope

    @property
    def org_id(self) -> uuid.UUID:
        return self.actor.org_id

    @property
    def is_region_scoped(self) -> bool:
        """True iff this actor's reads are filtered by region.

        TWO WAYS TO BE REGION-SCOPED, and they are deliberately OR'd:

          * the actor's ROLE is in `REGION_SCOPED_ROLES` — `pre_sales` and
            `restricted_partner`, unchanged since the 2026-08-12 amendment; or
          * an administrator has granted this ONE PERSON a set of regions
            (`user_regions`), whatever their role.

        The per-user layer sits on top of the role layer rather than replacing
        it: nothing here relaxes a role that was already scoped, and no role is
        exempt from a restriction an administrator placed on an individual.
        Most restrictive wins, which is the same rule the restricted-partner
        overlay follows.
        """
        return self.actor.role in REGION_SCOPED_ROLES or self.actor.access_policy.restricts_regions

    @property
    def effective_region_ids(self) -> frozenset[uuid.UUID]:
        """The regions a scoped read may return rows from.

        An explicit per-user grant wins; with no grant this is the actor's home
        region, which is what role-driven scoping has always used — so a
        `pre_sales` actor with no per-user policy behaves exactly as before.

        Only meaningful when `is_region_scoped` is True. Callers must not use it
        to widen an unscoped actor, who sees every region and therefore has no
        set at all.
        """
        return effective_region_ids(self.actor.access_policy, self.actor.region_id)

    def region_predicate(self, region_col: Any) -> Any:
        """The region condition for `region_col`, as a SQL expression.

        Exists so the ~20 queries that CANNOT use `apply_region_scope` — the
        ones whose region is reached through a join, a union, or raw SQL — do
        not each spell out their own comparison. Before this they each wrote
        `col == actor.region_id`, which is how a single-region assumption ended
        up in twenty places and had to be found by grep.

        Callers still decide WHETHER to scope (`if self.is_region_scoped`);
        this decides what scoping means.
        """
        return region_col.in_(self.effective_region_ids)

    @property
    def is_own_records_only(self) -> bool:
        """True iff an administrator has confined this person to their own
        records. Purely per-user — no role implies it."""
        return self.actor.access_policy.restricts_to_own

    def apply_ownership_scope(self, stmt: Select, owner_col: Any) -> Select:
        """Filter `stmt` to rows this actor OWNS, when they are so confined.

        OWNERSHIP, NOT AUTHORSHIP. There is no creator column on accounts,
        contacts, leads or opportunities — `owner_user_id` is set to the
        creator at create time and moves on reassignment. So a record handed
        to this person becomes visible and one taken away stops being, which
        is what a sales organisation actually wants and the only thing the
        schema can answer without inventing history.

        A NULL owner does not match. Accounts and contacts may legitimately
        have none, and an unowned row is owned by nobody — so it is invisible
        here rather than visible to everybody. Fail closed, the same way a
        region-less account is already treated for a region-scoped actor.

        WHAT THIS DELIBERATELY DOES NOT GATE: foreign keys. `assert_account_visible`
        keeps region semantics, so somebody confined to their own records can
        still file a new opportunity against a company they do not own. Gating
        the FK too would mean a new rep owns nothing, can therefore see no
        account, and can therefore create nothing at all — a lockout dressed
        as a permission.
        """
        if self.is_own_records_only:
            return stmt.where(owner_col == self.actor.user_id)
        return stmt

    def region_allows(self, region_id: uuid.UUID | None) -> bool:
        """May this actor file a record in `region_id`?

        The write-side twin of `region_predicate`, for the create and update
        guards. An unscoped actor may use any region in their org (tenancy is
        checked separately by `assert_region_in_org`); a scoped one is held to
        their set. `None` is never allowed for a scoped actor — a region-less
        row is outside every region, so it would be invisible to the person who
        created it.
        """
        if not self.is_region_scoped:
            return True
        if region_id is None:
            return False
        return region_id in self.effective_region_ids

    @property
    def division(self) -> str:
        """The business division this actor is reading and writing in
        (`core/division.py`). The ORM filter is applied for you by
        `db/division_scope.py`; this is for the few places that must SAY it —
        raw SQL, and the owner guard below."""
        return self.actor.access_policy.division

    @property
    def is_leadership(self) -> bool:
        return self.actor.role in LEADERSHIP_ROLES

    async def resolve_user_tz(self, user_id: uuid.UUID | None = None) -> str:
        """The IANA timezone a SERVER-RENDERED surface should display instants
        in (User Timezone Capability). Loads the target user's stored preference
        from the DB — the worker/exports/notifications have no browser, and the
        recipient/owner is often NOT the acting user. Defaults to the actor;
        falls back to UTC (never guesses, never raises into a render path)."""
        from src.models.user import User
        from src.services.timezone import resolve_tz_name

        uid = user_id or self.actor.user_id
        row = await self.session.get(User, uid)
        return resolve_tz_name(row)

    async def resolve_user_names(
        self, user_ids: Iterable[uuid.UUID | str | None],
    ) -> dict[str, str]:
        """`{str(user_id): "First Last"}` for a set of users in THIS org.

        The one place a report turns an owner id into a person's name. It
        exists because the alternative is what the Forecast page used to do:
        send the ids to the browser and have it re-fetch the whole user
        directory to label them — a call that is `sales_manager`+ gated, so
        every rep's roll-up read "Unknown user" while the report they were
        looking at had the ids in hand all along. A name a report already
        knows belongs IN the report.

        Deliberately NOT a visibility decision: these ids come from rows the
        caller has already scoped (targets, BoB, owned opportunities), so if
        the row is visible its owner's name is too. The `org_id` filter is
        tenancy, not permission — a name never crosses an org.

        An id with no user row, or a user with both name columns blank, is
        simply absent from the map; the caller decides what to render, which
        is how an honest absence stays the caller's call.
        """
        from src.models.user import User

        wanted = {str(u) for u in user_ids if u is not None}
        if not wanted:
            return {}
        rows = (
            await self.session.execute(
                select(User.id, User.first_name, User.last_name)
                .where(User.org_id == self.org_id)
                .where(User.id.in_(wanted))
            )
        ).all()
        out: dict[str, str] = {}
        for uid, first, last in rows:
            name = f"{first or ''} {last or ''}".strip()
            if name:
                out[str(uid)] = name
        return out

    def apply_region_scope(self, stmt: Select, region_col: Any) -> Select:
        """Filter `stmt` to the actor's regions, if the actor is region-scoped.

        WHO IS SCOPED (and this docstring was wrong for a year — it named
        `sales_rep` and `sales_manager` long after the 2026-08-12 amendment
        removed them, 245 lines below the set that actually decides):

          * by ROLE — `pre_sales` and `restricted_partner`, per
            `REGION_SCOPED_ROLES`;
          * by PER-USER GRANT — anyone an administrator has narrowed in
            Settings → Users, whatever their role.

        Everyone else sees every region in their tenant. Tenancy is a separate
        and unconditional layer; nothing here exempts anybody from `org_id`.

        Filters on a SET, not a single id, because the per-user layer answers
        "one or more regions". For an actor with no grant the set is their home
        region alone, so the behaviour for role-scoped actors is unchanged.

        `region_col` is the SQLAlchemy column expression to filter on, e.g.
        `Account.region_id`. Pass the column object, not a string.
        """
        if self.is_region_scoped:
            return stmt.where(self.region_predicate(region_col))
        return stmt

    async def get_allowed_account_ids(self) -> frozenset[uuid.UUID] | None:
        """Return the set of `account_id`s this actor is permitted to see.

        Returns:
          * `None`  — actor is NOT a restricted partner; no overlay applies.
          * `frozenset[]` — actor IS a restricted partner but has no allow-list
                            row, or the row's `allowed_account_ids` is empty
                            or NULL → sees NOTHING (most-restrictive-wins).
          * `frozenset[uuid, …]` — actor IS a restricted partner with allow-list.
        """
        if not self.actor.is_restricted_partner:
            return None
        if self._rp_allow_cache is not None:
            return self._rp_allow_cache

        # Late import to avoid module-cycle at load time.
        from sqlalchemy import text

        # A restricted-partner user can be on one or more restricted_partners
        # rows via `allowed_user_ids`. Most-restrictive-wins means the actor's
        # effective allow-list is the UNION of all matching rows' allow-lists.
        # If no rows match, the actor sees nothing (frozenset()).
        result = await self.session.execute(
            text(
                """
                SELECT COALESCE(
                  array_agg(DISTINCT account_id),
                  ARRAY[]::uuid[]
                ) AS account_ids
                FROM (
                  SELECT unnest(rp.allowed_account_ids) AS account_id
                  FROM restricted_partners rp
                  WHERE rp.org_id = :org_id
                    AND rp.allowed_user_ids IS NOT NULL
                    AND :user_id = ANY(rp.allowed_user_ids)
                ) AS unioned
                """
            ),
            {"org_id": self.org_id, "user_id": self.actor.user_id},
        )
        row = result.mappings().first()
        ids = list(row["account_ids"]) if row and row["account_ids"] else []
        self._rp_allow_cache = frozenset(ids)
        return self._rp_allow_cache

    async def apply_restricted_partner_scope(self, stmt: Select, account_col: Any) -> Select:
        """Filter `stmt` by the actor's restricted-partner allow-list.

        `account_col` is the column expression pointing at the relevant
        `account_id`, e.g. `Opportunity.account_id`, `Contact.account_id`,
        or `Account.id` itself.

        For NON-restricted actors this is a no-op.
        For restricted actors:
          * with allow-list   → `account_col IN (allow-list)`
          * with empty list   → an impossible predicate (`account_col IS NULL
            AND account_col IS NOT NULL`) so the query returns zero rows
            without raising — the actor simply sees nothing.
        """
        allow = await self.get_allowed_account_ids()
        if allow is None:
            return stmt  # not restricted; no overlay
        if not allow:
            # Restricted with no allow-list — see nothing.
            from sqlalchemy import false

            return stmt.where(false())
        return stmt.where(account_col.in_(allow))

    async def assert_account_visible(self, account_id: uuid.UUID) -> None:
        """Full Iron-Rule-4 write-side guard for flows that take an
        `account_id` parameter and never load the row (F-06):

        1. tenancy — the account must exist in the actor's org
           (404-shaped `NotFound`, never confirming foreign existence);
        2. region — region-scoped actors may not write against an
           out-of-region account;
        3. restricted-partner — the allow-list overlay, most-restrictive-wins.
        """
        # Already cleared for this actor in this request — see `__init__`.
        if account_id in self._verified_accounts:
            return
        from src.models.account import Account

        # The ID is selected ALONGSIDE the region, and existence is judged on
        # the ROW rather than on the region's value. Selecting only
        # `region_id` conflated two different answers the moment 0077 made it
        # nullable: an account that does not exist and an account with no
        # territory both came back as `None`, so a legitimate region-less
        # account was reported as "Account not found." — and nothing could be
        # written against it. No contact, no deal, no activity.
        row = (
            await self.session.execute(
                select(Account.id, Account.region_id)
                .where(Account.org_id == self.org_id)
                .where(Account.id == account_id)
            )
        ).first()
        if row is None:
            from src.core.exceptions import NotFound

            raise NotFound("Account not found.")
        acct_region = row.region_id
        # A region-scoped actor cannot write against an account outside their
        # region — and an account with NO region is outside it, because there
        # is nothing to match. Fail closed: the actor cannot see the account in
        # any list either, so allowing the write would let them attach records
        # to something invisible to them.
        if not self.region_allows(acct_region):
            raise PermissionDenied(
                "Cannot write against an out-of-region account."
                if acct_region is not None
                else "This account has no region set, so a region-scoped user "
                "cannot write against it. Set its region first.",
                details={"account_id": str(account_id)},
            )
        allow = await self.get_allowed_account_ids()
        if allow is not None and account_id not in allow:
            raise PermissionDenied(
                "Account is outside your restricted-partner allow-list.",
                details={"account_id": str(account_id)},
            )
        # Cleared. Recorded only AFTER every check has passed, so a refusal is
        # never remembered as a pass.
        self._verified_accounts.add(account_id)

    async def resolve_owner_id(self, data: dict[str, Any]) -> uuid.UUID | None:
        """Resolve an imported row's owner from `owner_email`, else `owner_name`.

        SHARED (2026-08-21). Written for the spreadsheet importer, then needed
        verbatim by the Dynamics migration, which had been stamping the
        importing admin on every record — 732 leads all owned by "Local
        Admin". Two copies of this judgement would drift, so it lives here
        (rule 12) beside the other shared guards.

        Deliberately NOT defaulted to the importing admin. `convert_lead`
        states the rule for the whole codebase — "the converting actor (often
        marketing/ops ... not the rep) must never silently become the owner" —
        and an import is the same situation at scale: one ops user uploading a
        file would otherwise take ownership of a whole team's pipeline, and
        every ranked queue, quota roll-up and notification would follow them
        instead of the real seller. An unresolvable owner is refused, not
        swallowed, because a wrong owner is invisible in the data.

        Email wins when both are present: it is unique by construction, whereas
        two people can share a full name. A name matching more than one active
        user is REFUSED rather than resolved to the first hit — picking one
        would silently hand a rep's deals to their namesake.
        """
        # Local imports mirror this module's style (avoids import cycles).
        from src.core.exceptions import Validation
        from src.models.user import User

        raw_email = (data.get("owner_email") or "").strip()
        name = (data.get("owner_name") or data.get("owner") or "").strip()
        # A column called owner_email routinely carries a NAME — every export
        # that has a single "Owner" column maps to it, and a real file read
        # "owner_email: Dev SalesRep". Refusing that row taught the user
        # nothing except that the importer is fussy, while the name path right
        # below resolves it correctly and keeps its own ambiguity refusal. So
        # the value is judged by what it IS, not by the column it arrived in:
        # an address needs an "@", and anything else is treated as a name.
        email = raw_email if "@" in raw_email else ""
        if not name and raw_email and not email:
            name = raw_email
        if not email and not name:
            return None

        if email:
            uid = (
                await self.session.execute(
                    select(User.id)
                    .where(User.org_id == self.org_id)
                    .where(func.lower(User.email) == email.lower())
                    .where(User.is_active.is_(True))
                    .limit(1)
                )
            ).scalar_one_or_none()
            if uid is None:
                raise Validation(
                    f"Owner not found or inactive: {email!r}. Create the user "
                    "first, or clear the owner_email column to import "
                    "unassigned.",
                )
            return uid

        # Name path: match "First Last" case-insensitively, collapsing runs of
        # whitespace on both sides so "Hema  Attibele" still matches.
        wanted = re.sub(r"\s+", " ", name).lower()
        full = func.lower(
            func.regexp_replace(
                func.concat(User.first_name, " ", User.last_name),
                r"\s+",
                " ",
                "g",
            )
        )
        matches = (
            await self.session.execute(
                select(User.id, User.email)
                .where(User.org_id == self.org_id)
                .where(User.is_active.is_(True))
                .where(full == wanted)
                .limit(2)
            )
        ).all()
        if not matches:
            raise Validation(
                f"Owner not found or inactive: {name!r}. Use owner_email, or "
                "check the spelling against Settings → Users.",
            )
        if len(matches) > 1:
            raise Validation(
                f"Owner name {name!r} matches more than one active user — use "
                "owner_email to say which one.",
            )
        return matches[0][0]

    # ── Read ─────────────────────────────────────────────────────────────

    async def assert_contact_on_account(
        self,
        contact_id: uuid.UUID,
        account_id: uuid.UUID,
        *,
        label: str = "Primary contact",
    ) -> None:
        """A contact FK must point at the entity's OWN account, not merely
        the same org — a wrong-account contact corrupts the buying committee,
        relationship intelligence, and send-recipient logic downstream.

        Keeps F-06 semantics: cross-org → 404-shaped NotFound (existence
        never confirmed); in-org but wrong-account → Validation.
        """
        from src.models.contact import Contact

        # `.first()` not `.scalar_one_or_none()`: since 0065 a contact's
        # account may legitimately be NULL, and scalar_one_or_none() collapses
        # "no such contact" and "contact with no account" into the same None —
        # which would report a real person as not found.
        row = (
            await self.session.execute(
                select(Contact.account_id)
                .where(Contact.org_id == self.org_id)
                .where(Contact.id == contact_id)
            )
        ).first()
        if row is None:
            from src.core.exceptions import NotFound

            raise NotFound(f"{label} not found.")
        contact_account = row[0]
        if contact_account is None:
            # The contact exists but has no employer (a migrated cold record).
            # Attaching it to a deal's account would be a silent reparenting,
            # so refuse and say exactly what is wrong.
            from src.core.exceptions import Validation

            raise Validation(
                f"{label} has no account. Assign the contact to this account "
                "before linking it here.",
                details={
                    "contact_id": str(contact_id),
                    "account_id": str(account_id),
                    "reason": "contact_unparented",
                },
            )
        if contact_account != account_id:
            from src.core.exceptions import Validation

            raise Validation(
                f"{label} does not belong to this account.",
                details={
                    "contact_id": str(contact_id),
                    "account_id": str(account_id),
                },
            )

    async def assert_recipient_connected(self, contact: Any, opp: Any) -> None:
        """A customer-visible send goes only to a recipient CONNECTED to the
        deal: a contact of the deal's account, or a contact with a logged
        Activity on the deal (the J001 zero-input case — the person in the
        room). Anything else is a wrong-company send waiting to happen.

        Shared by every caller that can create or execute a customer send
        (QuoteService.submit_send, the engine's send handlers) — one check,
        not a copy that can drift (CLAUDE.md rule 12).
        """
        # No address, no send (0066). Checked FIRST and by name, so the refusal
        # names the person and the missing field instead of surfacing later as a
        # provider-level error about a null recipient.
        if not (getattr(contact, "email", None) or "").strip():
            from src.core.exceptions import Validation

            name = (
                " ".join(
                    p
                    for p in [getattr(contact, "first_name", ""), getattr(contact, "last_name", "")]
                    if p
                ).strip()
                or "This contact"
            )
            raise Validation(
                f"{name} has no email address, so nothing can be sent to them. "
                "Add an address to the contact first.",
                details={
                    "contact_id": str(getattr(contact, "id", "")),
                    "reason": "contact_has_no_email",
                },
            )
        if contact.account_id is not None and contact.account_id == opp.account_id:
            return
        from src.models.activity_transcript import Activity

        linked = (
            await self.session.execute(
                select(Activity.id)
                .where(
                    Activity.org_id == self.org_id,
                    Activity.opportunity_id == opp.id,
                    Activity.contact_id == contact.id,
                )
                .limit(1)
            )
        ).scalar_one_or_none()
        if linked is None:
            from src.core.exceptions import Validation

            raise Validation(
                "Recipient is not connected to this deal — not a contact of "
                "the deal's account and not a logged participant on the deal.",
                details={
                    "contact_id": str(contact.id),
                    "opportunity_id": str(opp.id),
                },
            )

    async def assert_assignable_owner(self, user_id: uuid.UUID) -> None:
        """An owner FK must point at an ACTIVE user in the actor's org —
        an out-of-org or deactivated owner orphans the record (the org
        filter means the "owner" can never see it). One home for every
        owner write (lead reassign, contact create/update/bulk, action
        items) — F-06 semantics: cross-org → 404-shaped NotFound.

        Memoised per request for the same reason as `assert_account_visible`:
        an import names a handful of owners across thousands of rows. Only a
        PASS is remembered.
        """
        from src.models.user import User

        if user_id in self._verified_owners:
            return

        row = (
            await self.session.execute(
                select(User.is_active, User.division, User.role)
                .where(User.org_id == self.org_id)
                .where(User.id == user_id)
            )
        ).first()
        if row is None:
            from src.core.exceptions import NotFound

            raise NotFound("Owner not found.")
        is_active, owner_division, owner_role = row
        if not is_active:
            from src.core.exceptions import Validation

            raise Validation(
                "Owner is deactivated — records cannot be assigned to an " "inactive user.",
                details={"owner_user_id": str(user_id)},
            )
        # DIVISION (2026-11-25). A record owned by somebody in the other
        # division is a record its owner can never open — the partition hides
        # it from them — so it would be orphaned the moment it was assigned.
        # Administrators sit above the partition and may own either.
        from src.core.division import DIVISION_SWITCH_ROLES, normalize_division

        owner_role_value = getattr(owner_role, "value", owner_role)
        if owner_role_value not in DIVISION_SWITCH_ROLES:
            # An unreadable division on the OWNER refuses the assignment rather
            # than the request: this is somebody else's corrupt row, and the
            # actionable answer is "pick somebody else", not a 500 on a form
            # that was filled in correctly.
            try:
                owner_div = normalize_division(owner_division)
            except ValueError:
                owner_div = None
            if owner_div != self.division:
                from src.core.exceptions import Validation

                where = f"{owner_div.title()} division" if owner_div else "another division"
                raise Validation(
                    f"That person works in the {where}, so they couldn't see "
                    "this record. Pick someone from your division.",
                    details={"owner_user_id": str(user_id), "code": "owner_other_division"},
                )
        # Cleared, and recorded only here — after every refusal.
        self._verified_owners.add(user_id)

    async def assert_owner_role_allowed(
        self, user_id: uuid.UUID, allowed_roles: tuple[str, ...], *, label: str
    ) -> None:
        """The prospective owner's ROLE must be able to work the record.

        Deliberately SEPARATE from `assert_assignable_owner` rather than folded
        into it: that guard is shared by contacts, bulk contact import and
        action items, where a marketing_lead owning the row is correct. Adding a
        pipeline-role test there would refuse those legitimate writes.

        Runs AFTER `assert_assignable_owner`, so "no such user" and "user is
        deactivated" keep their own clearer answers and this only ever speaks to
        the role. Refusal names the role and the destination, because the caller
        picked a real person from a directory and deserves to know why that
        person cannot hold this record (see OPPORTUNITY_OWNER_ROLES for why an
        unwritable owner is worse than a refused reassignment).
        """
        from src.models.user import User

        role = (
            await self.session.execute(
                select(User.role).where(User.org_id == self.org_id).where(User.id == user_id)
            )
        ).scalar_one_or_none()
        if role is None:
            from src.core.exceptions import NotFound

            raise NotFound("Owner not found.")
        role_value = role.value if hasattr(role, "value") else str(role)
        if role_value not in allowed_roles:
            from src.core.exceptions import Validation

            raise Validation(
                f"A {humanize_role(role_value)} cannot own {label} — they have "
                "no permission to work it, so the record would be stranded. "
                "Pick someone who can.",
                details={
                    "owner_user_id": str(user_id),
                    "owner_role": role_value,
                    "allowed_any_of": sorted(allowed_roles),
                },
            )

    async def assert_in_org(self, model: type, row_id: uuid.UUID, *, label: str) -> None:
        """Verify a referenced row belongs to the actor's org before writing
        its id as a foreign key (F-06). 404-shaped so a probe can never
        confirm that a foreign row exists."""
        exists = (
            await self.session.execute(
                select(model.id).where(model.org_id == self.org_id).where(model.id == row_id)
            )
        ).scalar_one_or_none()
        if exists is None:
            from src.core.exceptions import NotFound

            raise NotFound(f"{label} not found.")

    async def assert_region_in_org(self, region_id: uuid.UUID | None) -> None:
        """A region named on a write must belong to the actor's org.

        FINDING R-1. Every service that accepts a `region_id` guarded the
        REGION layer — `if self.is_region_scoped and region_id !=
        self.actor.region_id` — and nothing guarded the TENANT layer. Those
        are different questions, and the second was never asked: `assert_in_org`
        was called for accounts, contacts, offerings and leads, never once for
        a region.

        It went unnoticed because the region check LOOKS like a tenancy check
        at a glance, and because `is_region_scoped` excludes the roles that do
        most of the writing — `org_admin`, `exec`, and since the 2026-08-12
        amendment `sales_rep` and `sales_manager` too. For those actors the
        branch simply never ran, so a `region_id` from any organization was
        written straight through to the INSERT.

        What stopped it being a leak was Phase 12: all five region foreign keys
        carry a composite `(org_id, region_id)` constraint, so the database
        refused the row. That is defence in depth doing exactly its job — but
        the caller got a 500 out of an unhandled `IntegrityError`, and the
        request transaction aborted, taking any other write in the handler with
        it. A tenancy refusal must be a 4xx the caller can act on.

        NULL IS LEGAL AND RETURNS EARLY. A region-less lead is a real state
        (0076), and "Unassigned" is the NULL bucket on every filter. Guarding
        NULL here would refuse rows the product deliberately allows — the one
        way this fix could break the tenant it is meant to protect.

        404-shaped, because `assert_in_org` is: a probe must not be able to
        tell another org's region from one that was never there.
        """
        if region_id is None:
            return
        from src.models.region import Region

        await self.assert_in_org(Region, region_id, label="Region")

    async def assert_all_in_org(self, model: type, ids: list[uuid.UUID], *, label: str) -> None:
        """Every id in a batch must belong to the actor's org, or NOTHING is
        applied (ISO-06).

        THE TENANT LAYER ONLY, AND THAT IS THE WHOLE DESIGN. The bulk
        endpoints fetch through `_scoped_by_ids` / `_scoped_contacts`, which
        apply all three Iron-Rule-4 layers and silently DROP whatever the
        actor cannot see. For the region and partner layers that is a
        deliberate choice — the docstrings say "no leak via row count", and
        they are right, because a count of the actor's own flipped rows tells
        them nothing about anyone else.

        What it also does is HALF-APPLY a batch, which ISO-06 forbids: a
        caller asks for fifty and gets forty-seven with no way to learn which
        three, or why. This guard refuses that batch instead — but only when
        the stray id is outside the actor's ORG.

        Three properties, each load-bearing:

          * NO `is_deleted` FILTER. An already-soft-deleted row still resolves
            here, so re-deleting a stale grid selection stays the no-op it has
            always been. `test_bulk_lifecycle_live.py` asserts exactly that
            (`bulk_soft_delete(ids) == 0` on a second call), and it is what
            makes this change safe to ship to a live tenant. Filtering deleted
            rows out would turn every stale selection into a refused batch.
          * NO REGION OR PARTNER PREDICATE. Those layers keep skipping
            silently. They are reachable INSIDE one org today — a
            `restricted_partner` whose allow-list changes between page load
            and submit — so refusing there would be a regression for the
            tenant this programme exists not to disturb.
          * A COUNT, NEVER THE IDS. "3 of 50 were not found" is diagnosable
            for a real user and useless to an attacker: a foreign id and a
            fictional one are reported identically, so this never confirms
            that a row exists in another tenant.

        404-shaped like `assert_in_org`, for the same reason.
        """
        unique = {i for i in ids if i is not None}
        if not unique:
            return
        found = set(
            (
                await self.session.execute(
                    select(model.id).where(model.org_id == self.org_id).where(model.id.in_(unique))
                )
            )
            .scalars()
            .all()
        )
        missing = unique - found
        if missing:
            from src.core.exceptions import NotFound

            raise NotFound(
                f"{len(missing)} of {len(unique)} {label} were not found. " "No changes were made.",
                details={"requested": len(unique), "not_found": len(missing)},
            )

    # ------------------------------------------------------------------ audit

    async def write_audit(
        self,
        *,
        action: str,
        entity_type: str,
        entity_id: uuid.UUID | None = None,
        context: dict[str, Any] | None = None,
    ) -> None:
        """Append-only audit record. Part of the business transaction.

        Failure to write audit FAILS the transaction (Iron Rule 5 — agents,
        Iron Rule 4 — tenancy actions, NFR-06 — all mutations).
        """
        self.session.add(
            AuditLog(
                org_id=self.actor.org_id,
                user_id=self.actor.user_id,
                action=action,
                entity_type=entity_type,
                entity_id=entity_id,
                context=context or {},
            )
        )
        await self.session.flush()

    def require_role(self, *allowed: str) -> None:
        if self.actor.role not in allowed:
            raise PermissionDenied(
                f"The {humanize_role(self.actor.role)} role isn't permitted for this action.",
                details={"required": list(allowed)},
            )
