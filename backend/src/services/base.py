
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

REGION_SCOPED_ROLES: frozenset[str] = frozenset(
    {
        "pre_sales",
        "restricted_partner",
    }
)

DELETE_ROLES: tuple[str, ...] = (
    "sales_manager",
    "exec",
    "org_admin",
    "super_admin",
    "staffing_head",
)

PURGE_ROLES: tuple[str, ...] = ("org_admin", "super_admin")


PIPELINE_WRITE_ROLES: tuple[str, ...] = (
    "sales_rep",
    "sales_ops",
    "sales_manager",
    "exec",
    "org_admin",
    "super_admin",
    "restricted_partner",
    "staffing_head",
    "account_manager",
    "recruiter",
)
LEAD_WRITE_ROLES: tuple[str, ...] = PIPELINE_WRITE_ROLES + ("marketing_lead", "delivery_pmo_system")
CONTACT_WRITE_ROLES: tuple[str, ...] = PIPELINE_WRITE_ROLES + ("marketing_lead", "pre_sales")

CATALOG_CREATE_ROLES: tuple[str, ...] = (
    "sales_rep",
    "sales_ops",
    "sales_manager",
    "marketing_lead",
    "exec",
    "org_admin",
    "super_admin",
)

MQL_APPROVE_ROLES: tuple[str, ...] = (
    "marketing_lead",
    "sales_manager",
    "exec",
    "org_admin",
    "super_admin",
)

SQL_APPROVE_AT_CREATE_ROLES: tuple[str, ...] = (
    "sales_rep",
    "sales_ops",
    "sales_manager",
    "exec",
    "org_admin",
    "super_admin",
)

REGION_CREATE_ROLES: tuple[str, ...] = tuple(
    r for r in CATALOG_CREATE_ROLES if r not in REGION_SCOPED_ROLES
)

_NON_OWNER_ROLES: frozenset[str] = frozenset(
    {
        "restricted_partner",
        "delivery_pmo_system",
        "staffing_head",
        "account_manager",
        "recruiter",
    }
)
OPPORTUNITY_OWNER_ROLES: tuple[str, ...] = tuple(
    r for r in PIPELINE_WRITE_ROLES if r not in _NON_OWNER_ROLES
)
LEAD_OWNER_ROLES: tuple[str, ...] = tuple(r for r in LEAD_WRITE_ROLES if r not in _NON_OWNER_ROLES)

assert LEADERSHIP_ROLES.isdisjoint(REGION_SCOPED_ROLES)
assert set(OPPORTUNITY_OWNER_ROLES) <= set(PIPELINE_WRITE_ROLES)
assert set(LEAD_OWNER_ROLES) <= set(LEAD_WRITE_ROLES)


_ROLE_WORD_OVERRIDES = {"pmo": "PMO"}


def humanize_role(role: str) -> str:
    return " ".join(_ROLE_WORD_OVERRIDES.get(w, w.capitalize()) for w in role.split("_") if w)


@dataclass(frozen=True, slots=True)
class ActorContext:

    org_id: uuid.UUID
    user_id: uuid.UUID
    role: str
    region_id: uuid.UUID
    is_restricted_partner: bool
    access_policy: AccessPolicy = UNRESTRICTED


class TenantScopedService:

    def __init__(self, session: AsyncSession, actor: ActorContext) -> None:
        if not isinstance(actor, ActorContext):
            raise TypeError("actor must be an ActorContext")
        self.session = session
        self.actor = actor
        self._rp_allow_cache: frozenset[uuid.UUID] | None = None
        self._verified_accounts: set[uuid.UUID] = set()
        self._verified_owners: set[uuid.UUID] = set()


    @property
    def org_id(self) -> uuid.UUID:
        return self.actor.org_id

    @property
    def is_region_scoped(self) -> bool:
        return self.actor.role in REGION_SCOPED_ROLES or self.actor.access_policy.restricts_regions

    @property
    def effective_region_ids(self) -> frozenset[uuid.UUID]:
        return effective_region_ids(self.actor.access_policy, self.actor.region_id)

    def region_predicate(self, region_col: Any) -> Any:
        return region_col.in_(self.effective_region_ids)

    @property
    def is_own_records_only(self) -> bool:
        return self.actor.access_policy.restricts_to_own

    def apply_ownership_scope(self, stmt: Select, owner_col: Any) -> Select:
        if self.is_own_records_only:
            return stmt.where(owner_col == self.actor.user_id)
        return stmt

    def region_allows(self, region_id: uuid.UUID | None) -> bool:
        if not self.is_region_scoped:
            return True
        if region_id is None:
            return False
        return region_id in self.effective_region_ids

    @property
    def division(self) -> str:
        return self.actor.access_policy.division

    @property
    def is_leadership(self) -> bool:
        return self.actor.role in LEADERSHIP_ROLES

    async def resolve_user_tz(self, user_id: uuid.UUID | None = None) -> str:
        from src.models.user import User
        from src.services.timezone import resolve_tz_name

        uid = user_id or self.actor.user_id
        row = await self.session.get(User, uid)
        return resolve_tz_name(row)

    async def resolve_user_names(
        self, user_ids: Iterable[uuid.UUID | str | None],
    ) -> dict[str, str]:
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
        if self.is_region_scoped:
            return stmt.where(self.region_predicate(region_col))
        return stmt

    async def get_allowed_account_ids(self) -> frozenset[uuid.UUID] | None:
        if not self.actor.is_restricted_partner:
            return None
        if self._rp_allow_cache is not None:
            return self._rp_allow_cache

        from sqlalchemy import text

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
        allow = await self.get_allowed_account_ids()
        if allow is None:
            return stmt
        if not allow:
            from sqlalchemy import false

            return stmt.where(false())
        return stmt.where(account_col.in_(allow))

    async def assert_account_visible(self, account_id: uuid.UUID) -> None:
        if account_id in self._verified_accounts:
            return
        from src.models.account import Account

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
        self._verified_accounts.add(account_id)

    async def resolve_owner_id(self, data: dict[str, Any]) -> uuid.UUID | None:
        from src.core.exceptions import Validation
        from src.models.user import User

        raw_email = (data.get("owner_email") or "").strip()
        name = (data.get("owner_name") or data.get("owner") or "").strip()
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


    async def assert_contact_on_account(
        self,
        contact_id: uuid.UUID,
        account_id: uuid.UUID,
        *,
        label: str = "Primary contact",
    ) -> None:
        from src.models.contact import Contact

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
        from src.core.division import DIVISION_SWITCH_ROLES, normalize_division

        owner_role_value = getattr(owner_role, "value", owner_role)
        if owner_role_value not in DIVISION_SWITCH_ROLES:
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
        self._verified_owners.add(user_id)

    async def assert_owner_role_allowed(
        self, user_id: uuid.UUID, allowed_roles: tuple[str, ...], *, label: str
    ) -> None:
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
        exists = (
            await self.session.execute(
                select(model.id).where(model.org_id == self.org_id).where(model.id == row_id)
            )
        ).scalar_one_or_none()
        if exists is None:
            from src.core.exceptions import NotFound

            raise NotFound(f"{label} not found.")

    async def assert_region_in_org(self, region_id: uuid.UUID | None) -> None:
        if region_id is None:
            return
        from src.models.region import Region

        await self.assert_in_org(Region, region_id, label="Region")

    async def assert_all_in_org(self, model: type, ids: list[uuid.UUID], *, label: str) -> None:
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


    async def write_audit(
        self,
        *,
        action: str,
        entity_type: str,
        entity_id: uuid.UUID | None = None,
        context: dict[str, Any] | None = None,
    ) -> None:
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
