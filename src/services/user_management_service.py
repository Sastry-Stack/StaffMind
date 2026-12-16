"""User management service — CRUD on `users` for org admins.

Spec: §08 personas-rbac-raci. Iron Rule 4 tenancy via TenantScopedService.

Role policy (write side):
  * `org_admin` / `super_admin` may create, update, deactivate, and toggle
    `is_restricted_partner` for users in their org.
  * No other role may invoke write methods on this service (the public
    `/users` directory router calls `list_users()` directly without going
    through this service).

A user cannot:
  * change their own role (escalation guard)
  * deactivate themselves (lockout guard)
  * create a user with role `super_admin` unless the actor is super_admin
  * create a user with role `delivery_pmo_system` unless the actor is
    super_admin (this role is reserved for the BoB integration service
    account and must never be granted to a human via the admin UI)

Email is unique per (org_id, email) — enforced by the existing
`org_email_unique` constraint on the `users` table.
"""

from __future__ import annotations

import uuid
from datetime import date as _date
from typing import Any

from sqlalchemy import delete, select

from src.core.access_policy import DATA_SCOPES, ORGANIZATION, normalize_scope
from src.core.division import (
    DEFAULT_DIVISION,
    DIVISION_LABELS as _DIVISION_LABELS,
    DIVISIONS,
    STAFFING,
    STAFFING_ROLES,
    role_fits_division,
)
from src.core.exceptions import Conflict, NotFound, PermissionDenied, Validation
from src.core.security import hash_password
from src.models.user import User, UserRegion, UserRole
from src.services.base import TenantScopedService, humanize_role

#: Roles permitted to manage users in their organization.
_WRITE_ROLES: frozenset[str] = frozenset({"org_admin", "super_admin"})

#: Roles that may never carry a per-user data-access restriction.
#:
#: Deliberately the same pair as `_WRITE_ROLES`, and not derived from it: the
#: reason is not "they can write users" but "they administer the settings that
#: would undo the restriction". If a third role ever gains user administration
#: without owning the catalogue, these two sets should part company.
_UNRESTRICTABLE_ROLES: frozenset[str] = frozenset({"org_admin", "super_admin"})

#: Roles a non-super-admin actor is FORBIDDEN from granting.
_SUPER_ADMIN_ONLY_ROLES: frozenset[str] = frozenset(
    {UserRole.SUPER_ADMIN.value, UserRole.DELIVERY_PMO_SYSTEM.value}
)

#: Roles NO tenant-side path may grant, at any privilege level (IAM-04).
#:
#: Distinct from `_SUPER_ADMIN_ONLY_ROLES`, which is "a high bar inside a
#: tenant". This is "not available here at all" — a platform role granted from
#: within a tenant would let a customer mint themselves an operator of every
#: other customer. It is granted only by the platform provisioning path, which
#: does not run through this service.
_TENANT_UNGRANTABLE_ROLES: frozenset[str] = frozenset(
    {UserRole.PLATFORM_ADMIN.value}
)


def _coerce_division(value: str | None) -> str:
    """An administrator's division choice, refused rather than coerced when it
    is not a real division — silently filing somebody in Services because a
    value was misspelled would put them in the wrong StaffMind."""
    if value is None or value == "":
        return DEFAULT_DIVISION
    v = value.strip().lower()
    if v not in DIVISIONS:
        raise Validation(
            f"{value!r} is not a division. Choose Services or Staffing.",
            details={"field": "division", "allowed": sorted(DIVISIONS)},
        )
    return v


#: What a division is CALLED — the one list, in core/division.py (rule 12).
#: Re-exported here because this module used to own a copy.
DIVISION_LABELS = _DIVISION_LABELS


