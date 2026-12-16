"""Org provisioning — never-empty operational catalogs.

A fresh org (or a fresh database) must not dead-end: lead capture needs
sources + statuses, opportunities need service offerings, and LOGIN itself
needs at least one region (regions are global). Migrations only seeded orgs
that existed when they ran, and there is no production org-create path that
seeds catalogs — so a new tenant started empty and login 500'd on "No regions
seeded yet."

This module lazily + idempotently ensures the minimal enterprise-sensible
defaults, mirroring `ensure_default_lead_sources` / `ensure_default_lead_statuses`.
It is wired as self-heal on the catalog reads AND at the auth boundary (so an
empty regions table can't block login). Every ensure_* is a no-op once rows
exist, so manual admin config always wins — this only ever fills a true void.
"""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from src.models.industry_type import IndustryType
from src.models.org_email_domain import OrgEmailDomain
from src.models.organization import Organization
from src.models.region import Region
from src.models.service_offering import ServiceOffering
from src.services.lead_source_service import ensure_default_lead_sources
from src.services.lead_status_display_service import ensure_default_lead_statuses

# Regions are ORG-SCOPED since Phase 11 — `code` is unique per org, so two
# customers may each operate a "US". "US" MUST be present in every org: the SSO
# auth path places a new user in region "US" by default.
# These mirror scripts/seed_dev_data.py REGIONS (the canonical operating set).
DEFAULT_REGIONS: list[dict[str, str]] = [
    {"code": "US",    "name": "United States", "default_currency": "USD"},
    {"code": "AU",    "name": "Australia",     "default_currency": "AUD"},
    {"code": "IN-AS", "name": "India / Asia",  "default_currency": "INR"},
    {"code": "ME",    "name": "Middle East",   "default_currency": "AED"},
]

# Service offerings are org-scoped. Mirror scripts/seed_dev_data.py so the
# Opportunity / Lead-convert pickers are populated out of the box.
DEFAULT_SERVICE_OFFERINGS: list[dict[str, str]] = [
    {"code": "INT", "name": "Integration"},
    {"code": "ART", "name": "Artchestra"},
    {"code": "CLD", "name": "Cloud"},
]

# Industry types are GLOBAL (UAT fix 2026-08-25 — see IndustryType model for
# why a single shared list, not per-org). A broad standard-taxonomy list so
# most users find theirs immediately; "add new" (CATALOG_CREATE_ROLES,
# open to whoever could previously type anything into the old free-text
# field) covers the genuine outlier.
DEFAULT_INDUSTRY_TYPES: list[str] = [
    "Aerospace & Defense", "Agriculture", "Automotive", "Banking",
    "Biotechnology", "Chemicals", "Construction", "Consumer Goods",
    "E-commerce", "Education", "Energy & Utilities", "Financial Services",
    "Food & Beverage", "Government & Public Sector", "Healthcare",
    "Hospitality & Travel", "Information Technology", "Insurance",
    "Legal Services", "Logistics & Transportation", "Manufacturing",
    "Media & Entertainment", "Mining & Metals", "Non-Profit",
    "Oil & Gas", "Pharmaceuticals", "Professional Services",
    "Real Estate", "Retail", "Software & SaaS", "Telecommunications",
    "Textiles & Apparel",
]


async def ensure_default_regions(session: AsyncSession, org_id: uuid.UUID) -> int:
    """Seed the default regions for ONE org, iff that org has none.

    Returns the number of rows inserted (0 when the org already has regions).
    This is the login-critical seeder: the auth flows require the org to have
    >= 1 region to place a new user, and without it login/registration hard-fails.

    THE BUG THIS SIGNATURE FIXES
    ----------------------------
    The emptiness probe used to count the WHOLE table with no org filter, so
    once org #1 had seeded it, every org created afterwards got zero regions
    and silently inherited org #1's — which is how a second tenant's users came
    to be filed under the first tenant's territories. The count below is
    per-org, which is the whole correction.
    """
    existing = (
        await session.execute(
            select(func.count())
            .select_from(Region)
            .where(Region.org_id == org_id)
        )
    ).scalar_one()
    if existing:
        return 0

    stmt = (
        pg_insert(Region)
        .values([
            {
                "org_id": org_id,
                "code": d["code"],
                "name": d["name"],
                "default_currency": d["default_currency"],
                "is_active": True,
            }
            for d in DEFAULT_REGIONS
        ])
        # Race-safe: a concurrent first-login can't create duplicates. The
        # conflict target is the per-org unique, matching uq_regions_org_code.
        .on_conflict_do_nothing(index_elements=["org_id", "code"])
    )
    await session.execute(stmt)
    return len(DEFAULT_REGIONS)


