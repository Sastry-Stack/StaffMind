#!/usr/bin/env python3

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

    await session.flush()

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

    region_by_code: dict[str, uuid.UUID] = {}
    for code, _name, _ccy in REGIONS:
        rid = (await session.execute(
            select(Region.id).where(Region.code == code)
        )).scalar_one()
        region_by_code[code] = rid

    for email, role, region_code, first, last, is_rp in USERS_PER_ROLE:
        existing = (await session.execute(
            select(User)
            .where(User.org_id == org.id)
            .where(User.email == email)
        )).scalar_one_or_none()
        if existing is not None:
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
