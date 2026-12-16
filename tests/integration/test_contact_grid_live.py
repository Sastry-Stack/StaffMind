"""Contact grid — server-side sort + keyword search + a created date-range.

Contacts get the same clean listing as Accounts/Opportunities: sortable
columns, keyword filter, Created date-range. All server-driven with
Iron-Rule-4 scoping (contacts inherit region via their owning account).
"""

from __future__ import annotations

import uuid

import pytest

from src.services.contact_service import ContactService

pytestmark = pytest.mark.integration


async def _contact(session, actor_for, w, *, first, last, email=None):
    return await ContactService(session, actor_for(w.user_rep_a1)).create(
        account_id=w.account_a1.id,
        first_name=first,
        last_name=last,
        email=email or f"{first}.{last}.{uuid.uuid4().hex[:6]}@example.com".lower(),
        title="VP Engineering",
    )


@pytest.mark.asyncio
async def test_owner_filter_scopes_to_that_owner(session, seeded_world, actor_for):
    """The Contacts grid's new "Owner" filter — ContactService.list gained
    owner_user_id alongside account_id/q/date-range. Assigning someone ELSE
    on create is manager+ (2026-07-10 governance), so the second row is
    authored by the exec.
    """
    w = seeded_world
    tag = uuid.uuid4().hex[:8]
    mine = await ContactService(session, actor_for(w.user_rep_a1)).create(
        account_id=w.account_a1.id, first_name=f"Mine{tag}", last_name="Owner",
        email=f"mine.{tag}@example.com", owner_user_id=w.user_rep_a1.id,
    )
    await ContactService(session, actor_for(w.user_exec_a)).create(
        account_id=w.account_a1.id, first_name=f"Theirs{tag}", last_name="Owner",
        email=f"theirs.{tag}@example.com", owner_user_id=w.user_rep_a2.id,
    )

    svc = ContactService(session, actor_for(w.user_rep_a1))
    rows, total = await svc.list(owner_user_id=w.user_rep_a1.id, account_id=w.account_a1.id, limit=200)
    ids = {c["id"] for c in rows}
    assert mine.id in ids
    assert total == len(rows)
    assert all(c["owner_user_id"] == w.user_rep_a1.id for c in rows)


@pytest.mark.asyncio
async def test_sort_by_name_ascending_and_descending(session, seeded_world, actor_for):
    w = seeded_world
    await _contact(session, actor_for, w, first="Ann", last="Zephyr")
    await _contact(session, actor_for, w, first="Bob", last="Alpha")
    await _contact(session, actor_for, w, first="Cy", last="Mid")

    svc = ContactService(session, actor_for(w.user_rep_a1))
    asc, _ = await svc.list(account_id=w.account_a1.id, sort="name", order="asc", limit=200)
    lasts = [c["last_name"] for c in asc]
    assert lasts == sorted(lasts, key=str.lower)

    desc, _ = await svc.list(account_id=w.account_a1.id, sort="name", order="desc", limit=200)
    lasts_d = [c["last_name"] for c in desc]
    assert lasts_d == sorted(lasts_d, key=str.lower, reverse=True)


@pytest.mark.asyncio
async def test_keyword_search_filters_by_name_and_email(session, seeded_world, actor_for):
    w = seeded_world
    uniq = f"Meridian{uuid.uuid4().hex[:8]}"
    await _contact(session, actor_for, w, first=uniq, last="Person")
    await _contact(session, actor_for, w, first="Someone", last="Else")

    svc = ContactService(session, actor_for(w.user_rep_a1))
    rows, total = await svc.list(account_id=w.account_a1.id, q=uniq[:12], limit=200)
    assert total >= 1
    assert all(
        uniq[:12].lower() in (c["first_name"] + c["last_name"] + c["email"]).lower()
        for c in rows
    )


@pytest.mark.asyncio
async def test_created_date_range_filters(session, seeded_world, actor_for):
    w = seeded_world
    await _contact(session, actor_for, w, first="Fresh", last="Contact")

    svc = ContactService(session, actor_for(w.user_rep_a1))
    _, past_total = await svc.list(
        account_id=w.account_a1.id, date_from="2000-01-01", date_to="2000-12-31", limit=200
    )
    assert past_total == 0
    _, wide_total = await svc.list(
        account_id=w.account_a1.id, date_from="2000-01-01", date_to="2999-12-31", limit=200
    )
    assert wide_total >= 1


@pytest.mark.asyncio
async def test_unknown_sort_falls_back_safely(session, seeded_world, actor_for):
    w = seeded_world
    await _contact(session, actor_for, w, first="One", last="Only")
    svc = ContactService(session, actor_for(w.user_rep_a1))
    rows, _ = await svc.list(account_id=w.account_a1.id, sort="drop table", order="asc", limit=200)
    assert isinstance(rows, list)
