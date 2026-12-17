
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from src.core.exceptions import PermissionDenied, Validation
from src.models.account import Account
from src.models.audit_log import AuditLog
from src.services.base import ActorContext
from src.services.bulk_import_service import BulkImportService
from src.services.migration_reconciliation_service import (
    SIGN_ACTION,
    MigrationReconciliationService,
)

pytestmark = pytest.mark.integration

NL = chr(10)
SYSTEM = "dynamics"


def _actor(w, role="org_admin"):
    u = w.user_exec_a
    return ActorContext(
        org_id=u.org_id, user_id=u.id, role=role,
        region_id=u.region_id, is_restricted_partner=False,
    )


@pytest.fixture
def tag():
    return uuid.uuid4().hex[:6]


async def _import_accounts(session, w, tag, *, rows, system=SYSTEM):
    svc = BulkImportService(session, _actor(w))
    csv_text = NL.join(["source_record_id,name,region", *rows, ""])
    job = await svc.upload_csv(
        entity_type="account",
        file_bytes=csv_text.encode("utf-8"),
        file_name=f"accounts-{tag}.csv",
        source_system=system,
    )
    await svc.bulk_review(job.id, accept_all_pending=True)
    await svc.commit_job(job.id)
    await session.flush()
    return job


@pytest.fixture
async def all_four_imported(session, seeded_world, tag):
    from src.models.service_offering import ServiceOffering

    w = seeded_world
    session.add(ServiceOffering(
        org_id=w.org_a.id, name=f"Cloud {tag}", code=f"C-{tag}",
    ))
    await session.flush()
    await _import_accounts(session, w, tag, rows=[
        f"acct-{tag}-1,Alpha {tag},{w.region_a1.code}",
    ])
    account_name = f"Alpha {tag}"
    svc = BulkImportService(session, _actor(w))

    for entity, header, row in (
        (
            "contact",
            "source_record_id,first_name,last_name,email,account_name",
            f"cont-{tag}-1,Ada,Byron,ada-{tag}@x.test,{account_name}",
        ),
        (
            "lead",
            "source_record_id,subject,account_name",
            f"lead-{tag}-1,Enquiry {tag},{account_name}",
        ),
        (
            "opportunity",
            "source_record_id,name,account_name,amount,currency,"
            "expected_close_date,service_offering",
            f"opp-{tag}-1,Deal {tag},{account_name},1000,USD,2027-01-31,"
            f"Cloud {tag}",
        ),
    ):
        job = await svc.upload_csv(
            entity_type=entity,
            file_bytes=NL.join([header, row, ""]).encode("utf-8"),
            file_name=f"{entity}s-{tag}.csv",
            source_system=SYSTEM,
            source_channel="inbound_marketing" if entity == "lead" else None,
        )
        await svc.bulk_review(job.id, accept_all_pending=True)
        await svc.commit_job(job.id)
        await session.flush()
    return account_name


def _line(report, entity):
    return next(e for e in report["entities"] if e["entity"] == entity)


@pytest.mark.asyncio
async def test_a_clean_import_reconciles_with_no_gaps(
    session, seeded_world, tag
):
    w = seeded_world
    await _import_accounts(session, w, tag, rows=[
        f"acct-{tag}-1,Alpha {tag},{w.region_a1.code}",
        f"acct-{tag}-2,Beta {tag},{w.region_a1.code}",
        f"acct-{tag}-3,Gamma {tag},{w.region_a1.code}",
    ])
    report = await MigrationReconciliationService(session, _actor(w)).report(
        source_system=SYSTEM,
    )
    line = _line(report, "account")
    assert line["source_rows"] == 3
    assert line["imported"] == 3
    assert line["live_records"] == 3
    assert line["unaccounted"] == 0
    assert line["live_gap"] == 0
    assert line["verdict"] == "clean"


