"""Platform authority — the boundary between the vendor and its customers.

THE TRAP THIS EXISTS TO AVOID
-----------------------------
The obvious way to guard a platform route is `require_role("super_admin")`.
That is wrong here, and wrong in a way that is invisible until a second tenant
exists.

`super_admin` is an ordinary value in the `UserRole` enum, on an ordinary row
in `users`, inside some organization. Nothing about it is special to the
vendor. An AppsTek `org_admin` can promote an AppsTek colleague to
`super_admin` inside AppsTek's own tenant — that is a legitimate thing for a
customer to do with their own directory. If platform routes checked the role
alone, that promotion would hand a customer the control plane for every other
customer (IAM-04: platform roles are never grantable from within a tenant).

So platform authority is the conjunction:

    role is super_admin   AND   the actor's org carries `is_platform`

`is_platform` is a column no API writes. It is set by migration 0079 and by
first-org provisioning, and a partial unique index allows exactly one row to
hold it. A tenant cannot grant it to itself because there is no code path that
grants it at all.

WHAT CHANGED, AND WHY
---------------------
This originally keyed on `super_admin` plus the platform flag, and carried a
note admitting that "platform admin" was really a role inside a tenant — the
vendor's own — because Pinacca was simultaneously the operator and a customer.

That compromise is now gone. `platform_admin` is its own role, held by users of
a dedicated `platform` organization that contains no accounts, contacts, leads
or opportunities. A platform operator therefore sees no customer's business
data because there is none in their org, not because a rule stops them — and
Pinacca is now an ordinary tenant, exactly like AppsTek.

One waiver remains, dated rather than silent: `platform_admin` is NOT in
`_MFA_REQUIRED_ROLES`, so it may sign in with a password. Multi-tenant SSO does
not exist until Phase 8, and the alternative (the DEV_ALLOW_PASSWORDLESS_LOGIN
flag) is both refused at boot when APP_ENV=production and global — it would
weaken password policy for every org_admin and manager rather than one
account. The role joins the MFA set when Phase 8 lands.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends
from sqlalchemy import select

from src.core.deps import CurrentActor, DbSession
from src.core.exceptions import PermissionDenied
from src.core.logging import get_logger
from src.models.organization import Organization
from src.services.base import ActorContext, humanize_role

log = get_logger(__name__)

#: The roles that may hold platform authority.
#:
#: `platform_admin` only. `super_admin` was here briefly and is deliberately
#: NOT: it is an ordinary role a CUSTOMER can grant inside their own tenant,
#: so keying platform authority on it would let AppsTek promote their own
#: administrator and reach every other tenant's control plane (IAM-04).
#:
#: A platform operator belongs to the platform organization, which holds no
#: business data — so "they cannot see a customer's pipeline" is a property of
#: the data they own rather than a gate someone has to remember to add.
PLATFORM_CAPABLE_ROLES: frozenset[str] = frozenset({"platform_admin"})


async def require_platform_admin(
    actor: CurrentActor, session: DbSession
) -> ActorContext:
    """Refuse anyone who is not a platform operator.

    The refusal is a flat 403 that names neither the org's platform status nor
    the required flag. A customer's super_admin probing these routes learns
    only that they may not use them — not that a platform org exists, nor what
    would make them one.
    """
    if actor.role not in PLATFORM_CAPABLE_ROLES:
        raise PermissionDenied(
            f"The {humanize_role(actor.role)} role isn't permitted for this action.",
            details={"required": sorted(PLATFORM_CAPABLE_ROLES)},
        )

    is_platform = (
        await session.execute(
            select(Organization.is_platform).where(Organization.id == actor.org_id)
        )
    ).scalar_one_or_none()

    if not is_platform:
        # Worth logging loudly. A super_admin inside a customer tenant reaching
        # for a platform route is either a misconfigured internal tool or
        # somebody testing the boundary; both are things an operator wants to
        # know about, and neither should be inferable from the response.
        log.warning(
            "platform.access_refused",
            org_id=str(actor.org_id),
            user_id=str(actor.user_id),
            role=actor.role,
        )
        raise PermissionDenied(
            f"The {humanize_role(actor.role)} role isn't permitted for this action.",
            details={"required": sorted(PLATFORM_CAPABLE_ROLES)},
        )

    return actor


#: Use as a route dependency: `actor: PlatformActor`.
PlatformActor = Annotated[ActorContext, Depends(require_platform_admin)]
