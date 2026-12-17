
from __future__ import annotations

import csv
import io
import uuid
from decimal import Decimal

import pytest

from src.core.exceptions import Validation
from src.models.audit_log import AuditLog
from src.models.opportunity import OppStage
from src.models.service_offering import ServiceOffering
from src.routers import exports as exports_router
from src.services.opportunity_service import OpportunityService

pytestmark = pytest.mark.integration


async def _body(response) -> bytes:
    return b"".join(
        [c if isinstance(c, bytes) else c.encode() async for c in response.body_iterator]
    )


async def _read_csv(response) -> tuple[list[dict[str, str]], list[str]]:
    text = (await _body(response)).decode("utf-8")
    reader = csv.DictReader(io.StringIO(text))
    rows = list(reader)
    return rows, list(reader.fieldnames or [])


async def _audit_rows(session, org_id) -> list[AuditLog]:
    from sqlalchemy import select

    res = await session.execute(
        select(AuditLog)
        .where(AuditLog.org_id == org_id)
        .where(AuditLog.action == "export.generated")
    )
    return list(res.scalars())


@pytest.fixture
async def exec_actor(seeded_world, actor_for):
    return actor_for(seeded_world.user_exec_a)


@pytest.fixture
async def opps(session, seeded_world, actor_for):
    w = seeded_world
    off = ServiceOffering(
        org_id=w.org_a.id, name="Export Offering", code=f"EXP-{uuid.uuid4().hex[:6]}"
    )
    session.add(off)
    await session.flush()

    svc = OpportunityService(session, actor_for(w.user_exec_a))
    made = []
    for i, (acct, region, promise) in enumerate(
        [
            (w.account_a1, w.region_a1, False),
            (w.account_a1, w.region_a1, True),
            (w.account_a1, w.region_a1, False),
            (w.account_a2, w.region_a2, False),
        ]
    ):
        o = await svc.create(
            name=f"Export deal {i}",
            account_id=acct.id,
            service_offering_id=off.id,
            region_id=region.id,
            has_promise=promise,
            tcv_amount=Decimal("1000"),
            tcv_currency="USD",
        )
        made.append(o)
    await session.flush()
    return made


@pytest.mark.asyncio
async def test_export_returns_exactly_what_the_filtered_list_returns(
    session, seeded_world, exec_actor, opps
):
    from src.routers.opportunities import list_opportunities

    listed = await list_opportunities(
        exec_actor, session, page=1, page_size=200,
        stage=OppStage.QUALIFYING.value, open_only=True,
    )
    resp = await exports_router.export_opportunities(
        exec_actor, session, fmt="csv",
        stage=OppStage.QUALIFYING.value, open_only=True,
    )
    rows, _ = await _read_csv(resp)
    assert len(rows) == listed.total
    assert {r["Opportunity"] for r in rows} == {i.name for i in listed.items}


@pytest.mark.asyncio
async def test_a_narrower_filter_exports_fewer_rows(
    session, seeded_world, exec_actor, opps
):
    everything = await exports_router.export_opportunities(
        exec_actor, session, fmt="csv"
    )
    all_rows, _ = await _read_csv(everything)

    narrowed = await exports_router.export_opportunities(
        exec_actor, session, fmt="csv", account_id=str(seeded_world.account_a2.id)
    )
    few_rows, _ = await _read_csv(narrowed)

    assert len(few_rows) < len(all_rows)
    assert len(few_rows) == 1


@pytest.mark.asyncio
async def test_region_scoped_actor_exports_only_their_region(
    session, seeded_world, actor_for, opps
):
    scoped = actor_for(seeded_world.user_pre_sales_a1)
    resp = await exports_router.export_opportunities(scoped, session, fmt="csv")
    rows, _ = await _read_csv(resp)
    assert all(r["Account"] != "A2 Inc" for r in rows)


@pytest.mark.asyncio
async def test_restricted_partner_exports_only_allow_listed_accounts(
    session, seeded_world, actor_for, opps
):
    rp = actor_for(seeded_world.user_rp)
    resp = await exports_router.export_accounts(rp, session, fmt="csv")
    rows, _ = await _read_csv(resp)
    assert {r["Account"] for r in rows} <= {"A1 Inc"}


@pytest.mark.asyncio
async def test_cross_org_rows_never_appear(session, seeded_world, exec_actor, opps):
    resp = await exports_router.export_accounts(exec_actor, session, fmt="csv")
    rows, _ = await _read_csv(resp)
    assert all(r["Account"] != "B1 Inc" for r in rows)