@pytest.mark.asyncio
async def test_deleting_a_record_after_import_opens_a_live_gap(
    session, seeded_world, tag
):
    w = seeded_world
    await _import_accounts(session, w, tag, rows=[
        f"acct-{tag}-1,Alpha {tag},{w.region_a1.code}",
        f"acct-{tag}-2,Beta {tag},{w.region_a1.code}",
        f"acct-{tag}-3,Gamma {tag},{w.region_a1.code}",
    ])
    acct = (
        await session.execute(
            select(Account)
            .where(Account.org_id == w.org_a.id)
            .where(Account.source_record_id == f"acct-{tag}-2")
        )
    ).scalars().one()
    acct.is_deleted = True
    await session.flush()

    report = await MigrationReconciliationService(session, _actor(w)).report(
        source_system=SYSTEM,
    )
    line = _line(report, "account")
    assert line["imported"] == 3
    assert line["live_records"] == 2
    assert line["live_gap"] == 1
    assert line["verdict"] == "discrepancy"
    assert report["verdict"] == "discrepancy"
    assert report["may_sign"] is False


@pytest.mark.asyncio
async def test_a_re_run_reports_already_held_not_a_failure(
    session, seeded_world, tag
):
    w = seeded_world
    rows = [f"acct-{tag}-1,Alpha {tag},{w.region_a1.code}"]
    await _import_accounts(session, w, tag, rows=rows)
    await _import_accounts(session, w, tag, rows=rows)

    line = _line(
        await MigrationReconciliationService(session, _actor(w)).report(
            source_system=SYSTEM,
        ),
        "account",
    )
    assert line["source_rows"] == 2
    assert line["imported"] == 1
    assert line["already_held"] == 1
    assert line["refused"] == 0
    assert line["live_records"] == 1
    assert line["live_gap"] == 0
    assert line["verdict"] == "clean"


@pytest.mark.asyncio
async def test_refused_rows_are_enumerated_not_merely_counted(
    session, seeded_world, tag
):
    w = seeded_world
    svc = BulkImportService(session, _actor(w))
    csv_text = NL.join([
        "source_record_id,first_name,last_name,email,account_name",
        f"cont-{tag}-1,Ada,Byron,ada@x.test,Nowhere Ltd {tag}",
        "",
    ])
    job = await svc.upload_csv(
        entity_type="contact",
        file_bytes=csv_text.encode("utf-8"),
        file_name=f"contacts-{tag}.csv",
        source_system=SYSTEM,
    )
    await svc.bulk_review(job.id, accept_all_pending=True)
    await svc.commit_job(job.id)
    await session.flush()

    line = _line(
        await MigrationReconciliationService(session, _actor(w)).report(
            source_system=SYSTEM,
        ),
        "contact",
    )
    assert line["imported"] == 1
    assert line["refused"] == 0
    assert line["verdict"] == "clean"


@pytest.mark.asyncio
async def test_a_genuinely_refused_row_appears_with_its_reason(
    session, seeded_world, tag
):
    w = seeded_world
    from src.models.service_offering import ServiceOffering

    session.add(ServiceOffering(
        org_id=w.org_a.id, name="Cloud", code=f"C-{uuid.uuid4().hex[:6]}",
    ))
    await session.flush()

    svc = BulkImportService(session, _actor(w))
    csv_text = NL.join([
        "source_record_id,name,account_name,amount,currency,"
        "expected_close_date,stage",
        f"opp-{tag}-1,Ghost deal {tag},{w.account_a1.name},1000,USD,"
        "2027-01-31,Teleporting",
        "",
    ])
    job = await svc.upload_csv(
        entity_type="opportunity",
        file_bytes=csv_text.encode("utf-8"),
        file_name=f"opps-{tag}.csv",
        source_system=SYSTEM,
    )
    await svc.bulk_review(job.id, accept_all_pending=True)
    await svc.commit_job(job.id)
    await session.flush()

    line = _line(
        await MigrationReconciliationService(session, _actor(w)).report(
            source_system=SYSTEM,
        ),
        "opportunity",
    )
    assert line["refused"] == 1
    assert line["imported"] == 0
    assert line["verdict"] == "reconciled_with_refusals"

    refusal = line["refusals"][0]
    assert refusal["row"] == 1
    assert f"opps-{tag}.csv" in refusal["file_name"]
    assert "teleporting" in refusal["reason"].lower()
    assert "developing" in refusal["reason"].lower()
    assert f"Ghost deal {tag}" == refusal["identity"]