def _assert_role_fits_division(role: str, division: str) -> None:
    if not role_fits_division(role, division):
        if role in STAFFING_ROLES:
            msg = (
                f"{humanize_role(role)} is a Talent Solutions role. "
                "Set the division to Talent Solutions."
            )
        elif division == STAFFING:
            msg = (
                f"{humanize_role(role)} is a Services role. Talent Solutions users "
                "are Head of Operations, Account Executive or Recruiter."
            )
        else:
            msg = (
                f"{humanize_role(role)} can't be used in the "
                f"{DIVISION_LABELS.get(division, division.title())} division."
            )
        raise Validation(msg, details={"field": "role", "role": role, "division": division})


def _coerce_role(value: str) -> UserRole:
    """Return the UserRole enum member for `value`, or raise Validation."""
    try:
        return UserRole(value)
    except ValueError as exc:
        raise Validation(
            f"Unknown role {value!r}. Allowed: {[r.value for r in UserRole]}",
            details={"value": value, "allowed": [r.value for r in UserRole]},
        ) from exc


class UserManagementService(TenantScopedService):
    """CRUD on `users` for org admins."""

    # ----------------------------------------------------------------- helpers

    async def _assert_division_enabled(self, division: str) -> None:
        """A person can only be placed in a StaffMind the organisation has (0112).
        Placing them in one that is off would create a user who can reach
        nothing — the lockout the Platform Admin's setting refuses to cause."""
        from src.core import tenant_state

        if division not in await tenant_state.org_divisions(self.org_id, self.session):
            raise Validation(
                f"Your organisation doesn't have the {DIVISION_LABELS.get(division, division)} "
                "StaffMind turned on, so nobody can be placed in it.",
                details={"field": "division", "code": "division_disabled"},
            )

    def _assert_can_write(self) -> None:
        if self.actor.role not in _WRITE_ROLES:
            raise PermissionDenied(
                f"The {humanize_role(self.actor.role)} role isn't permitted to manage users.",
                details={"required": sorted(_WRITE_ROLES)},
            )

    def _assert_role_grantable(self, role: UserRole) -> None:
        """Block privileged grants, and platform grants entirely."""
        if role.value in _TENANT_UNGRANTABLE_ROLES:
            raise PermissionDenied(
                f"The role {role.value!r} cannot be granted from inside an "
                "organization. Platform operators are provisioned by the "
                "platform, not by a tenant administrator.",
                details={"role": role.value},
            )
        if role.value in _SUPER_ADMIN_ONLY_ROLES and self.actor.role != "super_admin":
            raise PermissionDenied(
                f"Only super_admin may grant role {role.value!r}.",
                details={"role": role.value},
            )

    # ------------------------------------------------------------------- read

    async def get(self, user_id: uuid.UUID) -> User:
        """Get a single user in this org. Raises NotFound."""
        user = (
            await self.session.execute(
                select(User)
                .where(User.org_id == self.org_id)
                .where(User.id == user_id)
            )
        ).scalar_one_or_none()
        if user is None:
            raise NotFound(f"User {user_id} not found.")
        return user

    # ------------------------------------------------------------- AE ramp

    async def set_ramp_profile(
        self,
        user_id: uuid.UUID,
        *,
        hire_date: _date | None,
        reports_to_user_id: uuid.UUID | None,
        fields: set[str],
    ) -> User:
        """Set or clear a person's hire date and manager (0113).

        Only the fields named in `fields` are touched, and for these two an
        explicit None CLEARS — a hire date typed by mistake, or a manager who
        has left, must be removable. The manager must be an active person in
        the same org, not the person themself, and not someone who (directly
        or through others) reports to them: a loop would make "My team"
        contain its own manager.
        """
        self._assert_can_write()
        user = await self.get(user_id)
        before = {
            "hire_date": user.hire_date.isoformat() if user.hire_date else None,
            "reports_to_user_id": str(user.reports_to_user_id) if user.reports_to_user_id else None,
        }
        if "hire_date" in fields:
            if hire_date is not None and hire_date.year < 1950:
                raise Validation("That hire date is too far back.", details={"field": "hire_date"})
            user.hire_date = hire_date
        if "reports_to_user_id" in fields:
            if reports_to_user_id is not None:
                if reports_to_user_id == user.id:
                    raise Validation(
                        "Someone can't report to themselves.",
                        details={"field": "reports_to_user_id"},
                    )
                manager = await self.get(reports_to_user_id)
                if not manager.is_active:
                    raise Validation(
                        "Choose an active person as the manager.",
                        details={"field": "reports_to_user_id"},
                    )
                cursor: uuid.UUID | None = manager.reports_to_user_id
                seen = {manager.id}
                while cursor is not None and cursor not in seen:
                    if cursor == user.id:
                        raise Validation(
                            f"{manager.first_name} already reports to "
                            f"{user.first_name}, directly or through others.",
                            details={"field": "reports_to_user_id", "code": "reports_to_loop"},
                        )
                    seen.add(cursor)
                    cursor = (
                        await self.session.execute(
                            select(User.reports_to_user_id)
                            .where(User.org_id == self.org_id)
                            .where(User.id == cursor)
                        )
                    ).scalar_one_or_none()
            user.reports_to_user_id = reports_to_user_id
        await self.session.flush()
        after = {
            "hire_date": user.hire_date.isoformat() if user.hire_date else None,
            "reports_to_user_id": str(user.reports_to_user_id) if user.reports_to_user_id else None,
        }
        if after != before:
            await self.write_audit(
                action="user.ramp_profile_changed",
                entity_type="users",
                entity_id=user.id,
                context={"before": before, "after": after},
            )
        return user

    # ----------------------------------------------------------------- create

    async def create(
        self,
        *,
        email: str,
        first_name: str,
        last_name: str,
        role: str,
        region_id: uuid.UUID,
        is_restricted_partner: bool = False,
        username: str | None = None,
        mobile_number: str | None = None,
        department: str | None = None,
        job_title: str | None = None,
        work_location: str | None = None,
        password: str | None = None,
        data_scope: str | None = None,
        access_region_ids: list[uuid.UUID] | None = None,
        division: str | None = None,
    ) -> User:
        """Create a new user in this org.

        Admin-created users are auto-approved (approval_status='approved')
        and active by default.

        Password handling:
          * `password` provided → hashed via bcrypt + stored in
            password_hash; the user can sign in immediately with it.
          * `password` is None/empty → password_hash stays NULL; the user
            must use Forgot-Password (or SSO) to set one before signing
            in. This is the recommended path — admins shouldn't know user
            passwords.

        Returns the persisted User. The caller's transaction must commit
        for the row to land.
        """
        self._assert_can_write()
        role_enum = _coerce_role(role)
        self._assert_role_grantable(role_enum)
        division_value = _coerce_division(division)
        _assert_role_fits_division(role_enum.value, division_value)
        await self._assert_division_enabled(division_value)

        # Reject if email already exists in this org.
        existing = (
            await self.session.execute(
                select(User)
                .where(User.org_id == self.org_id)
                .where(User.email == email)
            )
        ).scalar_one_or_none()
        if existing is not None:
            raise Conflict(
                f"User with email {email!r} already exists in this org.",
                details={"email": email, "existing_user_id": str(existing.id)},
            )

        # Reject if username collides within the org (partial-unique index).
        if username:
            existing_username = (
                await self.session.execute(
                    select(User)
                    .where(User.org_id == self.org_id)
                    .where(User.username == username)
                )
            ).scalar_one_or_none()
            if existing_username is not None:
                raise Conflict(
                    f"Username {username!r} is taken in this org.",
                    details={"username": username},
                )

        # R-1. This service had NO region guard of any kind — not even the
        # region-layer one the three entity services carry — so a region id
        # from any org went straight onto the row. `users.region_id` is the
        # most consequential of the five: it is an input to Iron Rule 4, so a
        # wrong value here does not just mis-file a record, it mis-scopes a
        # person. `fk_users_region_same_org` has been the only thing stopping
        # it.
        await self.assert_region_in_org(region_id)

        user = User(
            org_id=self.org_id,
            email=email,
            first_name=first_name,
            last_name=last_name,
            role=role_enum,
            region_id=region_id,
            is_active=True,
            is_locked=False,
            is_restricted_partner=is_restricted_partner,
            username=username,
            mobile_number=mobile_number,
            department=department,
            job_title=job_title,
            work_location=work_location,
            division=division_value,
            # Admin-created users skip the approval gate.
            approval_status="approved",
            # Hash the password only if the admin actually supplied one;
            # NULL → user must use Forgot-Password / SSO.
            password_hash=hash_password(password) if password else None,
        )
        self.session.add(user)
        # Flushed before the policy is applied because `user_regions` rows
        # carry this user's id as a foreign key, and there is no id until now.
        await self.session.flush()

        access_changes: dict[str, Any] = {}
        await self._apply_access_policy(
            user,
            data_scope=data_scope,
            access_region_ids=access_region_ids,
            changes=access_changes,
        )

        await self.write_audit(
            action="user.created",
            entity_type="users",
            entity_id=user.id,
            context={
                "email": email,
                "role": role_enum.value,
                "region_id": str(region_id),
                "is_restricted_partner": is_restricted_partner,
                "username": username,
                "department": department,
                "job_title": job_title,
                # Audit captures whether a password was set, not the value.
                "password_set": password is not None and password != "",
                # The policy this user starts with. Recorded on the create row
                # rather than left to a separate `user.updated`, so "what was
                # this account granted when it was made" is one question with
                # one answer.
                "division": division_value,
                "data_scope": user.data_scope,
                "access_region_ids": sorted(
                    str(r) for r in (access_region_ids or [])
                ),
            },
        )
        return user

    # ---------------------------------------------------- per-user data access

    async def _current_region_grants(self, user_id: uuid.UUID) -> set[uuid.UUID]:
        rows = await self.session.execute(
            select(UserRegion.region_id)
            .where(UserRegion.org_id == self.org_id)
            .where(UserRegion.user_id == user_id)
        )
        return set(rows.scalars().all())

    async def _apply_access_policy(
        self,
        user: User,
        *,
        data_scope: str | None,
        access_region_ids: list[uuid.UUID] | None,
        changes: dict[str, Any],
    ) -> None:
        """Set this person's data-access policy, or verify the one they have.

        Runs on every create and every update, even when the caller sent
        neither field — because the policy can be invalidated by a change to
        something else. Promoting a region-restricted user to `org_admin`, or
        moving their home region outside the regions they may see, both leave a
        coherent-looking row whose two halves disagree. Checking only what was
        submitted would let either through.

        None means "leave alone" (PATCH semantics). An empty LIST is a real
        instruction and means "remove every region restriction" — which is why
        the two cannot be collapsed.
        """
        current_regions = await self._current_region_grants(user.id)
        target_scope = (
            normalize_scope(data_scope) if data_scope is not None else user.data_scope
        )
        target_regions = (
            set(access_region_ids)
            if access_region_ids is not None
            else current_regions
        )

        if data_scope is not None and normalize_scope(data_scope) != data_scope.strip().lower():
            # `normalize_scope` silently coerces anything it does not know to
            # the restrictive answer, which is right at READ time and wrong
            # here: an administrator who typed something we do not understand
            # must be told, not quietly given a different setting.
            raise Conflict(
                f"{data_scope!r} is not a data access setting. "
                "Use 'organization' or 'own'.",
                details={"field": "data_scope", "allowed": sorted(DATA_SCOPES)},
            )

        # An administrator cannot be narrowed. The restriction is enforced in
        # `get_current_actor`, which every tenant route passes through — so an
        # org_admin restricted to their own records would lose the user
        # directory, the catalogue and the recycle bin, including the screen
        # they would need to undo it. The last administrator doing this to
        # themselves would leave the organisation unadministrable.
        #
        # `user.role` is already the NEW role at this point, so this also
        # catches promoting a restricted user into an admin seat rather than
        # silently widening them on the way in.
        if user.role.value in _UNRESTRICTABLE_ROLES and (
            target_scope != ORGANIZATION or target_regions
        ):
            raise PermissionDenied(
                f"{humanize_role(user.role.value)} accounts cannot have their data "
                "access restricted — they administer the settings that would undo "
                "it. Clear the restriction first, or choose a different role.",
                details={"role": user.role.value, "field": "data_scope"},
            )

        if target_regions:
            # Same guard the home region already gets (R-1): a region id from
            # another tenant must never reach the row.
            for region_id in sorted(target_regions, key=str):
                await self.assert_region_in_org(region_id)

            # The home region seeds every record this person creates and rides
            # their token. Outside their access regions, it would hand them a
            # form whose default produces a record they cannot then see — so
            # the two are required to agree, and the refusal says which to fix.
            if user.region_id not in target_regions:
                raise Conflict(
                    "This user's home region is not one of the regions they may "
                    "access, so every record they create would be invisible to "
                    "them. Add it to their regions, or move their home region.",
                    details={
                        "field": "access_region_ids",
                        "home_region_id": str(user.region_id),
                    },
                )

        if target_scope != user.data_scope:
            changes["data_scope"] = (user.data_scope, target_scope)
            user.data_scope = target_scope

        if target_regions != current_regions:
            for region_id in current_regions - target_regions:
                await self.session.execute(
                    delete(UserRegion)
                    .where(UserRegion.org_id == self.org_id)
                    .where(UserRegion.user_id == user.id)
                    .where(UserRegion.region_id == region_id)
                )
            for region_id in target_regions - current_regions:
                self.session.add(
                    UserRegion(
                        org_id=self.org_id, user_id=user.id, region_id=region_id
                    )
                )
            changes["access_region_ids"] = (
                sorted(str(r) for r in current_regions),
                sorted(str(r) for r in target_regions),
            )

    # ----------------------------------------------------------------- update

    async def update(
        self,
        user_id: uuid.UUID,
        *,
        first_name: str | None = None,
        last_name: str | None = None,
        email: str | None = None,
        role: str | None = None,
        region_id: uuid.UUID | None = None,
        is_active: bool | None = None,
        is_locked: bool | None = None,
        is_restricted_partner: bool | None = None,
        mobile_number: str | None = None,
        department: str | None = None,
        job_title: str | None = None,
        work_location: str | None = None,
        password: str | None = None,
        data_scope: str | None = None,
        access_region_ids: list[uuid.UUID] | None = None,
        division: str | None = None,
    ) -> User:
        """Update a user. None means "leave alone"."""
        self._assert_can_write()
        user = await self.get(user_id)

        # Escalation + lockout guards on self-edit.
        if user.id == self.actor.user_id:
            if role is not None and role != user.role.value:
                raise PermissionDenied(
                    "You cannot change your own role. Ask another admin.",
                )
            if is_active is False:
                raise PermissionDenied(
                    "You cannot deactivate yourself.",
                )

        changes: dict[str, Any] = {}

        # ── Email — the sign-in address ────────────────────────────────────
        # Normalised the same way the login path normalises what a user types,
        # so a capitalised entry here cannot produce an account nobody can sign
        # in to.
        if email is not None:
            new_email = email.strip().lower()
            if new_email and new_email != user.email:
                clash = (
                    await self.session.execute(
                        select(User)
                        .where(User.org_id == self.org_id)
                        .where(User.email == new_email)
                        .where(User.id != user.id)
                    )
                ).scalar_one_or_none()
                if clash is not None:
                    # Mirrors create()'s message. Refused rather than allowed to
                    # hit the (org_id, email) unique index as a 500.
                    raise Conflict(
                        f"User with email {new_email!r} already exists in this org.",
                        details={
                            "email": new_email,
                            "existing_user_id": str(clash.id),
                            "code": "email_taken",
                        },
                    )
                changes["email"] = (user.email, new_email)
                user.email = new_email

                # A PLACEHOLDER Entra id is stale once the address changes, and
                # worse: `jit_provision_or_get` refuses to bind a real Microsoft
                # identity to a row that already carries one ("already linked to
                # a different sign-in identity"), so leaving it would lock this
                # person out of SSO permanently. Seed scripts write these
                # placeholders; admin-created users have none. A REAL Entra
                # object id is left alone — it is the stable identifier and the
                # address is not what SSO matches on.
                if user.entra_object_id and user.entra_object_id.startswith("local-"):
                    changes["entra_object_id"] = (user.entra_object_id, None)
                    user.entra_object_id = None

        if first_name is not None and first_name != user.first_name:
            changes["first_name"] = (user.first_name, first_name)
            user.first_name = first_name
        if last_name is not None and last_name != user.last_name:
            changes["last_name"] = (user.last_name, last_name)
            user.last_name = last_name
        if role is not None:
            role_enum = _coerce_role(role)
            self._assert_role_grantable(role_enum)
            if role_enum != user.role:
                changes["role"] = (user.role.value, role_enum.value)
                user.role = role_enum
        # Division + role are validated TOGETHER, against the values this call
        # leaves in place: changing only the role to a Staffing one must still
        # find a Staffing division, and moving only the division must still
        # find a role that exists there.
        if division is not None or role is not None:
            target_division = (
                _coerce_division(division) if division is not None else user.division
            )
            _assert_role_fits_division(user.role.value, target_division)
            if target_division != user.division:
                await self._assert_division_enabled(target_division)
                changes["division"] = (user.division, target_division)
                user.division = target_division
        if region_id is not None and region_id != user.region_id:
            await self.assert_region_in_org(region_id)  # R-1
            changes["region_id"] = (str(user.region_id), str(region_id))
            user.region_id = region_id
        if is_active is not None and is_active != user.is_active:
            changes["is_active"] = (user.is_active, is_active)
            user.is_active = is_active
        if is_locked is not None and is_locked != user.is_locked:
            changes["is_locked"] = (user.is_locked, is_locked)
            user.is_locked = is_locked
        if (
            is_restricted_partner is not None
            and is_restricted_partner != user.is_restricted_partner
        ):
            changes["is_restricted_partner"] = (
                user.is_restricted_partner,
                is_restricted_partner,
            )
            user.is_restricted_partner = is_restricted_partner
        # Profile fields — empty string from the admin form means "clear",
        # None means "leave alone" (matches PATCH semantics).
        if mobile_number is not None and mobile_number != (user.mobile_number or ""):
            changes["mobile_number"] = (user.mobile_number, mobile_number or None)
            user.mobile_number = mobile_number or None
        if department is not None and department != (user.department or ""):
            changes["department"] = (user.department, department or None)
            user.department = department or None
        if job_title is not None and job_title != (user.job_title or ""):
            changes["job_title"] = (user.job_title, job_title or None)
            user.job_title = job_title or None
        if work_location is not None and work_location != (user.work_location or ""):
            changes["work_location"] = (user.work_location, work_location or None)
            user.work_location = work_location or None
        # Admin-initiated password reset. Only acts when a non-empty
        # password was supplied — empty/None means "leave unchanged".
        # Audit captures the fact of a reset but never the value.
        if password:
            user.password_hash = hash_password(password)
            changes["password_hash"] = ("<redacted>", "<reset>")

        # LAST, deliberately. Both of its coherence checks read values this
        # method may just have changed — the new role, and the new home region.
        # Running it earlier would validate the policy against the row as it
        # was, and pass a combination that is about to become invalid.
        await self._apply_access_policy(
            user,
            data_scope=data_scope,
            access_region_ids=access_region_ids,
            changes=changes,
        )

        if changes:
            await self.write_audit(
                action="user.updated",
                entity_type="users",
                entity_id=user.id,
                context={"changes": {k: list(v) for k, v in changes.items()}},
            )

        return user

    # --------------------------------------------------------------- deactivate

    async def deactivate(self, user_id: uuid.UUID) -> User:
        """Soft-deactivate a user (sets is_active=False). Idempotent."""
        return await self.update(user_id, is_active=False)
