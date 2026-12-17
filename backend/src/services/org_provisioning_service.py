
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

DEFAULT_REGIONS: list[dict[str, str]] = [
    {"code": "US",    "name": "United States", "default_currency": "USD"},
    {"code": "AU",    "name": "Australia",     "default_currency": "AUD"},
    {"code": "IN-AS", "name": "India / Asia",  "default_currency": "INR"},
    {"code": "ME",    "name": "Middle East",   "default_currency": "AED"},
]

DEFAULT_SERVICE_OFFERINGS: list[dict[str, str]] = [
    {"code": "INT", "name": "Integration"},
    {"code": "ART", "name": "Artchestra"},
    {"code": "CLD", "name": "Cloud"},
]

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
        .on_conflict_do_nothing(index_elements=["org_id", "code"])
    )
    await session.execute(stmt)
    return len(DEFAULT_REGIONS)


async def ensure_default_industry_types(session: AsyncSession) -> int:
    existing = (
        await session.execute(select(func.count()).select_from(IndustryType))
    ).scalar_one()
    if existing:
        return 0

    stmt = (
        pg_insert(IndustryType)
        .values([{"name": name, "is_active": True} for name in DEFAULT_INDUSTRY_TYPES])
        .on_conflict_do_nothing(index_elements=["name"])
    )
    await session.execute(stmt)
    return len(DEFAULT_INDUSTRY_TYPES)


async def ensure_default_service_offerings(
    session: AsyncSession, org_id: uuid.UUID
) -> int:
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
    return {
        "regions": await ensure_default_regions(session, org_id),
        "lead_sources": await ensure_default_lead_sources(session, org_id),
        "lead_statuses": await ensure_default_lead_statuses(session, org_id),
        "service_offerings": await ensure_default_service_offerings(session, org_id),
    }


RESERVED_ORG_SLUGS: frozenset[str] = frozenset({
    "admin", "api", "platform", "system", "internal", "www", "static",
    "health", "auth", "login", "logout", "sso", "webhooks", "webhook",
    "default", "none", "null", "new", "unassigned", "support", "billing",
})

MIN_SLUG_LENGTH = 2
MAX_SLUG_LENGTH = 63


def validate_org_slug(slug: str) -> str:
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

    platform_exists = (
        await session.execute(
            select(Organization.id).where(Organization.is_platform.is_(True)).limit(1)
        )
    ).scalar_one_or_none()
    if platform_exists is None:
        org.is_platform = True
        await session.flush()
    report["is_platform"] = org.is_platform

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

    report["catalogs"] = await ensure_org_bootstrap(session, org.id)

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
        password_hash=None,
        entra_object_id=None,
    )
    session.add(admin)
    await session.flush()
    session.add(AuditLog(
        org_id=org.id,
        user_id=None,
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
    await session.flush()
    report["admin_created"] = True
    report["admin_id"] = str(admin.id)
    await _activate(session, org, report)
    return report


async def _activate(session: AsyncSession, org, report: dict[str, object]) -> None:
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
