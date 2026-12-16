"""Salesperson hand-off service — V&R § 3.2 SC #9.

"A salesperson leaving Pinacca does not take account knowledge with them
— handoff to a successor is supported by a complete, in-system history of
every conversation, decision, and action item on every account they
owned."

This service bulk-reassigns the leaving rep's owned accounts, open
opportunities, and open leads to a successor and writes an audit-log row
per transferred entity so the receiving rep gets the full history trail
(audit + activities + transcripts already attach by entity).

Iron Rule 4: tenancy enforced via self.org_id on every query; the actor
must hold a leadership / admin role (sales_leader, sales_manager,
admin, org_admin, super_admin). Everything happens inside a single
SQLAlchemy transaction — the caller's session boundary — so the
re-assignment is all-or-nothing.
"""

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

# Roles authorised to trigger a hand-off. Matches the docs/08-personas-rbac
# leadership bucket plus the "admin" alias used by the UI shell.
_HANDOFF_ROLES = (
    "admin",
    "org_admin",
    "super_admin",
    "sales_leader",
    "sales_manager",
)


# Lead statuses considered "open" — closed/converted leads do NOT carry
# active follow-up and must NOT be re-assigned (preserves the historic
# owner on the closed record).
_OPEN_LEAD_STATUSES = (
    LeadStatus.NEW,
    LeadStatus.ATTEMPTING_CONTACT,
    LeadStatus.ENGAGED,
    LeadStatus.QUALIFIED,
)


class HandoffService(TenantScopedService):
    """Bulk-reassigns a leaving salesperson's accounts + open pipeline."""

    async def transfer_all_ownership(
        self,
        from_user_id: uuid.UUID,
        to_user_id: uuid.UUID,
        *,
        include_open_leads: bool = True,
        include_open_opps: bool = True,
        include_accounts: bool = True,
    ) -> dict[str, int]:
        """Bulk-reassign every owned entity from `from_user_id` to
        `to_user_id`.

        Returns a counts dict::

            {
                "accounts_transferred": N,
                "opportunities_transferred": N,
                "leads_transferred": N,
            }

        Audit row per transferred entity:
            action='handoff', entity_type=<accounts|opportunities|leads>,
            entity_id=<row.id>,
            context={from_user_id, to_user_id, transferred_at}

        Failure modes:
          * actor role not in _HANDOFF_ROLES   → PermissionDenied
          * from_user_id == to_user_id         → Validation
          * either user missing in this tenant → NotFound

        Iron Rule 4: every query is scoped by ``self.org_id``. The
        target user must exist in the same tenant as the actor — we
        verify both users load via the tenant filter.
        """
        # ---- role gate ---------------------------------------------------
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

        # ---- existence check, tenant-scoped ------------------------------
        # The leaver's row is loaded for the existence + tenant-scope check only
        # (_load_user raises when it is missing or out of scope); nothing below
        # reads it, so the result is deliberately not bound.
        await self._load_user(from_user_id, label="from_user_id")
        to_user = await self._load_user(to_user_id, label="to_user_id")

        # Successor must be a sales-capable role. We don't lock the leaver's
        # role (they may have already been demoted) but the receiver MUST
        # be able to own pipeline.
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

        # ---- accounts ----------------------------------------------------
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

        # ---- opportunities ----------------------------------------------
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

        # ---- leads -------------------------------------------------------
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

        # Single transaction → flush once, then summary audit.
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

    # ---------------------------------------------------------- helpers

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
