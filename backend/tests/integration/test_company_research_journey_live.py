
from __future__ import annotations

import contextlib
import csv
import io
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select

from src.core import tenant_state
from src.core.security import encode_access_token
from src.models.action_intent import ActionIntent
from src.models.approval_request import ApprovalRequest
from src.models.audit_log import AuditLog
from src.models.research import ResearchCost, ResearchRun
from src.models.service_offering import ServiceOffering
from src.models.user import User, UserRole
from src.services import research_rules
from tests.integration.research_doubles import NORTHWIND, FakeSources, StubLLM, page

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("research_open_to_services")]

CARROW_SITE = "https://carrow.example"


class _World:

    def __init__(self) -> None:
        self.sources = FakeSources(
            NORTHWIND.pages, competitor_pages=NORTHWIND.competitor_pages
        )
        self.llm = StubLLM(NORTHWIND.payload)
        self.queued: list[tuple] = []


class _Unit:

    def __init__(self, session) -> None:
        self._session = session
        self._tx = None

    async def start(self) -> None:
        self._tx = await self._session.begin_nested()

    async def commit(self) -> None:
        await self._tx.commit()

    async def rollback(self) -> None:
        if self._tx.is_active:
            await self._tx.rollback()

    async def release(self) -> None:
        if self._tx.is_active:
            await self._tx.commit()

    def __getattr__(self, name):
        return getattr(self._session, name)


@pytest.fixture
def outside(monkeypatch, session) -> _World:
    from src.integrations import research_sources
    from src.jobs import tasks
    from src.services import llm_resolver

    world = _World()

    async def _sources(_session, _org_id):
        return world.sources

    async def _llm(*_a, **_k):
        return world.llm

    @contextlib.asynccontextmanager
    async def _task_session():
        unit = _Unit(session)
        await unit.start()
        try:
            yield unit
        finally:
            await unit.release()

    monkeypatch.setattr(research_sources, "live_sources_for_org", _sources)
    monkeypatch.setattr(llm_resolver, "resolve_llm_client", _llm)
    monkeypatch.setattr(tasks.research_run, "delay", lambda *a: world.queued.append(a))
    monkeypatch.setattr(tasks, "get_session_factory", lambda: _task_session)
    return world


class _People:
    def __init__(self, client, w, users) -> None:
        self.client = client
        self.w = w
        self.users = users

    def h(self, key: str) -> dict[str, str]:
        u = self.users[key]
        token, _ = encode_access_token(
            user_id=u.id, org_id=u.org_id, role=u.role.value,
            region_id=u.region_id, is_restricted_partner=u.is_restricted_partner,
        )
        return {"Authorization": f"Bearer {token}"}


@pytest_asyncio.fixture
async def app(session, seeded_world):
    from src.db.session import get_db_session
    from src.main import create_app

    w = seeded_world
    admin = User(
        org_id=w.org_a.id, email=f"admin-{uuid.uuid4().hex[:6]}@example.com",
        first_name="Admin", last_name="A", role=UserRole.ORG_ADMIN,
        region_id=w.region_a1.id,
    )
    manager = User(
        org_id=w.org_a.id, email=f"mgr-{uuid.uuid4().hex[:6]}@example.com",
        first_name="Manager", last_name="A", role=UserRole.SALES_MANAGER,
        region_id=w.region_a1.id,
    )
    session.add_all([admin, manager])
    await session.flush()
    tenant_state.clear_cache()

    application = create_app()

    async def _session_override():
        yield session

    application.dependency_overrides[get_db_session] = _session_override
    users = {
        "admin": admin, "manager": manager, "rep": w.user_rep_a1,
        "outsider": w.user_pre_sales_a2,
    }
    async with AsyncClient(
        transport=ASGITransport(app=application), base_url="http://test"
    ) as client:
        yield _People(client, w, users)
    application.dependency_overrides.clear()


def _ok(resp, status: int = 200):
    assert resp.status_code == status, f"{resp.request.method} {resp.request.url}: " \
        f"{resp.status_code} {resp.text[:600]}"
    return resp.json() if resp.content else None


async def _run_queued_research(session, world: _World) -> list[dict]:
    from src.jobs import tasks

    outs = []
    queued, world.queued = world.queued, []
    for org_id, subject_id, trigger, run_id in queued:
        outs.append(await tasks._research_run(
            uuid.UUID(org_id), uuid.UUID(subject_id), trigger, uuid.UUID(run_id)
        ))
    return outs


