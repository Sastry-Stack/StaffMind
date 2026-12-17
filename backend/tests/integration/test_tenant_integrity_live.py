
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from src.services.tenant_integrity import EXPECTED_CROSS_TENANT, sweep

pytestmark = pytest.mark.integration


@pytest.mark.asyncio
async def test_a_contact_cannot_point_at_another_orgs_account(session, seeded_world):
    from src.models.contact import Contact

    w = seeded_world

    savepoint = await session.begin_nested()
    session.add(Contact(
        org_id=w.org_a.id,
        account_id=w.account_b1.id,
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
    from src.models.contact import Contact

    w = seeded_world
    session.add(Contact(
        org_id=w.org_a.id, account_id=w.account_a1.id,
        first_name="Same", last_name="Tenant",
    ))
    await session.flush()


@pytest.mark.asyncio
async def test_the_sweep_is_clean_and_is_actually_looking(session):
    result = await sweep(session)
    assert result.clean, f"cross-tenant rows exist: {[str(v) for v in result.violations]}"
    assert result.checked >= 50, (
        f"only {result.checked} unenforced relationships were checked "
        f"({result.summary()}). The catalog query has stopped finding "
        "foreign keys, and this sweep is now agreeing with itself."
    )
    assert result.enforced >= 14, (
        f"only {result.enforced} relationships are guaranteed by a composite "
        "key; an earlier migration left 14. One has been dropped."
    )


@pytest.mark.asyncio
async def test_the_sweep_finds_a_cross_tenant_row(session, seeded_world):
    from src.models.lead import Lead

    w = seeded_world
    lead = Lead(
        org_id=w.org_a.id,
        account_id=w.account_b1.id,
        subject=f"Planted {uuid.uuid4().hex[:8]}",
        owner_user_id=w.user_rep_a1.id,
        region_id=w.region_a1.id,
    )
    session.add(lead)
    await session.flush()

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


@pytest.mark.asyncio
async def test_the_by_design_exemptions_are_not_stale(session):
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


def _requirement(*, org_id, account_id, owner_user_id, title="Cross-tenant seat"):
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
    w = seeded_world

    savepoint = await session.begin_nested()
    session.add(
        _requirement(
            org_id=w.org_a.id,
            account_id=w.account_b1.id,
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