@pytest.mark.asyncio
async def test_requested_columns_are_the_columns_written(
    session, seeded_world, exec_actor
):
    resp = await exports_router.export_accounts(
        exec_actor, session, fmt="csv", columns="name,account_status"
    )
    rows, headers = await _read_csv(resp)
    assert headers == ["Account", "Status"]


@pytest.mark.asyncio
async def test_a_stale_column_name_does_not_break_the_export(
    session, seeded_world, exec_actor
):
    resp = await exports_router.export_accounts(
        exec_actor, session, fmt="csv", columns="name,field_removed_last_release"
    )
    _, headers = await _read_csv(resp)
    assert headers == ["Account"]


@pytest.mark.asyncio
async def test_every_export_writes_an_audit_row(
    session, seeded_world, exec_actor, opps
):
    before = len(await _audit_rows(session, seeded_world.org_a.id))
    await exports_router.export_contacts(exec_actor, session, fmt="csv")
    after = await _audit_rows(session, seeded_world.org_a.id)
    assert len(after) == before + 1

    row = after[-1]
    assert row.entity_type == "export"
    assert row.user_id == exec_actor.user_id
    assert row.context["dataset"] == "contacts"
    assert row.context["format"] == "csv"
    assert "row_count" in row.context


@pytest.mark.asyncio
async def test_the_audit_row_records_the_filters_in_force(
    session, seeded_world, exec_actor, opps
):
    await exports_router.export_opportunities(
        exec_actor, session, fmt="csv", stage=OppStage.QUALIFYING.value, open_only=True
    )
    row = (await _audit_rows(session, seeded_world.org_a.id))[-1]
    assert row.context["filters"]["stage"] == "qualifying"
    assert row.context["filters"]["open_only"] == "True"


@pytest.mark.asyncio
async def test_audit_context_is_json_serializable(
    session, seeded_world, exec_actor
):
    import json

    await exports_router.export_opportunities(
        exec_actor,
        session,
        fmt="csv",
        account_id=str(seeded_world.account_a1.id),
        has_promise=True,
    )
    row = (await _audit_rows(session, seeded_world.org_a.id))[-1]
    json.dumps(row.context)


@pytest.mark.asyncio
async def test_an_oversized_export_is_refused_not_truncated(
    session, seeded_world, exec_actor, opps, monkeypatch
):
    monkeypatch.setattr(exports_router, "MAX_EXPORT_ROWS", 1)
    with pytest.raises(Validation) as err:
        await exports_router.export_opportunities(exec_actor, session, fmt="csv")
    assert "narrow the filter" in str(err.value).lower()


@pytest.mark.asyncio
async def test_a_refused_export_writes_no_audit_row(
    session, seeded_world, exec_actor, opps, monkeypatch
):
    monkeypatch.setattr(exports_router, "MAX_EXPORT_ROWS", 1)
    before = len(await _audit_rows(session, seeded_world.org_a.id))
    with pytest.raises(Validation):
        await exports_router.export_opportunities(exec_actor, session, fmt="csv")
    assert len(await _audit_rows(session, seeded_world.org_a.id)) == before


@pytest.mark.asyncio
async def test_xlsx_renders_a_real_workbook(session, seeded_world, exec_actor, opps):
    from openpyxl import load_workbook

    resp = await exports_router.export_opportunities(
        exec_actor, session, fmt="xlsx"
    )
    wb = load_workbook(io.BytesIO(await _body(resp)))
    ws = wb.active
    assert ws.title == "opportunities"
    assert ws.cell(row=1, column=1).value == "Opp ID"
    assert ws.cell(row=2, column=1).value


@pytest.mark.asyncio
async def test_csv_starts_at_the_header_row(session, seeded_world, exec_actor, opps):
    resp = await exports_router.export_accounts(
        exec_actor, session, fmt="csv", columns="name,account_status"
    )
    text = (await _body(resp)).decode("utf-8")
    assert text.splitlines()[0] == "Account,Status"
    assert not text.startswith("#")
    assert "Generated by StaffMind" not in text
    assert "dataset=" not in text


@pytest.mark.asyncio
async def test_xlsx_keeps_provenance_in_document_properties(
    session, seeded_world, exec_actor, opps
):
    from openpyxl import load_workbook

    resp = await exports_router.export_opportunities(exec_actor, session, fmt="xlsx")
    wb = load_workbook(io.BytesIO(await _body(resp)))
    assert "Generated by StaffMind" in (wb.properties.description or "")
    assert wb.properties.creator == "StaffMind"


@pytest.mark.asyncio
async def test_xlsx_header_is_frozen_and_filterable(
    session, seeded_world, exec_actor, opps
):
    from openpyxl import load_workbook

    resp = await exports_router.export_opportunities(exec_actor, session, fmt="xlsx")
    ws = load_workbook(io.BytesIO(await _body(resp))).active
    assert ws.freeze_panes == "A2"
    assert ws.auto_filter.ref and ws.auto_filter.ref.startswith("A1:")


