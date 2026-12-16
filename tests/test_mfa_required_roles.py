"""The one home for who may sign in with a local password.

`_MFA_REQUIRED_ROLES` is the whole of the policy — `_role_requires_mfa` reads
it, `local_login` applies it once, and there is no org setting, no admin screen
and no environment variable that edits the membership. A change to that set is
therefore a change to the product's authentication posture, and it should fail
a test rather than slip through as a one-word diff.
"""

from __future__ import annotations

from src.models.user import UserRole
from src.routers.auth import _MFA_REQUIRED_ROLES, _role_requires_mfa


def test_exec_may_sign_in_with_a_password() -> None:
    """AMENDED 2026-12-08, at the org's request.

    `exec` used to be in the set. It is not any more, and this test is the
    tombstone: putting it back is a decision somebody has to make on purpose,
    with this file in the diff.

    The cost was stated when the change was made rather than discovered later.
    `exec` is the consolidated-money role — forecast, Book of Business,
    backlog, actuals, attainment, and the filtered exports that carry them — so
    the widest view of the company's financial position is now reachable with
    one factor. What did NOT change: the role's reads, its leadership gates,
    and the `export.generated` audit row behind every file it takes.
    """
    assert "exec" not in _MFA_REQUIRED_ROLES
    assert _role_requires_mfa("exec") is False


def test_the_roles_that_administer_the_system_still_require_sso() -> None:
    """The three that did not move.

    `org_admin` and `super_admin` administer the access system itself: who
    exists, what role they hold, what scope they read. That is the one
    compromise that can widen itself and then cover its own tracks, which is
    why it is not traded for convenience.

    `sales_manager` can close a deal Won — which activates the customer,
    updates the Book of Business and fires the downstream revenue events other
    teams plan against — and can set targets, approve agent actions and
    soft-delete records. Authority to MOVE the number, not merely to read it.
    """
    for role in ("org_admin", "super_admin", "sales_manager"):
        assert role in _MFA_REQUIRED_ROLES, role
        assert _role_requires_mfa(role) is True, role


def test_an_unprivileged_role_is_unaffected() -> None:
    """The rule has never applied to the roles that do the daily work, and the
    amendment did not widen it to them by accident."""
    for role in ("sales_rep", "pre_sales", "sales_ops", "restricted_partner"):
        assert _role_requires_mfa(role) is False, role


def test_every_member_of_the_set_is_a_real_role() -> None:
    """A typo here fails OPEN — an unmatched string gates nobody, and the
    login path would go on refusing nothing with no error anywhere."""
    known = {r.value for r in UserRole}
    assert _MFA_REQUIRED_ROLES <= known, _MFA_REQUIRED_ROLES - known
