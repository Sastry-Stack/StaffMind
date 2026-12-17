
from __future__ import annotations

import pytest

import uuid

from src.models.lead_source import LeadSource
from src.services.base import ActorContext
from src.services.entity_kpis_service import EntityKpisService
from src.services.lead_service import LeadService

pytestmark = pytest.mark.asyncio


def _ops(w, user=None, role="org_admin"):
    u = user or w.user_exec_a
    return ActorContext(org_id=w.org_a.id, user_id=u.id, role=role,
                        region_id=u.region_id, is_restricted_partner=False)


async def _make(session, w, n: int, prefix: str):
    code = f"src{uuid.uuid4().hex[:6]}"
    session.add(LeadSource(org_id=w.org_a.id, code=code, label="T"))
    await session.flush()

    svc = LeadService(session, _ops(w))
    for i in range(n):
        await svc.create(
            subject=f"{prefix} {uuid.uuid4().hex[:6]} lead {i}",
            source_channel=code,
            region_id=w.region_a1.id,
            account_id=w.account_a1.id,
        )
    await session.flush()


async def test_counts_are_not_capped_at_the_page_size(session, seeded_world):
    w = seeded_world
    await _make(session, w, 205, "capped")

    out = await EntityKpisService(session, _ops(w)).leads(period="quarter")
    pipeline = out["pipeline"]
    assert pipeline["all"] >= 205
    assert pipeline["new"] >= 205
    assert pipeline["all"] != 200, "count is pinned to the page cap"


async def test_the_lifecycle_counts_partition_the_total(session, seeded_world):
    w = seeded_world
    await _make(session, w, 12, "partition")

    p = (await EntityKpisService(session, _ops(w)).leads())["pipeline"]
    lifecycle = ["new", "attempting_contact", "engaged", "qualified",
                 "converted", "disqualified"]
    assert sum(p[k] for k in lifecycle) == p["all"]


async def test_the_gate_counts_are_independent_of_lifecycle(session, seeded_world):
    w = seeded_world
    await _make(session, w, 5, "gates")

    p = (await EntityKpisService(session, _ops(w)).leads())["pipeline"]
    for key in ("mql_pending", "mql_approved", "mql_rejected",
                "sql_approved", "sql_rejected"):
        assert key in p
        assert p[key] >= 0
    assert p["mql_pending"] >= 5


async def test_the_counts_obey_the_same_scope_as_the_tiles(session, seeded_world):
    w = seeded_world
    await _make(session, w, 6, "scoped")

    wide = (await EntityKpisService(session, _ops(w)).leads())["pipeline"]
    scoped_actor = ActorContext(
        org_id=w.org_a.id, user_id=w.user_pre_sales_a2.id, role="pre_sales",
        region_id=w.region_a2.id, is_restricted_partner=False,
    )
    other_region = (await EntityKpisService(session, scoped_actor).leads())["pipeline"]
    assert wide["all"] >= 6
    assert other_region["all"] < wide["all"], (
        "a region-scoped actor sees the whole org's count"
    )