@pytest.mark.asyncio
async def test_an_unknown_format_is_rejected(session, seeded_world, exec_actor):
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as err:
        await exports_router.export_accounts(exec_actor, session, fmt="exe")
    assert err.value.status_code == 400


@pytest.mark.asyncio
async def test_enum_columns_export_their_value_not_the_repr(
    session, seeded_world, exec_actor, opps
):
    resp = await exports_router.export_opportunities(
        exec_actor, session, fmt="csv", columns="stage"
    )
    rows, _ = await _read_csv(resp)
    assert rows and all("OppStage." not in r["Stage"] for r in rows)


@pytest.mark.asyncio
async def test_revenue_attainment_export_is_leadership_gated(
    session, seeded_world, actor_for
):
    from src.core.exceptions import PermissionDenied

    rep = actor_for(seeded_world.user_rep_a1)
    with pytest.raises(PermissionDenied):
        await exports_router.export_revenue_attainment(rep, session, fmt="csv")


@pytest.mark.asyncio
async def test_revenue_attainment_export_renders_for_leadership(
    session, seeded_world, exec_actor, opps
):
    resp = await exports_router.export_revenue_attainment(
        exec_actor, session, fmt="csv", group_by="region"
    )
    _, headers = await _read_csv(resp)
    assert "Attainment %" in headers
    assert "Target" in headers


@pytest.mark.asyncio
async def test_revenue_attainment_rejects_an_unknown_axis(
    session, seeded_world, exec_actor
):
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as err:
        await exports_router.export_revenue_attainment(
            exec_actor, session, fmt="csv", group_by="by_astrology"
        )
    assert err.value.status_code == 400


@pytest.mark.asyncio
async def test_attainment_audit_carries_the_cockpit_honesty_flags(
    session, seeded_world, exec_actor, opps
):
    await exports_router.export_revenue_attainment(
        exec_actor, session, fmt="csv", group_by="salesperson"
    )
    row = (await _audit_rows(session, seeded_world.org_a.id))[-1]
    assert row.context["dataset"] == "revenue_attainment"
    assert "fx_indicative" in row.context["filters"]


def test_entity_routes_are_declared_before_the_report_catch_all():
    paths = [r.path for r in exports_router.router.routes]
    catch_all = paths.index("/api/v1/exports/{report_name}.{fmt}")
    for entity in ("accounts", "contacts", "leads", "opportunities"):
        assert paths.index(f"/api/v1/exports/{entity}.{{fmt}}") < catch_all


def test_export_routes_are_rate_limited():
    deps = exports_router.router.dependencies
    assert deps, "exports router lost its rate-limit dependency"


@pytest.fixture
async def amount_opps(session, seeded_world, actor_for):
    w = seeded_world
    off = ServiceOffering(
        org_id=w.org_a.id, name="Amt Offering", code=f"AMT-{uuid.uuid4().hex[:6]}"
    )
    session.add(off)
    await session.flush()
    svc = OpportunityService(session, actor_for(w.user_exec_a))
    made = []
    for tcv in ("100000", "200000", "300000"):
        made.append(await svc.create(
            name=f"Amt deal {tcv}",
            account_id=w.account_a1.id, service_offering_id=off.id,
            region_id=w.region_a1.id,
            tcv_amount=Decimal(tcv), tcv_currency="USD",
        ))
    await session.flush()
    return made


@pytest.mark.asyncio
async def test_an_amount_filter_exports_exactly_the_filtered_list(
    session, seeded_world, exec_actor, amount_opps
):
    from src.routers.opportunities import list_opportunities

    listed = await list_opportunities(
        exec_actor, session, page=1, page_size=200, tcv_min=Decimal("200000")
    )
    resp = await exports_router.export_opportunities(
        exec_actor, session, fmt="csv", tcv_min=Decimal("200000")
    )
    rows, _ = await _read_csv(resp)
    names = {r["Opportunity"] for r in rows}
    assert len(rows) == listed.total
    assert names == {i.name for i in listed.items}

    assert "Amt deal 100000" not in names
    assert "Amt deal 200000" in names


