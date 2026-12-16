"""Sales+Pre-Sales pairing service — V&R Closure #2 (FR-T-03 Must).

Spec: V&R Table 9 row 3.
  "A pre-sales person can be paired to a salesperson at the service-offering
   level. The pairing is for visibility, attribution, and credit-sharing in
   reporting; the underlying target is held against the salesperson per
   service offering."

Iron Rule 4 — every read/write is org-scoped via TenantScopedService and
role-gated explicitly. Region-scoped actors (sales_rep) may read their own
pairings; only sales_manager / org_admin / super_admin may write.
"""

from __future__ import annotations

import uuid

from sqlalchemy import select

from src.core.exceptions import NotFound, PermissionDenied, Validation
from src.models.opportunity import Opportunity
from src.models.sales_pairing import SalesPairing
from src.models.service_offering import ServiceOffering
from src.models.user import User, UserRole
from src.services.base import TenantScopedService

# Roles allowed to MUTATE pairings (Iron Rule 4 — least-privilege).
_WRITE_ROLES = ("sales_manager", "org_admin", "super_admin")


class SalesPairingService(TenantScopedService):
    # ------------------------------------------------------------------ create

    async def create(
        self,
        *,
        sales_user_id: uuid.UUID,
        pre_sales_user_id: uuid.UUID,
        service_offering_id: uuid.UUID,
    ) -> SalesPairing:
        """Create (or upsert) a pairing.

        Idempotency: if an active pairing already exists for the same
        (org_id, sales_user_id, service_offering_id) tuple, soft-deactivate
        it before inserting the new one. This preserves audit history
        without violating the unique constraint.
        """
        self.require_role(*_WRITE_ROLES)

        if sales_user_id == pre_sales_user_id:
            raise Validation("sales_user_id and pre_sales_user_id must differ.")

        # Verify both users exist in this org and have the right roles.
        sales_user = await self._load_user(sales_user_id)
        pre_sales_user = await self._load_user(pre_sales_user_id)
        if sales_user.role != UserRole.SALES_REP:
            raise Validation(
                f"sales_user_id must be a sales_rep (got {sales_user.role.value})."
            )
        if pre_sales_user.role != UserRole.PRE_SALES:
            raise Validation(
                f"pre_sales_user_id must be pre_sales (got {pre_sales_user.role.value})."
            )

        # Verify offering exists in this org.
        offering = (
            await self.session.execute(
                select(ServiceOffering)
                .where(ServiceOffering.id == service_offering_id)
                .where(ServiceOffering.org_id == self.org_id)
            )
        ).scalar_one_or_none()
        if offering is None:
            raise NotFound("Service offering not found in this org.")

        # Soft-deactivate any prior active pairing on this (sales, offering).
        # We update is_active=False rather than deleting, so the unique
        # constraint on the natural key is preserved by replacing the row.
        prior = (
            await self.session.execute(
                select(SalesPairing)
                .where(SalesPairing.org_id == self.org_id)
                .where(SalesPairing.sales_user_id == sales_user_id)
                .where(SalesPairing.service_offering_id == service_offering_id)
            )
        ).scalar_one_or_none()
        if prior is not None:
            # Same triple already? Just flip back to active and update pre-sales.
            prior.pre_sales_user_id = pre_sales_user_id
            prior.is_active = True
            await self.session.flush()
            await self.write_audit(
                action="sales_pairing.upserted",
                entity_type="sales_pairings",
                entity_id=prior.id,
                context={
                    "sales_user_id": str(sales_user_id),
                    "pre_sales_user_id": str(pre_sales_user_id),
                    "service_offering_id": str(service_offering_id),
                    "mode": "reactivated",
                },
            )
            return prior

        pairing = SalesPairing(
            org_id=self.org_id,
            sales_user_id=sales_user_id,
            pre_sales_user_id=pre_sales_user_id,
            service_offering_id=service_offering_id,
            is_active=True,
        )
        self.session.add(pairing)
        await self.session.flush()
        await self.write_audit(
            action="sales_pairing.created",
            entity_type="sales_pairings",
            entity_id=pairing.id,
            context={
                "sales_user_id": str(sales_user_id),
                "pre_sales_user_id": str(pre_sales_user_id),
                "service_offering_id": str(service_offering_id),
            },
        )
        return pairing

    # --------------------------------------------------------------- list

    async def list_all(self) -> list[SalesPairing]:
        """List every pairing visible to the actor.

        * Leadership / write-roles: all rows in the org.
        * sales_rep: only their own pairings.
        * pre_sales: only pairings where they are the pre-sales side.
        * restricted_partner: none.
        """
        if self.actor.is_restricted_partner:
            return []

        stmt = (
            select(SalesPairing)
            .where(SalesPairing.org_id == self.org_id)
            .where(SalesPairing.is_active.is_(True))
        )
        role = self.actor.role
        if role == "sales_rep":
            stmt = stmt.where(SalesPairing.sales_user_id == self.actor.user_id)
        elif role == "pre_sales":
            stmt = stmt.where(SalesPairing.pre_sales_user_id == self.actor.user_id)
        # sales_manager / org_admin / super_admin / sales_ops / exec / marketing_lead
        # all see every pairing in the org (read-only for non-write roles).
        return list((await self.session.execute(stmt)).scalars().all())

    async def list_for_salesperson(
        self, sales_user_id: uuid.UUID
    ) -> list[tuple[ServiceOffering, User]]:
        """Return [(service_offering, pre_sales_user)] for a salesperson.

        Iron Rule 4: a sales_rep may only read their own; everyone else may
        read any salesperson's pairings within the org.
        """
        if self.actor.is_restricted_partner:
            return []
        if (
            self.actor.role == "sales_rep"
            and sales_user_id != self.actor.user_id
        ):
            raise PermissionDenied(
                "sales_rep may only read its own pairings.",
            )
        stmt = (
            select(SalesPairing, ServiceOffering, User)
            .join(
                ServiceOffering,
                ServiceOffering.id == SalesPairing.service_offering_id,
            )
            .join(User, User.id == SalesPairing.pre_sales_user_id)
            .where(SalesPairing.org_id == self.org_id)
            .where(SalesPairing.sales_user_id == sales_user_id)
            .where(SalesPairing.is_active.is_(True))
        )
        rows = (await self.session.execute(stmt)).all()
        return [(so, u) for _p, so, u in rows]

    async def list_for_presales(
        self, pre_sales_user_id: uuid.UUID
    ) -> list[tuple[ServiceOffering, User]]:
        """Reverse lookup for the pre-sales person's "my deals" view.

        Returns [(service_offering, salesperson)] tuples.

        Iron Rule 4: a pre_sales user may only read their own; everyone
        else may read any pre-sales person's pairings within the org.
        """
        if self.actor.is_restricted_partner:
            return []
        if (
            self.actor.role == "pre_sales"
            and pre_sales_user_id != self.actor.user_id
        ):
            raise PermissionDenied(
                "pre_sales may only read its own pairings.",
            )
        stmt = (
            select(SalesPairing, ServiceOffering, User)
            .join(
                ServiceOffering,
                ServiceOffering.id == SalesPairing.service_offering_id,
            )
            .join(User, User.id == SalesPairing.sales_user_id)
            .where(SalesPairing.org_id == self.org_id)
            .where(SalesPairing.pre_sales_user_id == pre_sales_user_id)
            .where(SalesPairing.is_active.is_(True))
        )
        rows = (await self.session.execute(stmt)).all()
        return [(so, u) for _p, so, u in rows]

    # ---------------------------------------------------------- resolve

    async def resolve_presales_for_opp(
        self, opportunity: Opportunity
    ) -> User | None:
        """Given an opportunity (owner + service_offering), return the
        paired pre-sales user, or None if no active pairing exists.

        This is the function the notification dispatcher and the report
        layer use to attach the "shadow" pre-sales credit.
        """
        if opportunity.owner_user_id is None or opportunity.service_offering_id is None:
            return None

        stmt = (
            select(User)
            .join(
                SalesPairing,
                SalesPairing.pre_sales_user_id == User.id,
            )
            .where(SalesPairing.org_id == self.org_id)
            .where(SalesPairing.sales_user_id == opportunity.owner_user_id)
            .where(
                SalesPairing.service_offering_id == opportunity.service_offering_id
            )
            .where(SalesPairing.is_active.is_(True))
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    # ---------------------------------------------------------- deactivate

    async def deactivate(self, pairing_id: uuid.UUID) -> SalesPairing:
        """Soft-deactivate a pairing. Write-role gated."""
        self.require_role(*_WRITE_ROLES)
        pairing = (
            await self.session.execute(
                select(SalesPairing)
                .where(SalesPairing.org_id == self.org_id)
                .where(SalesPairing.id == pairing_id)
            )
        ).scalar_one_or_none()
        if pairing is None:
            raise NotFound("Sales pairing not found.")
        pairing.is_active = False
        await self.session.flush()
        await self.write_audit(
            action="sales_pairing.deactivated",
            entity_type="sales_pairings",
            entity_id=pairing.id,
            context={
                "sales_user_id": str(pairing.sales_user_id),
                "pre_sales_user_id": str(pairing.pre_sales_user_id),
                "service_offering_id": str(pairing.service_offering_id),
            },
        )
        return pairing

    # ---------------------------------------------------------- internal

    async def _load_user(self, user_id: uuid.UUID) -> User:
        u = (
            await self.session.execute(
                select(User)
                .where(User.org_id == self.org_id)
                .where(User.id == user_id)
            )
        ).scalar_one_or_none()
        if u is None:
            raise NotFound(f"User {user_id} not found in this org.")
        return u
