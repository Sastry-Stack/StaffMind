"""The composite keys refuse, and the sweep that covers the rest actually sees.

TWO HALVES OF ONE CONTROL
-------------------------
Phase 13a closed 6 more foreign keys with composite `(org_id, child) ->
parent(org_id, id)` constraints, taking the total from 8 to 14. That leaves
~83 relationships where nothing in the database stops a record pointing at
another tenant's parent, and `services/tenant_integrity.sweep` is the only
thing watching them.

So this file proves both: that an enforced relationship REFUSES, and that the
sweep over the unenforced ones FINDS a violation when one exists. The second
matters more. A detector that has never detected anything is not a detector —
it is a function that returns an empty list, and the two are indistinguishable
until the day you need them not to be.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from src.services.tenant_integrity import EXPECTED_CROSS_TENANT, sweep

pytestmark = pytest.mark.integration


# ------------------------------------------------- the enforced relationships


@pytest.mark.asyncio
async def test_a_contact_cannot_point_at_another_orgs_account(session, seeded_world):
    """`fk_contacts_account_same_org`, added by migration 0093.

    This is the shape finding R-1 took: the service layer let a cross-tenant
    foreign key through and the composite constraint refused the row. Before
    0093 this INSERT succeeded — the database had no opinion about it.
    """
    from src.models.contact import Contact

    w = seeded_world

    # A SAVEPOINT, not a plain flush. An IntegrityError aborts the whole
    # transaction, and this fixture's session lives inside an outer one that
    # teardown rolls back — so recovering with `session.rollback()` tears that
    # down too and the error surfaces at teardown as "transaction already
    # deassociated from connection". The savepoint confines the damage to the
    # statement under test.
    savepoint = await session.begin_nested()
    session.add(Contact(
        org_id=w.org_a.id,              # org A's contact...
        account_id=w.account_b1.id,     # ...on org B's account
        first_name="Cross", last_name="Tenant",
    ))
    with pytest.raises(IntegrityError) as excinfo:
        await session.flush()
    assert "same_org" in str(excinfo.value), (
        "the write was refused, but not by the tenancy constraint — check "
        f"which constraint actually fired: {str(excinfo.value)[:200]}"
    )
    await savepoint.rollback()


@pytest.mark.asyncio
async def test_the_same_write_is_allowed_inside_one_org(session, seeded_world):
    """The control, and the reason the test above means something.

    A constraint that refused every contact would satisfy it perfectly.
    """
    from src.models.contact import Contact

    w = seeded_world
    session.add(Contact(
        org_id=w.org_a.id, account_id=w.account_a1.id,
        first_name="Same", last_name="Tenant",
    ))
    await session.flush()  # must not raise


# ----------------------------------------------------- the sweep, proved live


@pytest.mark.asyncio
async def test_the_sweep_is_clean_and_is_actually_looking(session):
    """Clean, AND covering enough to mean something.

    The floor is the anti-vacuity half. A sweep whose relationship query
    silently returned nothing would report "0 violations" and look identical
    to a healthy system — which is precisely the empty-set failure Phase 2
    found in `enforce_guardrails._enumerate_tenant_tables`.
    """
    result = await sweep(session)
    assert result.clean, f"cross-tenant rows exist: {[str(v) for v in result.violations]}"
    assert result.checked >= 50, (
        f"only {result.checked} unenforced relationships were checked "
        f"({result.summary()}). The catalog query has stopped finding "
        "foreign keys, and this sweep is now agreeing with itself."
    )
    assert result.enforced >= 14, (
        f"only {result.enforced} relationships are guaranteed by a composite "
        "key; Phase 13a left 14. One has been dropped."
    )


@pytest.mark.asyncio
async def test_the_sweep_finds_a_cross_tenant_row(session, seeded_world):
    """THE test of this file.

    A violation is planted on a relationship that has NO composite key —
    `leads.account_id`, which is `ON DELETE SET NULL` and was deliberately
    deferred out of 0093 — and the sweep must name it.

    That the insert succeeds at all is the finding, not a test artifact: it is
    what "107 single-column foreign keys" means in practice. The database
    accepts a lead in one organization whose account belongs to another, and
    until these keys are composite this sweep is the only thing that will ever
    say so.
    """
    from src.models.lead import Lead

    w = seeded_world
    lead = Lead(
        org_id=w.org_a.id,            # org A's lead...
        account_id=w.account_b1.id,   # ...on org B's account
        subject=f"Planted {uuid.uuid4().hex[:8]}",
        owner_user_id=w.user_rep_a1.id,
        region_id=w.region_a1.id,
    )
    session.add(lead)
    await session.flush()  # succeeds today — that IS H-12

    result = await sweep(session)
    assert not result.clean, (
        "a lead in org A pointing at org B's account was planted and the "
        "sweep reported everything clean. It is not looking at "
        "`leads.account_id`, and every other result it has ever given is "
        "worth less than it appeared."
    )
    named = [v for v in result.violations if v.child == "leads" and v.column == "account_id"]
    assert named, (
        f"the sweep found violations but not the planted one: "
        f"{[str(v) for v in result.violations]}"
    )
    assert named[0].rows >= 1


# ------------------------------------------------------- the exemption list


@pytest.mark.asyncio
async def test_the_by_design_exemptions_are_not_stale(session):
    """An exemption for a relationship that no longer exists is a standing
    permission nobody is checking.

    Same guard as `ANONYMOUS_ALLOWLIST` in the route inventory and
    `TWO_HUNDRED_IS_CORRECT` in the isolation sweep. An exception list without
    a staleness check only ever grows.
    """
    rows = (await session.execute(text("""
        SELECT con.conrelid::regclass::text AS child, att.attname AS column_name
        FROM pg_constraint con
        JOIN unnest(con.conkey) WITH ORDINALITY AS k(attnum, ord) ON true
        JOIN pg_attribute att ON att.attrelid = con.conrelid AND att.attnum = k.attnum
        WHERE con.contype = 'f' AND array_length(con.conkey, 1) = 1
    """))).all()
    live = {(r.child, r.column_name) for r in rows}

    stale = sorted(EXPECTED_CROSS_TENANT - live)
    assert not stale, (
        f"EXPECTED_CROSS_TENANT exempts foreign keys that no longer exist: "
        f"{stale}. Remove them — a dead exemption teaches the next reader that "
        "the list is decorative."
    )


# ------------------------------------------- requirements (0103, the Staffing tables)


def _requirement(*, org_id, account_id, owner_user_id, title="Cross-tenant seat"):
    """A minimal valid Requirement. Only the tenancy key is under test."""
    from src.models.requirement import Requirement

    return Requirement(
        org_id=org_id,
        account_id=account_id,
        owner_user_id=owner_user_id,
        short_id="REQ-TEST",
        title=title,
        staffing_type="t_and_m",
        division="staffing",
    )


@pytest.mark.asyncio
async def test_a_requirement_cannot_point_at_another_orgs_account(session, seeded_world):
    """`fk_requirements_account_same_org`, added by migration 0103.

    The Staffing branch shipped `requirements` with a single-column key, which
    is the arrangement 0093 was written to retire. `_create_requirement` stamps
    `org_id` from the actor and takes `account_id` from the payload, so until
    0103 the only thing standing between those two values was one application
    check.
    """
    w = seeded_world

    savepoint = await session.begin_nested()
    session.add(
        _requirement(
            org_id=w.org_a.id,            # org A's requirement...
            account_id=w.account_b1.id,   # ...on org B's account
            owner_user_id=w.user_exec_a.id,
        )
    )
    with pytest.raises(IntegrityError) as excinfo:
        await session.flush()
    assert "same_org" in str(excinfo.value), (
        "the write was refused, but not by the tenancy constraint — check "
        f"which constraint actually fired: {str(excinfo.value)[:200]}"
    )
    await savepoint.rollback()


@pytest.mark.asyncio
async def test_a_requirement_inside_one_org_is_still_allowed(session, seeded_world):
    """The control. A constraint that refused every requirement would satisfy
    the test above perfectly, and break the product entirely."""
    w = seeded_world

    savepoint = await session.begin_nested()
    session.add(
        _requirement(
            org_id=w.org_a.id,
            account_id=w.account_a1.id,
            owner_user_id=w.user_exec_a.id,
            title="Same-org seat",
        )
    )
    await session.flush()
    await savepoint.rollback()
