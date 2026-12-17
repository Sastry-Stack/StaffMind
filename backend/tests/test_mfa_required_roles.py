
from __future__ import annotations

from src.models.user import UserRole
from src.routers.auth import _MFA_REQUIRED_ROLES, _role_requires_mfa


def test_exec_may_sign_in_with_a_password() -> None:
    assert "exec" not in _MFA_REQUIRED_ROLES
    assert _role_requires_mfa("exec") is False


def test_the_roles_that_administer_the_system_still_require_sso() -> None:
    for role in ("org_admin", "super_admin", "sales_manager"):
        assert role in _MFA_REQUIRED_ROLES, role
        assert _role_requires_mfa(role) is True, role


def test_an_unprivileged_role_is_unaffected() -> None:
    for role in ("sales_rep", "pre_sales", "sales_ops", "restricted_partner"):
        assert _role_requires_mfa(role) is False, role


def test_every_member_of_the_set_is_a_real_role() -> None:
    known = {r.value for r in UserRole}
    assert _MFA_REQUIRED_ROLES <= known, _MFA_REQUIRED_ROLES - known
