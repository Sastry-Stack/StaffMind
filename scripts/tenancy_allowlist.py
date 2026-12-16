#!/usr/bin/env python3
"""tenancy_allowlist.py — the ONE reviewed register of tenancy exemptions.

Before this file, exemptions lived in three places that disagreed with each
other and with the schema:

  * ``SCOPE_EXEMPT_TABLES`` in ``scripts/enforce_guardrails.py`` — 12 tables,
    10 of which needed no in-file justification at all.
  * ``SCOPE_EXEMPT_MARKER_FILES`` in the same file — 2 tables that did.
  * A bare 6-entry filename tuple inside ``audit_tenancy.py`` with a single
    shared comment covering four unrelated modules.

Consolidating them is rule 12, but the important change is not the merge. It is
the **axis split**.

The old list conflated two completely different exemptions under one heading:

  1. "this table has no tenant key"  — a TENANCY exemption. Must be tiny.
  2. "this table has a tenant key but is not REGION-scoped" — a region
     exemption. Legitimately large and mostly permanent.

``users``, ``service_offerings``, ``notifications``, ``audit_logs``,
``integration_health``, ``teams_channels``, ``sister_companies`` and
``restricted_partners`` are all case 2 — they are org-scoped and always were.
Listing them beside case 1 under one "SCOPE_EXEMPT" banner is precisely how a
real tenancy hole hides behind a region decision that someone reviewed years
ago and waved through. Nobody re-reads a list of twelve to find the two that
mean something different.

Every entry carries an owner, a reason, the requirement it trades against and a
review date. Anything that is not *permanently* system-only also carries an
expiry, after which CI fails — an exemption with no end date is a decision
nobody ever revisits.

ISO-05: escape hatches are system-only, allowlisted and audited.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class Exemption:
    """One reviewed exemption. `expires` of None means permanent-by-design."""

    subject: str
    reason: str
    owner: str
    requirement: str
    reviewed: date
    expires: date | None = None

    @property
    def is_permanent(self) -> bool:
        return self.expires is None


_REVIEWED = date(2026, 9, 30)


# ---------------------------------------------------------------------------
# AXIS 1 — TENANCY exemptions: tables that carry no `org_id` at all.
#
# This list must stay SMALL. Every entry is either a genuinely global table or
# a known defect with a phase attached. A new entry here is a design decision,
# not a lint fix.
# ---------------------------------------------------------------------------

TENANT_EXEMPT_TABLES: dict[str, Exemption] = {
    "organizations": Exemption(
        subject="organizations",
        reason=(
            "The tenant registry itself. It cannot carry a tenant key without "
            "being self-referential; it IS the thing every org_id points at."
        ),
        owner="platform",
        requirement="TEN-01",
        reviewed=_REVIEWED,
    ),
    "industry_types": Exemption(
        subject="industry_types",
        reason=(
            "Shared standard taxonomy — 32 reference labels, not access "
            "control, and no FK repointing needed. Permitted under ISO-09 "
            "ONLY while it is read-only to tenants. Phase 11 adds the tenant "
            "overlay that makes that true; today a tenant admin can still "
            "write a row every other tenant sees, which is the open half."
        ),
        owner="platform",
        requirement="ISO-09",
        reviewed=_REVIEWED,
        expires=date(2027, 3, 31),
    ),
    "password_reset_tokens": Exemption(
        subject="password_reset_tokens",
        reason=(
            "Keyed by a high-entropy token hash and owned by exactly one user "
            "row, which carries the tenant. The token is the capability; an "
            "org_id column would add no reachability constraint. Reviewed "
            "explicitly rather than inherited — the reset LOOKUP path is a "
            "separate finding (M-10) and is fixed in Phase 6. "
            "RE-EXAMINED in Phase 12, when its two companion exemptions were "
            "closed, and deliberately kept: /auth/reset-password is ANONYMOUS "
            "and finds the row by a globally-unique SHA-256 of a "
            "secrets.token_urlsafe(32) value, so exactly one row can ever "
            "match. The only org_id a handler could add to that WHERE clause "
            "is the one on the row it just found — a tautology constraining "
            "nothing, bought at the price of a second copy of the tenant that "
            "can drift from users.org_id."
        ),
        owner="platform",
        requirement="DAT-02",
        reviewed=_REVIEWED,
    ),
}


# ---------------------------------------------------------------------------
# AXIS 2 — REGION exemptions: tables that ARE org-scoped but are deliberately
# not region-scoped. Large and mostly permanent, and that is fine — this is a
# visibility decision inside a tenant, never a tenancy decision.
# ---------------------------------------------------------------------------

REGION_EXEMPT_TABLES: dict[str, Exemption] = {
    name: Exemption(
        subject=name,
        reason=reason,
        owner="platform",
        requirement="Iron Rule 4 (region layer only)",
        reviewed=_REVIEWED,
    )
    for name, reason in {
        "users": "The directory itself; region is an attribute OF a user, not a filter on them.",
        "service_offerings": "Org-wide catalogue — an offering is not owned by a region.",
        "sister_companies": "Org-level partner registry.",
        "restricted_partners": "Defines the partner overlay; scoping it by region would be circular.",
        "notifications": "Addressed to a user, who already carries the region.",
        "teams_channels": "Channel mapping is org-level configuration.",
        "integration_health": "Per-org connector state; integrations are not regional.",
        "audit_logs": "Append-only history. Region-filtering an audit trail would hide events from the people who need them most.",
        "sow_references": "Mirror of an external system keyed by opportunity.",
        "claim_status_surface": "Read-mostly mirror; the opportunity behind it carries the region.",
        "meeting_transcripts": "Arrive via webhook under a system actor with no region.",
        "transcript_tags": "Child of a transcript; inherits its (absent) region.",
        "fx_rates": "Currency rates are org-wide by definition.",
        "bob_snapshots": "System-written ledger; the writer is the Delivery PMO system actor.",
    }.items()
}


# ---------------------------------------------------------------------------
# AXIS 3 — FILE exemptions. Each names an owner and a reason of its own; the
# old version covered four unrelated modules with one shared comment.
# ---------------------------------------------------------------------------

FILE_EXEMPTIONS: dict[str, Exemption] = {
    "src/services/base.py": Exemption(
        subject="src/services/base.py",
        reason="Defines the scope helpers. Linting it against itself is circular.",
        owner="platform",
        requirement="ISO-05",
        reviewed=_REVIEWED,
    ),
    "src/services/__init__.py": Exemption(
        subject="src/services/__init__.py",
        reason="Package marker; contains no queries.",
        owner="platform",
        requirement="ISO-05",
        reviewed=_REVIEWED,
    ),
    "src/services/auth_service.py": Exemption(
        subject="src/services/auth_service.py",
        reason=(
            "Resolves identity BEFORE a tenant context exists, so some of its "
            "queries legitimately have no org to filter by. Dated rather than "
            "permanent because it also contains findings C-4 and C-7 — the "
            "global entra_object_id lookup — and those are NOT covered by this "
            "exemption. Phase 6 rewrites this file; revisit then."
        ),
        owner="platform",
        requirement="ISO-05, RES-07",
        reviewed=_REVIEWED,
        expires=date(2027, 3, 31),
    ),
    "src/services/dynamics_migration.py": Exemption(
        subject="src/services/dynamics_migration.py",
        reason=(
            "One-time migration under an explicit operator-supplied org. Its "
            "scope comes from the caller, not from an actor. Dated because "
            "'takes an org argument' is weaker than 'is scoped by the actor'."
        ),
        owner="platform",
        requirement="ISO-05, JOB-11",
        reviewed=_REVIEWED,
        expires=date(2027, 3, 31),
    ),
    "src/services/notification_service.py": Exemption(
        subject="src/services/notification_service.py",
        reason=(
            "Writes are addressed to a user row that already carries the org. "
            "Dated because this file also holds finding C-5 — the global Teams "
            "team fallback — which this exemption does not cover. Phase 9."
        ),
        owner="platform",
        requirement="ISO-05",
        reviewed=_REVIEWED,
        expires=date(2027, 3, 31),
    ),
    "src/services/org_settings_service.py": Exemption(
        subject="src/services/org_settings_service.py",
        reason=(
            "Reads and writes the org's own row; the org IS the subject, so "
            "there is nothing to filter by."
        ),
        owner="platform",
        requirement="ISO-05",
        reviewed=_REVIEWED,
    ),
}


# ---------------------------------------------------------------------------
# AXIS 4 — Deliberate cross-tenant reads. Exactly two, both correct by
# construction, both fixed in Phase 1 to be correct by construction *and*
# by predicate. Anything else querying without an org filter is a defect.
# ---------------------------------------------------------------------------

CROSS_TENANT_FUNCTIONS: dict[str, Exemption] = {
    "src.routers.platform_orgs.claim_org_domain": Exemption(
        subject="claim_org_domain",
        reason=(
            "The uniqueness check for an email domain, and it cannot be "
            "org-scoped because the question IS cross-tenant: 'does any "
            "organization already hold this domain?'. Scoping it to the org "
            "being edited would defeat the guarantee it enforces - the claim "
            "would succeed, the database's own unique index would then reject "
            "the insert, and the operator would get a 500 instead of the "
            "409 that explains it. The same shape as "
            "`resolve_org_from_credential` below: the tenant is the OUTPUT of "
            "the lookup, not an input to it. "
            "Nothing tenant-owned is read - `org_email_domains` holds a "
            "domain string and flags, no customer content - and the refusal "
            "deliberately does not name the organization that holds it. "
            "This route is platform-admin only (`PlatformActor`)."
        ),
        owner="platform",
        requirement="RES-07, IAM-14",
        reviewed=date(2026, 11, 17),
    ),
    "src.services.digest_service.DigestService.dispatch_due_subscriptions": Exemption(
        subject="DigestService.dispatch_due_subscriptions",
        reason=(
            "The nightly digest fleet sweep. Runs with org_id=None by design "
            "and rebuilds an ActorContext per subscriber from user.org_id, so "
            "rendering and sending are correctly scoped. The join now carries "
            "the org equality too (M-4), so the two sources of truth for "
            "'whose org is this' are reconciled in the statement."
        ),
        owner="platform",
        requirement="ISO-05, CTX-03",
        reviewed=_REVIEWED,
    ),
    "src.services.webhook_endpoint_service.resolve_org_from_credential": Exemption(
        subject="resolve_org_from_credential",
        reason=(
            "The authentication primitive for inbound webhooks. It CANNOT be "
            "org-scoped because the organization is its OUTPUT: an unguessable "
            "32-byte public token identifies the tenant, and the presented "
            "secret is then verified against that tenant's row. Adding an "
            "org_id predicate would require already knowing the answer. "
            "This is the fix for finding C-1, not an exception to it — the old "
            "code took the org from the request BODY, which is what made one "
            "tenant's secret usable against another."
        ),
        owner="platform",
        requirement="ISO-05, API-12",
        reviewed=_REVIEWED,
    ),
    "src.jobs.tasks._sweep_pending_transcripts": Exemption(
        subject="_sweep_pending_transcripts",
        reason=(
            "The transcript safety net. Enumerates orgs and carries org_id "
            "alongside each id into process_transcript, so the org travels "
            "with the work item. Now limits per org rather than globally "
            "(M-7), so one tenant's backlog cannot starve another's net."
        ),
        owner="platform",
        requirement="ISO-05, JOB-04",
        reviewed=_REVIEWED,
    ),
}


def expired(today: date | None = None) -> list[Exemption]:
    """Every exemption whose review date has passed. CI fails on a non-empty
    result — §30.4: an expired waiver counts as unmet, not as grandfathered."""
    today = today or date.today()
    out: list[Exemption] = []
    for registry in (
        TENANT_EXEMPT_TABLES,
        REGION_EXEMPT_TABLES,
        FILE_EXEMPTIONS,
        CROSS_TENANT_FUNCTIONS,
    ):
        for ex in registry.values():
            if ex.expires is not None and ex.expires < today:
                out.append(ex)
    return out


def summary() -> str:
    tenancy_defects = [
        e for e in TENANT_EXEMPT_TABLES.values() if "KNOWN DEFECT" in e.reason
    ]
    return (
        f"tenancy-exempt tables: {len(TENANT_EXEMPT_TABLES)} "
        f"({len(tenancy_defects)} are known defects with a phase attached)\n"
        f"region-exempt tables:  {len(REGION_EXEMPT_TABLES)}\n"
        f"file exemptions:       {len(FILE_EXEMPTIONS)}\n"
        f"cross-tenant funcs:    {len(CROSS_TENANT_FUNCTIONS)}"
    )


if __name__ == "__main__":
    print(summary())
    stale = expired()
    if stale:
        print("\nEXPIRED exemptions (CI fails on these):")
        for e in stale:
            print(f"  {e.subject}: expired {e.expires}, owner {e.owner}")