@pytest.mark.asyncio
async def test_a_leads_amount_filter_exports_what_the_leads_list_returns(
    session, seeded_world, exec_actor
):
    from src.models.lead import SourceChannel
    from src.models.lead_source import LeadSource
    from src.routers.leads import list_leads
    from src.services.lead_service import LeadService

    w = seeded_world
    channel = SourceChannel.INBOUND_MARKETING.value
    session.add(LeadSource(org_id=w.org_a.id, code=channel, label="Inbound"))
    await session.flush()
    svc = LeadService(session, exec_actor)
    for val in ("100000", "200000", "300000"):
        await svc.create(
            subject=f"Amt lead {val}", source_channel=channel,
            region_id=w.region_a1.id, account_id=w.account_a1.id,
            estimated_value=Decimal(val), currency="USD",
        )
    await session.flush()

    listed = await list_leads(
        exec_actor, session, page=1, page_size=200, value_min=Decimal("200000")
    )
    resp = await exports_router.export_leads(
        exec_actor, session, fmt="csv", value_min=Decimal("200000")
    )
    rows, _ = await _read_csv(resp)
    assert len(rows) == listed.total
    assert len(rows) >= 2


@pytest.mark.asyncio
async def test_an_accounts_revenue_filter_exports_what_the_accounts_list_returns(
    session, seeded_world, exec_actor
):
    from src.routers.accounts import list_accounts
    from src.schemas.account import AccountCreate
    from src.services.account_service import AccountService

    w = seeded_world
    svc = AccountService(session, exec_actor)
    tag = uuid.uuid4().hex[:6]
    for rev in ("100000", "200000", "300000"):
        await svc.create(AccountCreate(
            name=f"Amt acct {tag} {rev}", region_id=w.region_a1.id,
            public_revenue_usd=Decimal(rev),
        ))
    await session.flush()

    listed = await list_accounts(
        exec_actor, session, page=1, page_size=200, revenue_min=Decimal("200000")
    )
    resp = await exports_router.export_accounts(
        exec_actor, session, fmt="csv", revenue_min=Decimal("200000")
    )
    rows, _ = await _read_csv(resp)
    assert len(rows) == listed.total
    assert len(rows) >= 2


@pytest.mark.asyncio
async def test_the_revenue_number_is_exportable_not_only_its_band(
    session, seeded_world, exec_actor
):
    from src.schemas.account import AccountCreate
    from src.services.account_service import AccountService

    w = seeded_world
    tag = uuid.uuid4().hex[:6]
    await AccountService(session, exec_actor).create(AccountCreate(
        name=f"Rev col {tag}", region_id=w.region_a1.id,
        public_revenue_usd=Decimal("4200000"),
    ))
    await session.flush()

    resp = await exports_router.export_accounts(
        exec_actor, session, fmt="csv", columns="name,public_revenue_usd"
    )
    rows, headers = await _read_csv(resp)
    assert "Revenue (USD)" in headers
    mine = [r for r in rows if r["Account"] == f"Rev col {tag}"]
    assert len(mine) == 1
    assert "4200000" in mine[0]["Revenue (USD)"]


@pytest.mark.asyncio
async def test_the_close_date_window_now_narrows_the_export_too(
    session, seeded_world, exec_actor, actor_for
):
    from datetime import date

    from src.routers.opportunities import list_opportunities

    w = seeded_world
    off = ServiceOffering(
        org_id=w.org_a.id, name="Win Offering", code=f"WIN-{uuid.uuid4().hex[:6]}"
    )
    session.add(off)
    await session.flush()
    svc = OpportunityService(session, actor_for(w.user_exec_a))
    for name, close in (
        ("Drift early", date(2026, 1, 15)),
        ("Drift late", date(2026, 11, 15)),
    ):
        await svc.create(
            name=name, account_id=w.account_a1.id, service_offering_id=off.id,
            region_id=w.region_a1.id, expected_close_date=close,
            tcv_amount=Decimal("50000"), tcv_currency="USD",
        )
    await session.flush()

    window = {"close_date_from": date(2026, 11, 1), "close_date_to": date(2026, 12, 1)}
    listed = await list_opportunities(
        exec_actor, session, page=1, page_size=200, **window
    )
    resp = await exports_router.export_opportunities(
        exec_actor, session, fmt="csv", **window
    )
    rows, _ = await _read_csv(resp)
    names = {r["Opportunity"] for r in rows}
    assert len(rows) == listed.total
    assert "Drift late" in names
    assert "Drift early" not in names


@pytest.mark.asyncio
async def test_the_audit_row_records_the_amount_bounds_in_force(
    session, seeded_world, exec_actor, amount_opps
):
    await exports_router.export_opportunities(
        exec_actor, session, fmt="csv",
        tcv_min=Decimal("150000"), tcv_max=Decimal("250000"),
    )
    row = (await _audit_rows(session, seeded_world.org_a.id))[-1]
    assert row.context["filters"]["tcv_min"] == "150000"
    assert row.context["filters"]["tcv_max"] == "250000"
