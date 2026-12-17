
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.dialects import postgresql

from src.models.account import Account
from src.models.activity_transcript import Activity
from src.models.contact import Contact
from src.models.goal import GoalAspiration
from src.models.lead import Lead
from src.models.opportunity import Opportunity
from src.services.base import ActorContext, TenantScopedService


def _make_actor(role: str, *, is_restricted_partner: bool = False) -> ActorContext:
    return ActorContext(
        org_id=uuid.UUID("11111111-1111-1111-1111-111111111111"),
        user_id=uuid.UUID("22222222-2222-2222-2222-222222222222"),
        role=role,
        region_id=uuid.UUID("33333333-3333-3333-3333-333333333333"),
        is_restricted_partner=is_restricted_partner,
    )


def _compile(stmt) -> str:
    return str(stmt.compile(
        dialect=postgresql.dialect(),
        compile_kwargs={"literal_binds": True},
    )).lower()


def test_region_scope_is_not_applied_for_sales_rep() -> None:
    svc = TenantScopedService.__new__(TenantScopedService)
    svc.actor = _make_actor("sales_rep")
    svc._rp_allow_cache = None
    stmt = select(Account).where(Account.org_id == svc.org_id)
    scoped = svc.apply_region_scope(stmt, Account.region_id)
    sql = _compile(scoped)
    assert "33333333-3333-3333-3333-333333333333" not in sql, (
        "A sales_rep is no longer region-scoped; the region filter must be absent."
    )
    assert "org_id" in sql


@pytest.mark.parametrize("cross_region_role", ["sales_rep", "sales_manager"])
def test_region_scope_skipped_for_cross_region_sales_roles(cross_region_role: str) -> None:
    svc = TenantScopedService.__new__(TenantScopedService)
    svc.actor = _make_actor(cross_region_role)
    svc._rp_allow_cache = None
    for model, col in ((Account, Account.region_id), (Lead, Lead.region_id),
                       (Opportunity, Opportunity.region_id)):
        stmt = select(model).where(model.org_id == svc.org_id)
        sql = _compile(svc.apply_region_scope(stmt, col))
        assert "33333333-3333-3333-3333-333333333333" not in sql, model.__name__


def test_region_scope_skipped_for_exec() -> None:
    svc = TenantScopedService.__new__(TenantScopedService)
    svc.actor = _make_actor("exec")
    svc._rp_allow_cache = None
    stmt = select(Account).where(Account.org_id == svc.org_id)
    scoped = svc.apply_region_scope(stmt, Account.region_id)
    sql = _compile(scoped)
    assert "33333333-3333-3333-3333-333333333333" not in sql


@pytest.mark.parametrize(
    "leadership_role", ["exec", "org_admin", "super_admin", "sales_ops", "marketing_lead"]
)
def test_region_scope_skipped_for_all_leadership_roles(leadership_role: str) -> None:
    svc = TenantScopedService.__new__(TenantScopedService)
    svc.actor = _make_actor(leadership_role)
    svc._rp_allow_cache = None
    stmt = select(Lead).where(Lead.org_id == svc.org_id)
    scoped = svc.apply_region_scope(stmt, Lead.region_id)
    sql = _compile(scoped)
    assert "33333333-3333-3333-3333-333333333333" not in sql


@pytest.mark.parametrize(
    "region_role", ["pre_sales", "restricted_partner"]
)
def test_region_scope_applied_for_all_region_scoped_roles(region_role: str) -> None:
    svc = TenantScopedService.__new__(TenantScopedService)
    svc.actor = _make_actor(region_role)
    svc._rp_allow_cache = None
    stmt = select(Opportunity).where(Opportunity.org_id == svc.org_id)
    scoped = svc.apply_region_scope(stmt, Opportunity.region_id)
    sql = _compile(scoped)
    assert "33333333-3333-3333-3333-333333333333" in sql


async def _scope_rp(svc, account_col, allow_list):
    svc._rp_allow_cache = frozenset(allow_list)
    stmt = select(Account).where(Account.org_id == svc.org_id)
    return await svc.apply_restricted_partner_scope(stmt, account_col)


@pytest.mark.asyncio
async def test_rp_scope_skipped_for_non_partner() -> None:
    svc = TenantScopedService.__new__(TenantScopedService)
    svc.actor = _make_actor("sales_rep", is_restricted_partner=False)
    svc._rp_allow_cache = None
    stmt = select(Account).where(Account.org_id == svc.org_id)
    scoped = await svc.apply_restricted_partner_scope(stmt, Account.id)
    sql = _compile(scoped)
    assert " in (" not in sql.split("where")[1] if "where" in sql else True
    assert "false" not in sql.split("where")[1] if "where" in sql else True