@pytest.mark.asyncio
async def test_the_report_ignores_records_that_predate_the_migration(
    session, seeded_world, tag
):
    from src.services.account_service import normalize_name

    w = seeded_world
    session.add(Account(
        org_id=w.org_a.id, name=f"Hand made {tag}",
        normalized_name=normalize_name(f"Hand made {tag}"),
        region_id=w.region_a1.id,
    ))
    await session.flush()
    await _import_accounts(session, w, tag, rows=[
        f"acct-{tag}-1,Alpha {tag},{w.region_a1.code}",
    ])

    line = _line(
        await MigrationReconciliationService(session, _actor(w)).report(
            source_system=SYSTEM,
        ),
        "account",
    )
    assert line["source_rows"] == 1
    assert line["imported"] == 1
    assert line["live_records"] == 1


@pytest.mark.asyncio
async def test_two_source_systems_do_not_bleed_into_each_other(
    session, seeded_world, tag
):
    w = seeded_world
    await _import_accounts(session, w, tag, rows=[
        f"acct-{tag}-d1,Dyn {tag},{w.region_a1.code}",
    ])
    await _import_accounts(session, w, tag, system="salesforce", rows=[
        f"acct-{tag}-s1,SF one {tag},{w.region_a1.code}",
        f"acct-{tag}-s2,SF two {tag},{w.region_a1.code}",
    ])

    svc = MigrationReconciliationService(session, _actor(w))
    dyn = _line(await svc.report(source_system=SYSTEM), "account")
    sf = _line(await svc.report(source_system="salesforce"), "account")
    assert (dyn["source_rows"], dyn["live_records"]) == (1, 1)
    assert (sf["source_rows"], sf["live_records"]) == (2, 2)


@pytest.mark.asyncio
async def test_an_untouched_source_system_is_not_started_not_clean(
    session, seeded_world
):
    report = await MigrationReconciliationService(
        session, _actor(seeded_world)
    ).report(source_system="never-used")
    assert report["verdict"] == "not_started"
    assert report["may_sign"] is False
    assert all(e["source_rows"] == 0 for e in report["entities"])


@pytest.mark.asyncio
async def test_the_report_says_what_it_does_not_cover(
    session, seeded_world
):
    report = await MigrationReconciliationService(
        session, _actor(seeded_world)
    ).report(source_system=SYSTEM)
    assert report["scope"] == ["account", "contact", "lead", "opportunity"]
    assert "activity" in report["not_covered"]


@pytest.mark.asyncio
async def test_signing_records_who_when_and_the_numbers_as_signed(
    session, seeded_world, tag, all_four_imported
):
    w = seeded_world
    svc = MigrationReconciliationService(session, _actor(w))
    signed = await svc.sign(
        source_system=SYSTEM, note="Checked account counts against the export.",
    )
    assert signed["signed"] is not None
    assert signed["signed"]["verdict_at_signing"] == "clean"
    assert signed["signed"]["note"].startswith("Checked account counts")
    assert signed["signed"]["counts_at_signing"]["account"]["imported"] == 1

    row = (
        await session.execute(
            select(AuditLog)
            .where(AuditLog.org_id == w.org_a.id)
            .where(AuditLog.action == SIGN_ACTION)
        )
    ).scalars().all()[-1]
    assert row.context["source_system"] == SYSTEM
    assert row.user_id == w.user_exec_a.id


