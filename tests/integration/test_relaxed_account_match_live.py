"""The relaxed account match, against a real database (2026-08-20).

`_resolve_account_id` relaxes the source name in PYTHON and the stored
`normalized_name` in SQL. Two implementations of one rule is exactly the
duplication CLAUDE.md rule 12 warns about — it cannot be avoided here (one side
must run in the query), so it is pinned by test instead: if the two ever
disagree, matches silently stop working.
"""

from __future__ import annotations

import pytest
from sqlalchemy import select

from src.models.account import Account
from src.services.base import ActorContext
from src.services.dynamics_migration import (
    DynamicsMigrationService,
    relaxed_account_name,
)

pytestmark = pytest.mark.asyncio


def _ops(w):
    return ActorContext(org_id=w.org_a.id, user_id=w.user_exec_a.id, role="org_admin",
                        region_id=w.region_a1.id, is_restricted_partner=False)


async def _mk(session, w, name: str) -> Account:
    """Create through the service, so `normalized_name` is written by the same
    code path production uses — the relaxed match reads that stored column."""
    from src.schemas.account import AccountCreate
    from src.services.account_service import AccountService

    return await AccountService(session, _ops(w)).create(
        AccountCreate(name=name, region_id=w.region_a1.id)
    )


async def test_punctuation_only_differences_resolve(session, seeded_world):
    """The two real misses from the Dynamics import."""
    w = seeded_world
    await _mk(session, w, "Mr. Cooper")
    await _mk(session, w, "American Bureau of Shipping (ABS)")
    await session.flush()

    svc = DynamicsMigrationService(session, _ops(w))
    cooper = await svc._resolve_account_id("Mr Cooper")
    abs_ = await svc._resolve_account_id("American Bureau of shipping")
    assert cooper is not None
    assert abs_ is not None
    assert cooper != abs_


async def test_a_hyphen_matches_the_spaced_spelling(session, seeded_world):
    w = seeded_world
    await _mk(session, w, "Oil-Dri Corporation")
    await session.flush()
    svc = DynamicsMigrationService(session, _ops(w))
    assert await svc._resolve_account_id("Oil Dri Corporation") is not None


async def test_two_candidates_are_REFUSED_not_guessed(session, seeded_world):
    """The load-bearing safety rule. "Acme (US)" and "Acme (UK)" both reduce to
    "acme"; choosing either would file records under the wrong company, quietly,
    in a way nobody would find later."""
    w = seeded_world
    await _mk(session, w, "Acme (US)")
    await _mk(session, w, "Acme (UK)")
    await session.flush()

    svc = DynamicsMigrationService(session, _ops(w))
    assert await svc._resolve_account_id("Acme") is None


async def test_a_typo_still_does_not_match(session, seeded_world):
    """Relaxing punctuation must not become fuzzy matching."""
    w = seeded_world
    await _mk(session, w, "Marriott International")
    await session.flush()
    svc = DynamicsMigrationService(session, _ops(w))
    assert await svc._resolve_account_id("Marriot International") is None


async def test_an_exact_match_still_wins_over_the_relaxed_path(session, seeded_world):
    """Strict first: if a name matches exactly, the loose attempt must never get
    a chance to prefer something else."""
    w = seeded_world
    exact = await _mk(session, w, "Kroger")
    await _mk(session, w, "Kroger (Retail)")
    await session.flush()
    svc = DynamicsMigrationService(session, _ops(w))
    assert await svc._resolve_account_id("Kroger") == exact.id


async def test_the_python_and_sql_relaxations_agree(session, seeded_world):
    """One rule, two implementations — assert they produce the same answer for
    every account in the tenant. A divergence here is invisible in production:
    matches simply stop happening."""
    from sqlalchemy import func

    w = seeded_world
    for n in ["Mr. Cooper", "American Bureau of Shipping (ABS)", "Oil-Dri Corporation",
              "L'Oreal USA", "AT&T", "Sysco  Foods", "Addus HomeCare (HLS)"]:
        await _mk(session, w, n)
    await session.flush()

    relaxed_col = func.trim(
        func.regexp_replace(
            func.regexp_replace(
                func.regexp_replace(
                    func.regexp_replace(
                        Account.normalized_name, r"\s*\([^)]*\)\s*$", ""
                    ),
                    r"[-/]+", " ", "g",
                ),
                r"[^a-z0-9 ]+", "", "g",
            ),
            r"\s+", " ", "g",
        )
    )
    rows = (
        await session.execute(
            select(Account.name, relaxed_col)
            .where(Account.org_id == w.org_a.id)
            .where(Account.is_deleted.is_(False))
        )
    ).all()
    assert rows
    for name, sql_value in rows:
        assert sql_value == relaxed_account_name(name), (
            f"SQL and Python disagree for {name!r}: "
            f"{sql_value!r} vs {relaxed_account_name(name)!r}"
        )
