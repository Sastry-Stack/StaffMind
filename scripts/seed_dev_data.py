#!/usr/bin/env python3
"""Seed Phase 0 dev data: Pinacca org + 4 regions + service offerings + one
user per role.

Run: `make seed-dev` (after `make migrate`).

The user roster created here is the smallest possible bootstrap set: exactly
one active user for each role in `UserRole`. The intent is that every code
path that is role-gated can be exercised end-to-end immediately after a fresh
install. Distinct from `seed_realistic.py`, which seeds the real Pinacca
employee directory; the two scripts are idempotent and can both run on the
same database.
"""

from __future__ import annotations

import asyncio
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.session import get_session_factory
from src.models.org_email_domain import OrgEmailDomain
from src.models.organization import Organization
from src.models.region import Region
from src.models.service_offering import ServiceOffering
from src.models.user import User, UserRole


REGIONS = [
    ("US", "United States", "USD"),
    ("AU", "Australia", "AUD"),
    ("IN-AS", "India / Asia", "INR"),
    ("ME", "Middle East", "AED"),
]

SERVICE_OFFERINGS = [
    ("Integration", "INT"),
    ("Artchestra", "ART"),
    ("Cloud", "CLD"),
]

# One user per role. Emails use the role.dev@pinacca.com convention so
# they never collide with the real-employee roster in seed_realistic.py.
# Tuple shape: (email, role, region_code, first_name, last_name, is_restricted_partner)
USERS_PER_ROLE: list[tuple[str, UserRole, str, str, str, bool]] = [
    ("sales.rep.dev@pinacca.com",           UserRole.SALES_REP,             "US",    "Dev",    "SalesRep",          False),
    ("pre.sales.dev@pinacca.com",           UserRole.PRE_SALES,             "US",    "Dev",    "PreSales",          False),
    ("marketing.lead.dev@pinacca.com",      UserRole.MARKETING_LEAD,        "US",    "Dev",    "MarketingLead",     False),
    ("sales.ops.dev@pinacca.com",           UserRole.SALES_OPS,             "US",    "Dev",    "SalesOps",          False),
    ("sales.manager.dev@pinacca.com",       UserRole.SALES_MANAGER,         "US",    "Dev",    "SalesManager",      False),
    ("exec.dev@pinacca.com",                UserRole.EXEC,                  "US",    "Dev",    "Exec",              False),
    ("restricted.partner.dev@pinacca.com",  UserRole.RESTRICTED_PARTNER,    "US",    "Dev",    "RestrictedPartner", True),
    ("delivery.pmo.user.dev@pinacca.com",   UserRole.DELIVERY_PMO_USER,     "US",    "Dev",    "DeliveryPMO",       False),
    ("org.admin.dev@pinacca.com",           UserRole.ORG_ADMIN,             "US",    "Dev",    "OrgAdmin",          False),
    ("super.admin.dev@pinacca.com",         UserRole.SUPER_ADMIN,           "US",    "Dev",    "SuperAdmin",        False),
    ("delivery.pmo.system@pinacca.com",     UserRole.DELIVERY_PMO_SYSTEM,   "US",    "System", "DeliveryPMO",       False),
]


async def seed(session: AsyncSession) -> None:
    # Organization
    org = (await session.execute(
        select(Organization).where(Organization.slug == "pinacca")
    )).scalar_one_or_none()
    if org is None:
        org = Organization(
            id=uuid.uuid4(),
            name="Pinacca Inc",
            slug="pinacca",
            domain="pinacca.com",
        )
        session.add(org)
        await session.flush()
        print(f"+ Organization pinacca  {org.id}")
    else:
        print(f". Organization pinacca already present  {org.id}")

    # Sign-in domain. Login resolves the org from `org_email_domains`
    # (tenant_resolution). Migration 0081 only backfills it for an org that
    # already existed, so on a fresh database this seed — which creates the
    # org afterwards — must claim the domain, or every login is refused with
    # `auth.sso_org_unresolved`.
    claimed = (await session.execute(
        select(OrgEmailDomain).where(OrgEmailDomain.domain == "pinacca.com")
    )).scalar_one_or_none()
    if claimed is None:
        session.add(OrgEmailDomain(
            org_id=org.id, domain="pinacca.com", is_verified=True, is_primary=True,
        ))
        print("+ OrgEmailDomain pinacca.com")
    else:
        print(". OrgEmailDomain pinacca.com already present")

    # Regions
    for code, name, ccy in REGIONS:
        existing = (await session.execute(
            select(Region).where(Region.org_id == org.id, Region.code == code)
        )).scalar_one_or_none()
        if existing is None:
            r = Region(org_id=org.id, code=code, name=name, default_currency=ccy)
            session.add(r)
            print(f"+ Region {code}  {name}")
        else:
            print(f". Region {code} already present")

    # Flush so we can read back region IDs by code below.
    await session.flush()

    # Service offerings (per Kannan's May 7 review)
    for name, code in SERVICE_OFFERINGS:
        existing = (await session.execute(
            select(ServiceOffering)
            .where(ServiceOffering.org_id == org.id)
            .where(ServiceOffering.code == code)
        )).scalar_one_or_none()
        if existing is None:
            so = ServiceOffering(org_id=org.id, name=name, code=code)
            session.add(so)
            print(f"+ ServiceOffering {code}  {name}")
        else:
            print(f". ServiceOffering {code} already present")

    # Resolve region IDs once for the user roster below.
    region_by_code: dict[str, uuid.UUID] = {}
    for code, _name, _ccy in REGIONS:
        rid = (await session.execute(
            select(Region.id).where(Region.code == code)
        )).scalar_one()
        region_by_code[code] = rid

    # Users -- one per role. Idempotent on (org_id, email) unique constraint.
    for email, role, region_code, first, last, is_rp in USERS_PER_ROLE:
        existing = (await session.execute(
            select(User)
            .where(User.org_id == org.id)
            .where(User.email == email)
        )).scalar_one_or_none()
        if existing is not None:
            # Upsert role/region/restricted-flag so re-running corrects
            # drift. Earlier seeds created every .dev user as sales_rep;
            # without this, the skip-if-exists path left them stuck on the
            # wrong role and the demo-credentials labels lied.
            changed = []
            if existing.role != role:
                changed.append(f"role {existing.role.value}->{role.value}")
                existing.role = role
            target_region = region_by_code[region_code]
            if existing.region_id != target_region:
                changed.append("region")
                existing.region_id = target_region
            if existing.is_restricted_partner != is_rp:
                changed.append(f"is_rp->{is_rp}")
                existing.is_restricted_partner = is_rp
            if changed:
                print(f"~ User {email:<42} updated: {', '.join(changed)}")
            else:
                print(f". User {email} already correct")
            continue
        user = User(
            org_id=org.id,
            email=email,
            first_name=first,
            last_name=last,
            role=role,
            region_id=region_by_code[region_code],
            is_active=True,
            is_locked=False,
            is_restricted_partner=is_rp,
        )
        session.add(user)
        print(f"+ User {email:<42} role={role.value}")


async def main() -> None:
    factory = get_session_factory()
    async with factory() as session:
        try:
            await seed(session)
            await session.commit()
            print("\nDev seed complete.")
        except Exception:
            await session.rollback()
            raise


if __name__ == "__main__":
    asyncio.run(main())