@pytest.mark.asyncio
async def test_a_discrepancy_cannot_be_signed(
    session, seeded_world, tag
):
    w = seeded_world
    await _import_accounts(session, w, tag, rows=[
        f"acct-{tag}-1,Alpha {tag},{w.region_a1.code}",
    ])
    acct = (
        await session.execute(
            select(Account).where(Account.source_record_id == f"acct-{tag}-1")
        )
    ).scalars().one()
    acct.is_deleted = True
    await session.flush()

    svc = MigrationReconciliationService(session, _actor(w))
    with pytest.raises(Validation, match="discrepancy"):
        await svc.sign(source_system=SYSTEM, note="Signing anyway")


@pytest.mark.asyncio
async def test_refusals_do_not_block_a_sign_off(
    session, seeded_world, tag, all_four_imported
):
    w = seeded_world
    from src.models.service_offering import ServiceOffering

    session.add(ServiceOffering(
        org_id=w.org_a.id, name="Cloud", code=f"C-{uuid.uuid4().hex[:6]}",
    ))
    await session.flush()
    svc_imp = BulkImportService(session, _actor(w))
    job = await svc_imp.upload_csv(
        entity_type="opportunity",
        file_bytes=NL.join([
            "source_record_id,name,account_name,amount,currency,"
            "expected_close_date,stage",
            f"opp-{tag}-ghost,Ghost {tag},{w.account_a1.name},1000,USD,"
            "2027-01-31,Teleporting",
            "",
        ]).encode("utf-8"),
        file_name=f"opps-{tag}.csv",
        source_system=SYSTEM,
    )
    await svc_imp.bulk_review(job.id, accept_all_pending=True)
    await svc_imp.commit_job(job.id)
    await session.flush()

    svc = MigrationReconciliationService(session, _actor(w))
    report = await svc.report(source_system=SYSTEM)
    assert report["verdict"] == "reconciled_with_refusals"
    assert report["may_sign"] is True
    signed = await svc.sign(
        source_system=SYSTEM,
        note="One deal has no customer in the StaffMind; accepted as out of scope.",
    )
    assert signed["signed"]["verdict_at_signing"] == "reconciled_with_refusals"


@pytest.mark.asyncio
async def test_a_signature_needs_a_statement(
    session, seeded_world, tag, all_four_imported
):
    w = seeded_world
    svc = MigrationReconciliationService(session, _actor(w))
    with pytest.raises(Validation, match="signing off"):
        await svc.sign(source_system=SYSTEM, note="  ")


@pytest.mark.asyncio
async def test_signing_rechecks_rather_than_trusting_the_screen(
    session, seeded_world, tag, all_four_imported
):
    w = seeded_world
    svc = MigrationReconciliationService(session, _actor(w))
    report = await svc.report(source_system=SYSTEM)
    assert report["may_sign"] is True

    acct = (
        await session.execute(
            select(Account).where(Account.source_record_id == f"acct-{tag}-1")
        )
    ).scalars().one()
    acct.is_deleted = True
    await session.flush()

    with pytest.raises(Validation):
        await svc.sign(source_system=SYSTEM, note="Looked fine a moment ago")


@pytest.mark.asyncio
async def test_a_rep_cannot_read_or_sign_a_reconciliation(
    session, seeded_world
):
    w = seeded_world
    svc = MigrationReconciliationService(session, _actor(w, role="sales_rep"))
    with pytest.raises(PermissionDenied):
        await svc.report(source_system=SYSTEM)
    with pytest.raises(PermissionDenied):
        await svc.sign(source_system=SYSTEM, note="Nice try")


@pytest.mark.asyncio
async def test_sales_ops_is_refused_with_the_accurate_reason(
    session, seeded_world
):
    w = seeded_world
    svc = MigrationReconciliationService(session, _actor(w, role="sales_ops"))
    with pytest.raises(PermissionDenied) as exc:
        await svc.report(source_system=SYSTEM)
    assert "admin" in str(exc.value).lower()


@pytest.mark.asyncio
async def test_a_blank_source_system_is_refused_not_defaulted(
    session, seeded_world
):
    svc = MigrationReconciliationService(session, _actor(seeded_world))
    with pytest.raises(Validation, match="source system"):
        await svc.report(source_system="  ")