async def ensure_default_industry_types(session: AsyncSession) -> int:
    """Seed the standard industry list iff the GLOBAL industry_types table
    is empty. Returns the number of rows inserted (0 once seeded).

    Safe to call on every /industry-types read, same idiom as
    `ensure_default_regions`."""
    existing = (
        await session.execute(select(func.count()).select_from(IndustryType))
    ).scalar_one()
    if existing:
        return 0

    stmt = (
        pg_insert(IndustryType)
        .values([{"name": name, "is_active": True} for name in DEFAULT_INDUSTRY_TYPES])
        # Race-safe: a concurrent first-read can't create duplicates (name unique).
        .on_conflict_do_nothing(index_elements=["name"])
    )
    await session.execute(stmt)
    return len(DEFAULT_INDUSTRY_TYPES)


async def ensure_default_service_offerings(
    session: AsyncSession, org_id: uuid.UUID
) -> int:
    """Seed the default service offerings — for the PLATFORM org only.

    `DEFAULT_SERVICE_OFFERINGS` is INT / ART / CLD: Integration, Artchestra,
    Cloud. Those are Pinacca's own product lines. Seeding them into a customer
    tenant is wrong twice over — it fills their pickers with services they do
    not sell, and it discloses the vendor's portfolio to them. A second tenant
    turns a harmless dev convenience into both.

    So the defaults now follow the platform org and nobody else. A customer
    defines their own offerings, which the onboarding checklist already asks
    for; opportunity create refuses without one, so the absence is loud rather
    than silently wrong.

    Returns the number of rows inserted (0 when the org already had offerings,
    and 0 for every non-platform org).
    """
    is_platform = (
        await session.execute(
            select(Organization.is_platform).where(Organization.id == org_id)
        )
    ).scalar_one_or_none()
    if not is_platform:
        return 0

    existing = (
        await session.execute(
            select(func.count())
            .select_from(ServiceOffering)
            .where(ServiceOffering.org_id == org_id)
        )
    ).scalar_one()
    if existing:
        return 0

    stmt = (
        pg_insert(ServiceOffering)
        .values([
            {
                "org_id": org_id,
                "code": d["code"],
                "name": d["name"],
                "is_active": True,
            }
            for d in DEFAULT_SERVICE_OFFERINGS
        ])
        .on_conflict_do_nothing(index_elements=["org_id", "code"])
    )
    await session.execute(stmt)
    return len(DEFAULT_SERVICE_OFFERINGS)


async def ensure_org_bootstrap(
    session: AsyncSession, org_id: uuid.UUID
) -> dict[str, int]:
    """Ensure EVERY operational catalog is non-empty for `org_id`.

    Idempotent; returns a per-catalog inserted-count map. This is the single
    "provision this org" entry point — composes the four catalog seeders
    (regions is global, the rest are org-scoped). Safe to call on any
    authenticated entry point; a no-op once the org is provisioned.
    """
    return {
        "regions": await ensure_default_regions(session, org_id),
        "lead_sources": await ensure_default_lead_sources(session, org_id),
        "lead_statuses": await ensure_default_lead_statuses(session, org_id),
        "service_offerings": await ensure_default_service_offerings(session, org_id),
    }


#: Slugs an organization may never claim (LIF-03). Two kinds, and both matter:
#: names that would collide with a route segment or an internal concept, and
#: names that let one tenant impersonate the platform to a reader. Enforced in
#: `provision_org_with_admin`, so there is no path that bypasses it.
RESERVED_ORG_SLUGS: frozenset[str] = frozenset({
    "admin", "api", "platform", "system", "internal", "www", "static",
    "health", "auth", "login", "logout", "sso", "webhooks", "webhook",
    "default", "none", "null", "new", "unassigned", "support", "billing",
})

#: A slug must be usable in a URL and readable to a human.
MIN_SLUG_LENGTH = 2
MAX_SLUG_LENGTH = 63


