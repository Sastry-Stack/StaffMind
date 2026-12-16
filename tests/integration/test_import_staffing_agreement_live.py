"""A Staffing account's Agreement arrives through Import — and only there.

Before 2026-11-26 the account importer offered no Agreement column, so every
imported Staffing account landed as "No agreement yet" and the MSA had to be
re-keyed by hand on each one. These tests drive the real importer with the
session pinned to a division, the way `core/deps.py` pins a request's:

* a STAFFING import stores the relationship and both MSA dates;
* a SERVICES import carrying an agreement is refused per row, saying why —
  and the preview counted that refusal before anything was written, so the
  two cannot disagree;
* a Services import with the columns left blank still imports (the control:
  without it, the refusal test would pass if Services imports were broken).
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from src.db.division_scope import DIVISION_KEY, set_session_division
from src.models.account import Account
from src.models.bulk_import import BulkImportRow
from src.models.user import User, UserRole
from src.services.base import ActorContext
from src.services.bulk_import_service import BulkImportService
from src.services.import_mapping_rules import suggest_mapping

pytestmark = pytest.mark.integration


def _actor(user: User) -> ActorContext:
    return ActorContext(
        org_id=user.org_id,
        user_id=user.id,
        role=user.role.value,
        region_id=user.region_id,
        is_restricted_partner=False,
    )


@pytest.fixture
async def pinned(session):
    """Pin the session to a division for one test, then unpin it — the
    session fixture is shared, and a leaked division would filter every later
    test's reads."""
    def pin(division: str) -> None:
        set_session_division(session, division)

    yield pin
    getattr(session, "sync_session", session).info.pop(DIVISION_KEY, None)


@pytest.fixture
async def staffing_head(session, seeded_world):
    w = seeded_world
    u = User(
        org_id=w.org_a.id,
        email=f"head-{uuid.uuid4().hex[:6]}@example.com",
        first_name="Head",
        last_name="Test",
        role=UserRole.STAFFING_HEAD,
        region_id=w.region_a1.id,
        division="staffing",
        approval_status="approved",
    )
    session.add(u)
    await session.flush()
    return u


def _mapping(csv_text: str) -> dict[str, str]:
    """What the mapping screen sends: the SUGGESTED mapping for these headers.
    Built from `suggest_mapping` rather than typed, so the human-readable
    headers ("MSA signed", "Agreement Ends") are proven to map on their own."""
    headers = csv_text.splitlines()[0].split(",")
    mapping = {s.header: s.field for s in suggest_mapping(headers, "account") if s.field}
    assert set(mapping) == set(headers), f"unmapped: {set(headers) - set(mapping)}"
    return mapping


async def _import(session, actor, csv_text: str):
    svc = BulkImportService(session, actor)
    job = await svc.upload_csv(
        entity_type="account",
        file_bytes=csv_text.encode("utf-8"),
        file_name="accounts.csv",
        column_mapping=_mapping(csv_text),
    )
    await svc.bulk_review(job.id, accept_all_pending=True, accept_duplicates=False)
    counts = await svc.commit_job(job.id)
    rows = (
        (await session.execute(select(BulkImportRow).where(BulkImportRow.job_id == job.id)))
        .scalars()
        .all()
    )
    return counts, [r.validation_error for r in rows if r.status == "failed"]


async def _newest(session, name: str) -> Account:
    return (
        (
            await session.execute(
                select(Account)
                .where(Account.name == name)
                .order_by(Account.created_at.desc())
                .limit(1)
            )
        )
        .scalars()
        .one()
    )


HEADER = "Account Name,Region,Agreement,MSA signed,MSA ends"


@pytest.mark.asyncio
async def test_a_staffing_import_stores_the_agreement_and_both_dates(
    session, seeded_world, staffing_head, pinned,
) -> None:
    pinned("staffing")
    name = f"Crestline {uuid.uuid4().hex[:6]}"
    region = seeded_world.region_a1.name
    counts, errors = await _import(
        session, _actor(staffing_head),
        f"{HEADER}\n{name},{region},MSA in place,2025-01-15,2027-01-14\n",
    )
    assert counts["committed"] == 1, errors

    acct = await _newest(session, name)
    assert acct.division == "staffing"
    assert acct.agreement_status == "msa_active"
    assert acct.agreement_date.isoformat() == "2025-01-15"
    assert acct.agreement_end_date.isoformat() == "2027-01-14"


@pytest.mark.asyncio
async def test_the_staffing_export_headers_import_back(
    session, seeded_world, staffing_head, pinned,
) -> None:
    # The Staffing accounts export writes "Agreement" / "Agreement Ends" with
    # the stored code. That file must import without re-mapping or re-typing.
    pinned("staffing")
    name = f"Roundtrip {uuid.uuid4().hex[:6]}"
    region = seeded_world.region_a1.name
    counts, errors = await _import(
        session, _actor(staffing_head),
        f"Account Name,Region,Agreement,Agreement Ends\n{name},{region},personal_connect,\n",
    )
    assert counts["committed"] == 1, errors
    assert (await _newest(session, name)).agreement_status == "personal_connect"


@pytest.mark.asyncio
async def test_a_services_import_with_blank_agreement_columns_still_imports(
    session, seeded_world, pinned,
) -> None:
    pinned("services")
    name = f"Control {uuid.uuid4().hex[:6]}"
    region = seeded_world.region_a1.name
    admin = seeded_world.user_exec_a
    actor = ActorContext(
        org_id=admin.org_id, user_id=admin.id, role="org_admin",
        region_id=admin.region_id, is_restricted_partner=False,
    )
    counts, errors = await _import(session, actor, f"{HEADER}\n{name},{region},,,\n")
    assert counts["committed"] == 1, errors
    assert (await _newest(session, name)).agreement_status is None


@pytest.mark.asyncio
async def test_a_services_import_carrying_an_agreement_is_refused_and_the_preview_said_so(
    session, seeded_world, pinned,
) -> None:
    pinned("services")
    name = f"Refused {uuid.uuid4().hex[:6]}"
    region = seeded_world.region_a1.name
    admin = seeded_world.user_exec_a
    actor = ActorContext(
        org_id=admin.org_id, user_id=admin.id, role="org_admin",
        region_id=admin.region_id, is_restricted_partner=False,
    )
    body = f"{HEADER}\n{name},{region},MSA in place,,\n"

    preview = await BulkImportService(session, actor).analyze_file(
        entity_type="account", file_bytes=body.encode("utf-8"), file_name="accounts.csv",
        column_mapping=_mapping(body),
    )
    assert preview["importable_rows"] == 0
    assert [i["code"] for i in preview["row_issues"]] == ["bad_agreement"]

    counts, errors = await _import(session, actor, body)
    assert counts["committed"] == 0
    assert len(errors) == 1 and "Staffing accounts only" in errors[0]
    assert not (
        await session.execute(select(Account.id).where(Account.name == name))
    ).first()
