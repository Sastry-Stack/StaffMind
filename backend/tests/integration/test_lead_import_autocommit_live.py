
from __future__ import annotations

import uuid

import pytest

from tests.integration.conftest import ensure_region
from sqlalchemy import func, select

from src.services.base import ActorContext
from src.models.account import Account
from src.models.lead import Lead
from src.services.bulk_import_service import BulkImportService

pytestmark = pytest.mark.integration


def _admin(w, *, region_id=..., user=None):
    u = user or w.user_exec_a
    return ActorContext(
        org_id=u.org_id,
        user_id=u.id,
        role="org_admin",
        region_id=u.region_id if region_id is ... else region_id,
        is_restricted_partner=False,
    )


async def _source_channel(session, org_id, code="inbound_marketing"):
    from src.models.lead_source import LeadSource

    sc = LeadSource(
        org_id=org_id, code=code, label=code.replace("_", " ").title(), is_active=True,
    )
    session.add(sc)
    await session.flush()
    return sc


async def _upload(session, actor, csv_text, name="leads.csv"):
    svc = BulkImportService(session, actor)
    job = await svc.upload_csv(
        entity_type="lead",
        file_bytes=csv_text.encode("utf-8"),
        file_name=name,
    )
    return svc, job


@pytest.mark.asyncio
async def test_lead_file_commits_on_upload_with_no_review_step(session, seeded_world):
    w = seeded_world
    await _source_channel(session, w.org_a.id)
    svc, job = await _upload(
        session, _admin(w),
        "subject,source_channel,company_name\n"
        "Website enquiry,inbound_marketing,Acme Rockets\n",
    )
    assert job.status == "committed"
    assert (job.rows_committed, job.rows_failed, job.rows_pending_review) == (1, 0, 0)
    assert (await svc.list_rows(job.id))[0].status == "committed"

    lead = (
        await session.execute(select(Lead).where(Lead.subject == "Website enquiry"))
    ).scalars().one()
    assert lead.company_name == "Acme Rockets"


@pytest.mark.asyncio
async def test_unknown_account_is_created_and_the_lead_attached_to_it(
    session, seeded_world
):
    w = seeded_world
    await _source_channel(session, w.org_a.id)
    await ensure_region(session, w.org_a.id)
    name = f"Test {uuid.uuid4().hex[:6]}"

    _svc, job = await _upload(
        session, _admin(w),
        "subject,source_channel,account_name\n"
        f"First contact,inbound_marketing,{name}\n",
    )
    assert (job.rows_committed, job.rows_failed) == (1, 0)

    acct = (
        await session.execute(
            select(Account)
            .where(Account.org_id == w.org_a.id)
            .where(Account.name == name)
        )
    ).scalars().one()
    lead = (
        await session.execute(select(Lead).where(Lead.subject == "First contact"))
    ).scalars().one()
    assert lead.account_id == acct.id
    assert lead.region_id == acct.region_id


@pytest.mark.asyncio
async def test_one_file_naming_the_same_new_company_twice_creates_one_account(
    session, seeded_world
):
    w = seeded_world
    await _source_channel(session, w.org_a.id)
    await ensure_region(session, w.org_a.id)
    name = f"Test {uuid.uuid4().hex[:6]}"

    _svc, job = await _upload(
        session, _admin(w),
        "subject,source_channel,account_name\n"
        f"Enquiry one,inbound_marketing,{name}\n"
        f"Enquiry two,inbound_marketing,{name}\n",
    )
    assert (job.rows_committed, job.rows_failed) == (2, 0)

    count = (
        await session.execute(
            select(func.count())
            .select_from(Account)
            .where(Account.org_id == w.org_a.id)
            .where(Account.name == name)
        )
    ).scalar_one()
    assert count == 1, "find-or-create, not create-per-row"