@pytest.mark.asyncio
async def test_company_research_end_to_end_over_http(
    app, outside, session, monkeypatch
):
    c, w = app.client, app.w
    rep, mgr, admin = app.h("rep"), app.h("manager"), app.h("admin")

    for path in (
        f"/api/v1/research/brief/accounts/{w.account_a1.id}",
        "/api/v1/research/following/items",
        "/api/v1/research/spend",
    ):
        r = await c.get(path, headers=mgr)
        assert r.status_code == 404, f"{path} answered {r.status_code} with research off"
    enrich = await c.post(
        "/api/v1/agents/enrich", headers=rep, json={"account_id": str(w.account_a1.id)}
    )
    assert enrich.status_code == 200, (
        f"the enrich flow does not work while research is off: {enrich.text}"
    )

    settings = _ok(await c.patch(
        "/api/v1/org/settings", headers=admin, json={"research_enabled": True}
    ))
    assert settings["research_enabled"] is True
    assert (await c.post(
        "/api/v1/agents/enrich", headers=rep, json={"account_id": str(w.account_a1.id)}
    )).status_code == 409

    account = _ok(await c.post("/api/v1/accounts", headers=rep, json={
        "name": NORTHWIND.name, "website": NORTHWIND.website,
        "region_id": str(w.region_a1.id),
    }), 201)
    account_id = account["id"]
    assert [q[2] for q in outside.queued] == ["added"], outside.queued
    [_, subject_id, _, run_id] = outside.queued[0]
    assert await _run_queued_research(session, outside) == [{"status": "done"}]
    run = await session.get(ResearchRun, uuid.UUID(run_id))
    await session.refresh(run)
    assert run.status == "done" and str(run.subject_id) == subject_id

    brief_url = f"/api/v1/research/brief/accounts/{account_id}"
    b = _ok(await c.get(brief_url, headers=rep))
    assert b["run"]["status"] == "done" and b["run"]["id"] == run_id
    assert len(b["at_a_glance"]) == 4
    figures = {f["field"]: f for f in b["key_figures"]}
    assert {"staff", "revenue"} <= set(figures)
    assert all(f["source"]["url"].startswith("https://") for f in figures.values())
    glance = _ok(await c.get(f"{brief_url}/glance", headers=rep))
    assert {f["field"] for f in glance["key_figures"]} == set(figures)
    rows = b["about_company"]["rows"]
    assert [r["label"] for r in rows] == [label for _, label in research_rules.ABOUT_COMPANY_ROWS]
    assert all("record_value" in r and "research" in r for r in rows)
    researched_rows = [r for r in rows if r["research"] is not None]
    assert {"staff", "revenue"} <= {r["field"] for r in researched_rows}
    for r in researched_rows:
        src = r["research"]["source"]
        assert src["url"].startswith("https://"), r
        assert src["published_at"], f"fact {r['field']} carries no date: {r}"
        assert r["research"]["run_id"] == run_id
    assert b["researched"]["spend"] is None
    mb = _ok(await c.get(brief_url, headers=mgr))
    assert mb["researched"]["spend"] is not None
    assert Decimal(str(mb["researched"]["spend"]["total"])) > 0

    staff = next(r for r in rows if r["field"] == "staff")
    assert staff["use_this"] is True and staff["record_value"] in (None, "")
    intents_before = await _count(session, ActionIntent, w.org_a.id)
    approvals_before = await _count(session, ApprovalRequest, w.org_a.id)
    used = _ok(await c.post(
        f"{brief_url}/use", headers=rep, json={"fact_id": staff["research"]["id"]}
    ))
    assert used["field"] == "staff"
    acct = _ok(await c.get(f"/api/v1/accounts/{account_id}", headers=rep))
    assert acct["employee_count"] == 1340
    [audit] = (await session.execute(
        select(AuditLog).where(
            AuditLog.org_id == w.org_a.id,
            AuditLog.action == "research.fact_used",
            AuditLog.entity_id == uuid.UUID(account_id),
        )
    )).scalars().all()
    assert audit.user_id == w.user_rep_a1.id
    assert await _count(session, ActionIntent, w.org_a.id) == intents_before
    assert await _count(session, ApprovalRequest, w.org_a.id) == approvals_before

    outside.llm = StubLLM({"summary_markdown": "Northwind Freight is weighing a sale."})
    summary = _ok(await c.get(f"{brief_url}/summary", headers=rep))
    assert summary["text"] == "Northwind Freight is weighing a sale."
    assert summary["decision_id"]

    followed = _ok(await c.post(
        "/api/v1/research/follow", headers=rep, json={"query": CARROW_SITE}
    ))
    assert followed["kind"] == "company" and followed["record"] is None
    assert followed["origin"] == "followed" and followed["watch"] is True
    companies = _ok(await c.get("/api/v1/research/following/companies", headers=rep))
    [listed] = [r for r in companies["rows"] if r["subject_id"] == followed["id"]]
    assert listed["in_staffmind"] == "followed_only" and listed["record_id"] is None
    outside.queued.clear()
    carrow = _ok(await c.post("/api/v1/accounts", headers=rep, json={
        "name": "Carrow Logistics", "website": "https://www.carrow.example/",
        "region_id": str(w.region_a1.id),
    }), 201)
    companies = _ok(await c.get("/api/v1/research/following/companies", headers=rep))
    carrow_rows = [
        r for r in companies["rows"]
        if r["subject_id"] == followed["id"] or r["record_id"] == carrow["id"]
    ]
    assert len(carrow_rows) == 1, companies
    assert carrow_rows[0]["subject_id"] == followed["id"]
    assert carrow_rows[0]["in_staffmind"] == "accounts"
    assert carrow_rows[0]["record_id"] == carrow["id"]
    assert outside.queued == []

    offering = ServiceOffering(
        org_id=w.org_a.id, name="Freight data", code=f"FRT-{uuid.uuid4().hex[:6]}"
    )
    session.add(offering)
    await session.flush()
    _ok(await c.post("/api/v1/opportunities", headers=rep, json={
        "name": "Northwind network data", "account_id": account_id,
        "service_offering_id": str(offering.id), "region_id": str(w.region_a1.id),
        "tcv_currency": "USD", "tcv_amount": "90000",
        "expected_close_date": (date.today() + timedelta(days=60)).isoformat(),
    }), 201)
    today = date.today()
    news_url = "https://freightnews.example/northwind-wins-nhs-supply-contract"
    news_text = "Northwind Freight has won a five-year NHS supply-chain contract."
    outside.sources = FakeSources(
        {}, competitor_pages={NORTHWIND.name: [page(
            news_url, "Northwind wins NHS contract", news_text, today,
            retrieved_at=datetime.now(UTC),
        )]},
    )
    outside.llm = StubLLM({"items": [{
        "headline": "Northwind wins an NHS supply contract",
        "summary": "Five years of supply-chain work for the NHS.",
        "kind": "contract", "tone": "good", "source_url": news_url,
        "quote": news_text, "published_at": today.isoformat(),
    }]})
    from src.jobs import tasks

    async def _our_org(_s):
        return [w.org_a.id]

    monkeypatch.setattr(tasks, "active_org_ids", _our_org)
    totals = await tasks._research_watch_all_orgs()
    assert totals["failed"] == 0 and totals["items"] >= 1, totals

    queue = _ok(await c.get("/api/v1/today", headers=rep))
    cards = [i for i in queue["primary"] + queue["more"] if i["type"] == "research_news"]
    [card] = [i for i in cards if "Northwind wins an NHS supply contract" in i["title"]]
    assert card["action"] == {
        "kind": "open_brief", "brief_kind": "accounts", "record_id": account_id,
    }
    assert news_url in card["evidence_refs"]

    r = await c.get("/api/v1/research/spend", headers=rep)
    assert r.status_code == 403, r.text
    spend = _ok(await c.get(
        "/api/v1/research/spend", headers=mgr, params={"cut": "service", "page_size": 50}
    ))
    ledger_total = (await session.execute(
        select(func.coalesce(func.sum(ResearchCost.amount_usd), 0)).where(
            ResearchCost.org_id == w.org_a.id,
            ResearchCost.occurred_at >= datetime.now(UTC) - timedelta(days=30),
        )
    )).scalar_one()
    assert ledger_total > 0
    assert spend["total"] == len(spend["rows"])
    assert sum(Decimal(str(row["total"])) for row in spend["rows"]) == Decimal(ledger_total)
    export = await c.get("/api/v1/exports/research-spend.csv", headers=mgr)
    assert export.status_code == 200, export.text
    first_row = next(csv.reader(io.StringIO(export.content.decode("utf-8-sig"))))
    assert first_row == ["Name", "In StaffMind", "By service", "Total (USD)"]

    r = await c.get(brief_url, headers=app.h("outsider"))
    assert r.status_code == 404, r.text

    _ok(await c.patch("/api/v1/org/settings", headers=admin, json={"research_enabled": False}))
    for path in (brief_url, "/api/v1/research/following/items",
                 "/api/v1/research/following/companies"):
        r = await c.get(path, headers=rep)
        assert r.status_code == 404, f"{path} answered {r.status_code} after switch-off"


async def _count(session, model, org_id) -> int:
    return (await session.execute(
        select(func.count()).select_from(model).where(model.org_id == org_id)
    )).scalar_one()