@pytest.mark.asyncio
async def test_rp_scope_empty_allowlist_emits_false() -> None:
    svc = TenantScopedService.__new__(TenantScopedService)
    svc.actor = _make_actor("restricted_partner", is_restricted_partner=True)
    scoped = await _scope_rp(svc, Account.id, [])
    sql = _compile(scoped)
    assert "false" in sql, (
        "Restricted-partner with empty allow-list must emit a `false` predicate."
    )


@pytest.mark.asyncio
async def test_rp_scope_with_allowlist_emits_in_clause() -> None:
    svc = TenantScopedService.__new__(TenantScopedService)
    svc.actor = _make_actor("restricted_partner", is_restricted_partner=True)
    allowed = [
        uuid.UUID("aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"),
        uuid.UUID("bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"),
    ]
    scoped = await _scope_rp(svc, Account.id, allowed)
    sql = _compile(scoped)
    assert "in (" in sql, "Allow-list must emit an IN(...) clause."
    assert "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa" in sql
    assert "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb" in sql


@pytest.mark.asyncio
async def test_account_list_sql_has_org_and_region_filter() -> None:
    from src.services.account_service import AccountService

    svc = AccountService.__new__(AccountService)
    svc.actor = _make_actor("pre_sales")
    svc._rp_allow_cache = None
    stmt = (
        select(Account)
        .where(Account.org_id == svc.org_id)
        .where(Account.is_deleted.is_(False))
    )
    stmt = svc.apply_region_scope(stmt, Account.region_id)
    stmt = await svc.apply_restricted_partner_scope(stmt, Account.id)
    sql = _compile(stmt)

    assert "org_id" in sql
    assert "11111111-1111-1111-1111-111111111111" in sql
    assert "region_id" in sql
    assert "33333333-3333-3333-3333-333333333333" in sql


@pytest.mark.asyncio
async def test_lead_list_sql_includes_region_filter_for_region_scoped_role() -> None:
    svc = TenantScopedService.__new__(TenantScopedService)
    svc.actor = _make_actor("pre_sales")
    svc._rp_allow_cache = None
    stmt = (
        select(Lead)
        .where(Lead.org_id == svc.org_id)
        .where(Lead.is_deleted.is_(False))
    )
    stmt = svc.apply_region_scope(stmt, Lead.region_id)
    sql = _compile(stmt)
    assert "region_id" in sql
    assert "33333333-3333-3333-3333-333333333333" in sql


@pytest.mark.asyncio
async def test_opportunity_list_sql_includes_region_filter_for_region_scoped_role() -> None:
    svc = TenantScopedService.__new__(TenantScopedService)
    svc.actor = _make_actor("pre_sales")
    svc._rp_allow_cache = None
    stmt = (
        select(Opportunity)
        .where(Opportunity.org_id == svc.org_id)
        .where(Opportunity.is_deleted.is_(False))
    )
    stmt = svc.apply_region_scope(stmt, Opportunity.region_id)
    sql = _compile(stmt)
    assert "33333333-3333-3333-3333-333333333333" in sql


@pytest.mark.asyncio
async def test_opportunity_list_sql_excludes_region_filter_for_exec() -> None:
    svc = TenantScopedService.__new__(TenantScopedService)
    svc.actor = _make_actor("exec")
    svc._rp_allow_cache = None
    stmt = (
        select(Opportunity)
        .where(Opportunity.org_id == svc.org_id)
        .where(Opportunity.is_deleted.is_(False))
    )
    stmt = svc.apply_region_scope(stmt, Opportunity.region_id)
    sql = _compile(stmt)
    assert "33333333-3333-3333-3333-333333333333" not in sql


def test_every_mapped_table_model_has_a_region_or_account_anchor() -> None:
    from src.services.activity_service import ActivityService  # noqa: F401
    pairs = [
        (Account, "region_id"),
        (Contact, "account_id"),
        (Lead, "region_id"),
        (Opportunity, "region_id"),
        (GoalAspiration, "account_id"),
        (Activity, "account_id"),
    ]
    for model, col in pairs:
        assert hasattr(model, col), (
            f"{model.__name__} missing the scope-anchor column {col!r}"
        )
