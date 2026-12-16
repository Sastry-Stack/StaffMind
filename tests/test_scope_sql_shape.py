"""Shape tests for the Iron Rule 4 scope helpers.

These compile the SQL the scope helpers emit and assert the WHERE clauses
are actually present. They do NOT require a live DB. They prove the
helpers are wired into the query — the live-Postgres integration tests
(tests/integration/) prove the DB executes them correctly.

Spec: ../staffmind-spec/CLAUDE.md §IR-4, §Enumeration Discipline.

This was missing in v1/v2 — RA-1..RA-5 happened because we didn't have
a way to PROVE the SQL contained the filter. Now we do.
"""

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
    """Render SQL with literal binds so we can grep for WHERE clauses."""
    return str(stmt.compile(
        dialect=postgresql.dialect(),
        compile_kwargs={"literal_binds": True},
    )).lower()


# --- apply_region_scope ------------------------------------------------------

def test_region_scope_is_not_applied_for_sales_rep() -> None:
    """AMENDED 2026-08-12 — this test asserted the opposite until the org
    removed `sales_rep` from REGION_SCOPED_ROLES. A rep now reads org-wide, so
    the region literal must NOT be in the WHERE clause. Org scoping is asserted
    separately and is untouched."""
    svc = TenantScopedService.__new__(TenantScopedService)
    svc.actor = _make_actor("sales_rep")
    svc._rp_allow_cache = None
    stmt = select(Account).where(Account.org_id == svc.org_id)
    scoped = svc.apply_region_scope(stmt, Account.region_id)
    sql = _compile(scoped)
    assert "33333333-3333-3333-3333-333333333333" not in sql, (
        "A sales_rep is no longer region-scoped; the region filter must be absent."
    )
    # The layer that did NOT move: tenancy.
    assert "org_id" in sql


@pytest.mark.parametrize("cross_region_role", ["sales_rep", "sales_manager"])
def test_region_scope_skipped_for_cross_region_sales_roles(cross_region_role: str) -> None:
    """The amendment applies to BOTH sales roles, on every entity."""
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
    # Region filter must NOT appear — leadership sees all regions.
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
    # `sales_rep` / `sales_manager` removed 2026-08-12 — they are cross-region
    # now and are asserted as such above. Pre-sales + the external partner are
    # the roles Iron Rule 4's region layer still governs.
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


# --- apply_restricted_partner_scope ------------------------------------------

async def _scope_rp(svc, account_col, allow_list):
    """Helper: pre-populate the RP cache and run the scope."""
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
    # No additional IN-list or false() filter should appear.
    assert " in (" not in sql.split("where")[1] if "where" in sql else True
    assert "false" not in sql.split("where")[1] if "where" in sql else True


@pytest.mark.asyncio
async def test_rp_scope_empty_allowlist_emits_false() -> None:
    svc = TenantScopedService.__new__(TenantScopedService)
    svc.actor = _make_actor("restricted_partner", is_restricted_partner=True)
    scoped = await _scope_rp(svc, Account.id, [])
    sql = _compile(scoped)
    # Empty allow-list — the scope helper appends `WHERE false` so zero rows return.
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


# --- Service-level: prove the SQL emitted by services has BOTH layers -------

@pytest.mark.asyncio
async def test_account_list_sql_has_org_and_region_filter() -> None:
    """Builds the SQL AccountService.list would emit for a still-region-scoped
    role and asserts BOTH layers are present.

    Uses `pre_sales` since 2026-08-12: `sales_rep` no longer carries the region
    layer, so it can no longer prove the layer is wired in. The assertion is the
    same one that mattered (RA-1..RA-5) — only the actor changed.
    """
    from src.services.account_service import AccountService

    svc = AccountService.__new__(AccountService)
    svc.actor = _make_actor("pre_sales")
    svc._rp_allow_cache = None
    # Build the inner SQL like .list() does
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
    # `pre_sales` for the same reason as the account test above.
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
    """Asserts the region UUID LITERAL, not the column name.

    `assert "region_id" in sql` (what this used to do) can never fail — the
    column is in the SELECT list whether or not a WHERE filter exists. That is
    why this test kept passing through the 2026-08-12 amendment while the tests
    around it correctly failed. Actor switched to `pre_sales` for the same
    reason as the two above.
    """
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
    # Region UUID is the actor's; exec is leadership → no filter.
    assert "33333333-3333-3333-3333-333333333333" not in sql


# --- Cross-entity proof: every model in ENTITY_SERVICE_MAP can be filtered --

def test_every_mapped_table_model_has_a_region_or_account_anchor() -> None:
    """For each tenant table in the enumeration map, verify the model has
    either a region_id column (direct region scope) or an account_id
    column (indirect via JOIN + restricted-partner). This is the schema
    half of the enumeration discipline."""
    from src.services.activity_service import ActivityService  # noqa: F401
    pairs = [
        (Account, "region_id"),
        (Contact, "account_id"),    # indirect via account
        (Lead, "region_id"),
        (Opportunity, "region_id"),
        (GoalAspiration, "account_id"),  # indirect
        (Activity, "account_id"),  # via coalesce
    ]
    for model, col in pairs:
        assert hasattr(model, col), (
            f"{model.__name__} missing the scope-anchor column {col!r}"
        )