def validate_org_slug(slug: str) -> str:
    """Normalise and vet a slug, or refuse with a reason a human can act on."""
    candidate = (slug or "").strip().lower()
    if not candidate:
        raise ValueError("org_slug is required — an organization cannot be anonymous.")
    if candidate in RESERVED_ORG_SLUGS:
        raise ValueError(
            f"org_slug {candidate!r} is reserved. Reserved names either collide "
            "with a route segment or let a tenant impersonate the platform."
        )
    if not (MIN_SLUG_LENGTH <= len(candidate) <= MAX_SLUG_LENGTH):
        raise ValueError(
            f"org_slug must be {MIN_SLUG_LENGTH}-{MAX_SLUG_LENGTH} characters; "
            f"got {len(candidate)}."
        )
    # Stricter than the database CHECK on purpose. The constraint permits
    # `[a-z0-9-]+`, which accepts `-acme`, `acme-` and `a--b`; those are legal
    # storage and poor URL segments. The validator is the human-facing gate and
    # may be tighter than its backstop — what it must never be is looser.
    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", candidate):
        raise ValueError(
            f"org_slug {candidate!r} must be lowercase letters and digits, "
            "optionally separated by single hyphens (no leading, trailing or "
            "repeated hyphens)."
        )
    return candidate


async def provision_org_with_admin(
    session: AsyncSession,
    *,
    org_slug: str,
    admin_email: str,
    admin_first_name: str,
    admin_last_name: str,
    org_name: str,
    org_domain: str = "",
    admin_region_code: str = "US",
) -> dict[str, object]:
    """Make an EMPTY production database usable, and nothing more.

    The gap this closes: with `APP_ENV=production` the only way in is Entra
    SSO, and the SSO path JIT-provisions against an org it looks up by slug —
    so an empty database refuses every login with "No Pinacca organization is
    provisioned in StaffMind yet". The only script that created that org is
    `seed_dev_data.py`, which DEPLOYMENT.md §7 forbids against production
    because it also creates password-less `*.dev@` accounts. There was no
    third option; this is it.

    What it creates: the organization, every operational catalog (via
    `ensure_org_bootstrap` — not a second copy of those lists), and ONE
    org_admin.

    What it deliberately does NOT create: any other user, any password, and
    any business data. The admin row carries `password_hash=None` and
    `entra_object_id=None` on purpose — that is not an unfinished record, it
    is the mechanism. `jit_provision_or_get` LINKS an existing password-less
    row to the Entra identity on first SSO login when the emails match, so the
    named person signs in through the real IdP and arrives as org_admin. A
    password would create a second way in that the org never asked for.

    Idempotent, and idempotent in a way an operator can act on: re-running
    reports what already existed rather than editing it. An existing user at
    that address is never silently promoted — a bootstrap script that can
    grant org_admin to an established account is a privilege-escalation tool.
    """
    from src.models.audit_log import AuditLog
    from src.models.organization import Organization
    from src.models.user import User, UserRole

    email = (admin_email or "").strip().lower()
    if not email or "@" not in email:
        raise ValueError(
            f"admin_email must be a real address; got {admin_email!r}. This is "
            "the person who will sign in via SSO and own the org."
        )

    report: dict[str, object] = {"org_created": False, "admin_created": False}

    slug = validate_org_slug(org_slug)

    # Idempotency is enforced by the STORE, not by a check-then-insert (LIF-02).
    # Two concurrent provisions of the same slug previously raced on the unique
    # index and one of them crashed; now they produce one org and two identical
    # reports. The idiom is the one `ensure_default_regions` already uses.
    #
    # The org is born `provisioning`, NOT `active`. Nothing may sign in or run
    # a job against it until the catalogues are seeded and the administrator
    # exists — so a crash half-way leaves a tenant a platform admin can see and
    # nobody can enter, rather than a half-built one admitting users. The flip
    # to `active` is the last statement of this function.
    await session.execute(
        pg_insert(Organization)
        .values(
            name=org_name,
            slug=slug,
            domain=org_domain or "",
            status="provisioning",
        )
        .on_conflict_do_nothing(index_elements=["slug"])
    )
    org = (
        await session.execute(select(Organization).where(Organization.slug == slug))
    ).scalar_one()
    report["org_created"] = org.status == "provisioning"
    report["org_id"] = str(org.id)
    report["org_slug"] = slug

    # The FIRST org provisioned into an empty deployment is the vendor's own,
    # and carries platform authority. Every org after it is a customer. The
    # partial unique index guarantees only one can ever hold the flag, so this
    # is safe to evaluate on every run; a second provisioning finds the flag
    # already taken and does nothing.
    platform_exists = (
        await session.execute(
            select(Organization.id).where(Organization.is_platform.is_(True)).limit(1)
        )
    ).scalar_one_or_none()
    if platform_exists is None:
        org.is_platform = True
        await session.flush()
    report["is_platform"] = org.is_platform

    # Claim the org's email domain, so its people can actually reach it.
    #
    # `Organization.domain` has always been stored, and it was decorative: a
    # string nothing consulted. Since Phase 6 resolves a login's tenant from
    # the address's domain, an unclaimed domain means a provisioned tenant
    # nobody can sign in to and whose admin cannot even request a password
    # reset — the org exists, and is unreachable.
    #
    # ON CONFLICT DO NOTHING because the domain is globally unique: if another
    # organization already claims it, provisioning must not steal it. The
    # claim silently not happening is the right outcome there — the operator
    # sees the org created and the domain absent, which is recoverable, where
    # moving a domain between tenants would redirect somebody else's logins.
    if org_domain:
        domain_norm = org_domain.strip().lower().lstrip("@")
        if domain_norm:
            await session.execute(
                pg_insert(OrgEmailDomain)
                .values(
                    org_id=org.id, domain=domain_norm,
                    is_verified=False, is_primary=True,
                )
                .on_conflict_do_nothing(index_elements=["domain"])
            )
            await session.flush()
            report["domain_claimed"] = domain_norm

    # Catalogs: regions (login-critical), lead sources, lead statuses,
    # service offerings. Composed, never re-listed.
    report["catalogs"] = await ensure_org_bootstrap(session, org.id)

    # Both lookups are scoped to the org being provisioned (finding C-10).
    # `admin_region_code` defaults to "US" and arrives from the platform API,
    # so unscoped this resolved whichever tenant's "US" the database returned
    # first and stamped it on the new org's first administrator — handing them
    # a region belonging to another customer. Since region is an access-control
    # dimension, that decides what they can see; and since 0086, the composite
    # FK refuses the insert outright rather than filing it wrongly.
    region_id = (
        await session.execute(
            select(Region.id)
            .where(Region.org_id == org.id)
            .where(func.lower(Region.code) == admin_region_code.lower())
        )
    ).scalar_one_or_none()
    if region_id is None:
        region_id = (
            await session.execute(
                select(Region.id).where(Region.org_id == org.id).limit(1)
            )
        ).scalar_one_or_none()
    if region_id is None:
        raise RuntimeError(
            "No regions exist for this org even after provisioning — refusing "
            "to create a user with no region, which Iron Rule 4 would make "
            "invisible."
        )

    existing = (
        await session.execute(
            select(User).where(User.org_id == org.id).where(User.email == email)
        )
    ).scalar_one_or_none()
    if existing is not None:
        report["admin_existing_role"] = existing.role.value if hasattr(
            existing.role, "value") else str(existing.role)
        report["admin_id"] = str(existing.id)
        await _activate(session, org, report)
        return report

    admin = User(
        org_id=org.id,
        email=email,
        first_name=admin_first_name.strip() or email.split("@")[0],
        last_name=admin_last_name.strip() or "Admin",
        role=UserRole.ORG_ADMIN,
        region_id=region_id,
        is_active=True,
        is_locked=False,
        is_restricted_partner=False,
        # Left NULL deliberately — see the docstring. SSO links them on first
        # sign-in; there is no local password to steal or to forget to remove.
        password_hash=None,
        entra_object_id=None,
    )
    session.add(admin)
    await session.flush()
    session.add(AuditLog(
        org_id=org.id,
        user_id=None,          # no actor: this runs before anyone can sign in
        action="org.bootstrap_admin_provisioned",
        entity_type="users",
        entity_id=admin.id,
        context={
            "email": email,
            "role": UserRole.ORG_ADMIN.value,
            "reason": "production bootstrap — first administrator",
            "sign_in": "entra_sso_only (no local password set)",
        },
    ))
    # The session is autoflush=False (src/db/session.py), so without this the
    # audit row sits unflushed until commit — it survives the script, but any
    # caller that reads back inside the same transaction sees the admin exist
    # with no record of where it came from.
    await session.flush()
    report["admin_created"] = True
    report["admin_id"] = str(admin.id)
    await _activate(session, org, report)
    return report


async def _activate(session: AsyncSession, org, report: dict[str, object]) -> None:
    """The last statement of provisioning: open the tenant for business.

    Separated only so both exit paths use the same one. It is deliberately at
    the END — everything before it can fail and leave a closed tenant, which is
    recoverable by re-running; flipping to active first would leave a half-built
    tenant that admits users, which is not (LIF-02).
    """
    from src.models.audit_log import AuditLog

    if org.status == "active":
        report["status"] = "active"
        return
    org.status = "active"
    org.status_changed_at = datetime.now(UTC)
    session.add(AuditLog(
        org_id=org.id,
        user_id=None,
        action="org.provisioned",
        entity_type="organizations",
        entity_id=org.id,
        context={
            "slug": org.slug,
            "previous_status": "provisioning",
            "detail": "catalogues seeded and first administrator present",
        },
    ))
    await session.flush()
    report["status"] = "active"
