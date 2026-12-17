
from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import select

from src.core.exceptions import NotFound, PermissionDenied, Validation
from src.models.account import Account
from src.models.lead import Lead, LeadStatus
from src.models.opportunity import Opportunity
from src.models.user import User, UserRole
from src.services.base import TenantScopedService

_HANDOFF_ROLES = (
    "admin",
    "org_admin",
    "super_admin",
    "sales_leader",
    "sales_manager",
)


_OPEN_LEAD_STATUSES = (
    LeadStatus.NEW,
    LeadStatus.ATTEMPTING_CONTACT,
    LeadStatus.ENGAGED,
    LeadStatus.QUALIFIED,
)


class HandoffService(TenantScopedService):

    async def transfer_all_ownership(
        self,
        from_user_id: uuid.UUID,
        to_user_id: uuid.UUID,
        *,
        include_open_leads: bool = True,
        include_open_opps: bool = True,
        include_accounts: bool = True,
    ) -> dict[str, int]:
        if self.actor.role not in _HANDOFF_ROLES:
            raise PermissionDenied(
                "Salesperson hand-off requires a sales-leadership role.",
                details={
                    "actor_role": self.actor.role,
                    "required": list(_HANDOFF_ROLES),
                },
            )

        if from_user_id == to_user_id:
            raise Validation(
                "from_user_id and to_user_id must differ.",
                details={"from_user_id": str(from_user_id)},
            )

        await self._load_user(from_user_id, label="from_user_id")
        to_user = await self._load_user(to_user_id, label="to_user_id")

        if to_user.role not in (
            UserRole.SALES_REP,
            UserRole.SALES_MANAGER,
        ):
            raise Validation(
                "to_user_id must be a sales_rep or sales_manager.",
                details={"to_user_role": (
                    to_user.role.value if hasattr(to_user.role, "value")
                    else str(to_user.role)
                )},
            )

        transferred_at = datetime.now(UTC)
        counts = {
            "accounts_transferred": 0,
            "opportunities_transferred": 0,
            "leads_transferred": 0,
        }

        if include_accounts:
            accounts = (await self.session.execute(
                select(Account)
                .where(Account.org_id == self.org_id)
                .where(Account.owner_user_id == from_user_id)
            )).scalars().all()
            for acc in accounts:
                acc.owner_user_id = to_user_id
                await self.write_audit(
                    action="handoff",
                    entity_type="accounts",
                    entity_id=acc.id,
                    context={
                        "from_user_id": str(from_user_id),
                        "to_user_id": str(to_user_id),
                        "transferred_at": transferred_at.isoformat(),
                    },
                )
            counts["accounts_transferred"] = len(accounts)

        if include_open_opps:
            opps = (await self.session.execute(
                select(Opportunity)
                .where(Opportunity.org_id == self.org_id)
                .where(Opportunity.owner_user_id == from_user_id)
                .where(Opportunity.close_outcome.is_(None))
            )).scalars().all()
            for opp in opps:
                opp.owner_user_id = to_user_id
                await self.write_audit(
                    action="handoff",
                    entity_type="opportunities",
                    entity_id=opp.id,
                    context={
                        "from_user_id": str(from_user_id),
                        "to_user_id": str(to_user_id),
                        "transferred_at": transferred_at.isoformat(),
                    },
                )
            counts["opportunities_transferred"] = len(opps)

        if include_open_leads:
            leads = (await self.session.execute(
                select(Lead)
                .where(Lead.org_id == self.org_id)
                .where(Lead.owner_user_id == from_user_id)
                .where(Lead.status.in_(_OPEN_LEAD_STATUSES))
            )).scalars().all()
            for ld in leads:
                ld.owner_user_id = to_user_id
                await self.write_audit(
                    action="handoff",
                    entity_type="leads",
                    entity_id=ld.id,
                    context={
                        "from_user_id": str(from_user_id),
                        "to_user_id": str(to_user_id),
                        "transferred_at": transferred_at.isoformat(),
                    },
                )
            counts["leads_transferred"] = len(leads)

        await self.session.flush()
        await self.write_audit(
            action="handoff.summary",
            entity_type="users",
            entity_id=from_user_id,
            context={
                "from_user_id": str(from_user_id),
                "to_user_id": str(to_user_id),
                "transferred_at": transferred_at.isoformat(),
                **counts,
            },
        )
        return counts


    async def _load_user(self, user_id: uuid.UUID, *, label: str) -> User:
        u = (await self.session.execute(
            select(User)
            .where(User.org_id == self.org_id)
            .where(User.id == user_id)
        )).scalar_one_or_none()
        if u is None:
            raise NotFound(
                f"{label}={user_id} not found in this org.",
                details={"user_id": str(user_id), "field": label},
            )
        return u
