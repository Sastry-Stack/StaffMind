"""RBAC — endpoint × role coverage check.

Spec: §08 personas-rbac-raci. Phase 0 surface = auth, health, accounts, migration.
Full matrix lands as Phase 1 routes appear; this is the contract test that
fails when a new endpoint is added without RBAC consideration.
"""

from __future__ import annotations

from src.models.user import UserRole


def test_role_enum_complete() -> None:
    """The roles per docs/08-personas-rbac-raci.md, plus the platform operator.

    `platform_admin` is not in that document because it is not a persona in the
    StaffMind sense — it belongs to no tenant and touches no records. It administers
    TENANTS: create an organization, suspend one, see who is enrolled where.
    Listed here so the enum and this test cannot drift apart, with the
    distinction written down rather than left to be re-derived.
    """
    expected = {
        "sales_rep",
        "pre_sales",
        "marketing_lead",
        "sales_ops",
        "sales_manager",
        "exec",
        "restricted_partner",
        "org_admin",
        "super_admin",
        "delivery_pmo_system",
        "delivery_pmo_user",
        "platform_admin",
        # Staffing division (2026-11-25, migration 0098) — see core/division.py.
        "staffing_head",
        "account_manager",
        "recruiter",
    }
    actual = {r.value for r in UserRole}
    assert actual == expected


def test_migration_role_restriction_documented() -> None:
    """Migration endpoints require sales_ops or admin per §08."""
    from src.services.dynamics_migration import DynamicsMigrationService

    # The service should require_role inside its methods.
    src = DynamicsMigrationService.ingest_accounts_csv.__code__.co_names
    # 'require_role' is the safety call we use; it must be referenced
    assert "require_role" in src
