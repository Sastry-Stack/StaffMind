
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

_WRITE_ROLES: frozenset[str] = frozenset({"org_admin", "super_admin"})

_UNRESTRICTABLE_ROLES: frozenset[str] = frozenset({"org_admin", "super_admin"})

_SUPER_ADMIN_ONLY_ROLES: frozenset[str] = frozenset(
    {UserRole.SUPER_ADMIN.value, UserRole.DELIVERY_PMO_SYSTEM.value}
)

_TENANT_UNGRANTABLE_ROLES: frozenset[str] = frozenset(
    {UserRole.PLATFORM_ADMIN.value}
)


def _coerce_division(value: str | None) -> str:
    if value is None or value == "":
        return DEFAULT_DIVISION
    v = value.strip().lower()
    if v not in DIVISIONS:
        raise Validation(
            f"{value!r} is not a division. Choose Services or Staffing.",
            details={"field": "division", "allowed": sorted(DIVISIONS)},
        )
    return v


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
    try:
        return UserRole(value)
    except ValueError as exc:
        raise Validation(
            f"Unknown role {value!r}. Allowed: {[r.value for r in UserRole]}",
            details={"value": value, "allowed": [r.value for r in UserRole]},
        ) from exc


class UserManagementService(TenantScopedService):


    async def _assert_division_enabled(self, division: str) -> None:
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


    async def get(self, user_id: uuid.UUID) -> User:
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


    async def set_ramp_profile(
        self,
        user_id: uuid.UUID,
        *,
        hire_date: _date | None,
        reports_to_user_id: uuid.UUID | None,
        fields: set[str],
    ) -> User:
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
        self._assert_can_write()
        role_enum = _coerce_role(role)
        self._assert_role_grantable(role_enum)
        division_value = _coerce_division(division)
        _assert_role_fits_division(role_enum.value, division_value)
        await self._assert_division_enabled(division_value)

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
            approval_status="approved",
            password_hash=hash_password(password) if password else None,
        )
        self.session.add(user)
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
                "password_set": password is not None and password != "",
                "division": division_value,
                "data_scope": user.data_scope,
                "access_region_ids": sorted(
                    str(r) for r in (access_region_ids or [])
                ),
            },
        )
        return user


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
            raise Conflict(
                f"{data_scope!r} is not a data access setting. "
                "Use 'organization' or 'own'.",
                details={"field": "data_scope", "allowed": sorted(DATA_SCOPES)},
            )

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
            for region_id in sorted(target_regions, key=str):
                await self.assert_region_in_org(region_id)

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
        self._assert_can_write()
        user = await self.get(user_id)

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
            await self.assert_region_in_org(region_id)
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
        if password:
            user.password_hash = hash_password(password)
            changes["password_hash"] = ("<redacted>", "<reset>")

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


    async def deactivate(self, user_id: uuid.UUID) -> User:
        return await self.update(user_id, is_active=False)