@pytest.mark.asyncio
async def test_created_account_belongs_to_the_lead_owner_not_the_importer(
    session, seeded_world
):
    w = seeded_world
    await _source_channel(session, w.org_a.id)
    await ensure_region(session, w.org_a.id)
    rep = w.user_rep_a1
    admin_actor = _admin(w)
    assert rep.id != admin_actor.user_id
    name = f"Test {uuid.uuid4().hex[:6]}"

    _svc, job = await _upload(
        session, admin_actor,
        "subject,source_channel,account_name,owner_email\n"
        f"Owned lead,inbound_marketing,{name},{rep.email}\n",
    )
    assert (job.rows_committed, job.rows_failed) == (1, 0), job.rows_failed

    acct = (
        await session.execute(select(Account).where(Account.name == name))
    ).scalars().one()
    lead = (
        await session.execute(select(Lead).where(Lead.subject == "Owned lead"))
    ).scalars().one()
    assert lead.owner_user_id == rep.id
    assert acct.owner_user_id == rep.id


@pytest.mark.asyncio
async def test_a_name_in_the_owner_email_column_still_resolves(session, seeded_world):
    w = seeded_world
    await _source_channel(session, w.org_a.id)
    await ensure_region(session, w.org_a.id)
    rep = w.user_rep_a1
    full_name = f"{rep.first_name} {rep.last_name}"

    _svc, job = await _upload(
        session, _admin(w),
        "subject,source_channel,company_name,owner_email\n"
        f"Named owner,inbound_marketing,Acme Rockets,{full_name}\n",
    )
    assert (job.rows_committed, job.rows_failed) == (1, 0)
    lead = (
        await session.execute(select(Lead).where(Lead.subject == "Named owner"))
    ).scalars().one()
    assert lead.owner_user_id == rep.id


@pytest.mark.asyncio
async def test_a_duplicate_lead_is_still_not_created(session, seeded_world):
    w = seeded_world
    await _source_channel(session, w.org_a.id)
    await ensure_region(session, w.org_a.id)
    name = f"Test {uuid.uuid4().hex[:6]}"
    csv = (
        "subject,source_channel,account_name\n"
        f"Same subject,inbound_marketing,{name}\n"
    )
    _svc, first = await _upload(session, _admin(w), csv)
    assert first.rows_committed == 1

    svc, second = await _upload(session, _admin(w), csv, name="again.csv")
    assert second.rows_committed == 0
    assert (await svc.list_rows(second.id))[0].status == "duplicate"

    total = (
        await session.execute(
            select(func.count()).select_from(Lead)
            .where(Lead.subject == "Same subject")
        )
    ).scalar_one()
    assert total == 1


@pytest.mark.asyncio
async def test_an_ambiguous_row_is_still_rejected(session, seeded_world):
    w = seeded_world
    await _source_channel(session, w.org_a.id)
    await ensure_region(session, w.org_a.id)

    svc, job = await _upload(
        session, _admin(w),
        "subject,source_channel,account_name,company_name\n"
        "Ambiguous,inbound_marketing,Some Co,Other Co\n",
    )
    assert job.rows_committed == 0
    row = (await svc.list_rows(job.id))[0]
    assert row.status == "rejected"
    assert "EITHER" in (row.validation_error or "")
    for candidate in ("Some Co", "Other Co"):
        assert (
            await session.execute(
                select(func.count()).select_from(Account)
                .where(Account.name == candidate)
            )
        ).scalar_one() == 0


@pytest.mark.asyncio
async def test_no_account_is_left_behind_when_the_lead_itself_fails(
    session, seeded_world
):
    w = seeded_world
    await _source_channel(session, w.org_a.id)
    await ensure_region(session, w.org_a.id)
    name = f"Test {uuid.uuid4().hex[:6]}"

    svc, job = await _upload(
        session, _admin(w),
        "subject,source_channel,account_name,owner_email\n"
        f"Doomed,inbound_marketing,{name},nobody@nowhere.test\n",
    )
    assert (job.rows_committed, job.rows_failed) == (0, 1)
    row = (await svc.list_rows(job.id))[0]
    assert "Owner not found" in (row.validation_error or "")
    assert (
        await session.execute(
            select(func.count()).select_from(Account).where(Account.name == name)
        )
    ).scalar_one() == 0, "orphan account left behind by a failed row"
