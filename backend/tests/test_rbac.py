
from __future__ import annotations

from src.models.user import UserRole


def test_role_enum_complete() -> None:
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
        "staffing_head",
        "account_manager",
        "recruiter",
    }
    actual = {r.value for r in UserRole}
    assert actual == expected


def test_migration_role_restriction_documented() -> None:
    from src.services.dynamics_migration import DynamicsMigrationService

    src = DynamicsMigrationService.ingest_accounts_csv.__code__.co_names
    assert "require_role" in src
