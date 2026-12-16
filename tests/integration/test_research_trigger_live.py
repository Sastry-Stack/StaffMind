"""Running research: the account trigger, Check again now, the task's own switch check."""

from __future__ import annotations

import contextlib
import uuid

import pytest
from sqlalchemy import select

from src.core.exceptions import NotFound, ResearchCapped
from src.models.research import ResearchRun, ResearchSubject
from src.schemas.account import AccountCreate
from src.services.account_service import AccountService
from src.services.org_settings_service import OrgSettingsService
from src.services.research_service import ResearchService

# The research ENGINE, driven by Services actors; see the fixture for why.
pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("research_open_to_services")]


class _Recorder:
    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def __call__(self, *args):
        self.calls.append(args)


@pytest.fixture
def recorder(monkeypatch):
    from src.jobs import tasks

    r = _Recorder()
    monkeypatch.setattr(tasks.research_run, "delay", r)
    return r


async def _switch(session, actor, on: bool, **extra):
    await OrgSettingsService(session, actor).update_settings({"research_enabled": on, **extra})


async def _new_account(session, actor, w, name="Northwind Freight"):
    return await AccountService(session, actor).create(
        AccountCreate(name=name, region_id=w.region_a1.id)
    )


async def test_creating_an_account_with_the_switch_on_queues_a_run(
    session, seeded_world, actor_for, recorder
):
    w = seeded_world
    actor = actor_for(w.user_exec_a)
    await _switch(session, actor, True)
    account = await _new_account(session, actor, w)
    await ResearchService(session, actor).on_account_created(account)

    subject = (
        await session.execute(
            select(ResearchSubject).where(ResearchSubject.account_id == account.id)
        )
    ).scalar_one()
    run = (
        await session.execute(select(ResearchRun).where(ResearchRun.subject_id == subject.id))
    ).scalar_one()
    assert run.status == "queued" and run.trigger == "added"
    assert recorder.calls == [(str(w.org_a.id), str(subject.id), "added", str(run.id))]


async def test_creating_an_account_with_the_switch_off_does_nothing(
    session, seeded_world, actor_for, recorder
):
    w = seeded_world
    actor = actor_for(w.user_exec_a)
    account = await _new_account(session, actor, w)
    await ResearchService(session, actor).on_account_created(account)

    assert recorder.calls == []
    assert (await session.execute(select(ResearchSubject))).first() is None


async def test_check_now_on_a_capped_subject_raises_capped(
    session, seeded_world, actor_for, recorder
):
    w = seeded_world
    actor = actor_for(w.user_exec_a)
    await _switch(session, actor, True, research_subject_cap_usd_month=0)
    with pytest.raises(ResearchCapped):
        await ResearchService(session, actor).check_now("accounts", w.account_a1.id)
    assert recorder.calls == []


async def test_check_now_queues_an_on_demand_run(session, seeded_world, actor_for, recorder):
    w = seeded_world
    actor = actor_for(w.user_exec_a)
    await _switch(session, actor, True)
    run = await ResearchService(session, actor).check_now("accounts", w.account_a1.id)
    assert run.status == "queued" and run.trigger == "on_demand"
    assert [c[2] for c in recorder.calls] == ["on_demand"]


async def test_check_now_with_the_switch_off_is_a_404(session, seeded_world, actor_for, recorder):
    w = seeded_world
    actor = actor_for(w.user_exec_a)
    with pytest.raises(NotFound):
        await ResearchService(session, actor).check_now("accounts", w.account_a1.id)


async def test_check_now_across_regions_is_a_404(session, seeded_world, actor_for, recorder):
    w = seeded_world
    await _switch(session, actor_for(w.user_exec_a), True)
    outsider = actor_for(w.user_pre_sales_a2)  # account_a1 is in region_a1
    with pytest.raises(NotFound):
        await ResearchService(session, outsider).check_now("accounts", w.account_a1.id)
    assert recorder.calls == []


async def test_the_task_exits_without_writing_when_the_switch_turned_off(
    session, seeded_world, actor_for, recorder, monkeypatch
):
    from src.jobs import tasks

    w = seeded_world
    actor = actor_for(w.user_exec_a)
    await _switch(session, actor, True)
    run = await ResearchService(session, actor).check_now("accounts", w.account_a1.id)
    await _switch(session, actor, False)  # turned off between queueing and running

    @contextlib.asynccontextmanager
    async def _same_session():
        yield session

    monkeypatch.setattr(tasks, "get_session_factory", lambda: _same_session)

    async def _actor(_s, _org):
        return actor

    monkeypatch.setattr(tasks, "_system_actor", _actor)

    out = await tasks._research_run(w.org_a.id, run.subject_id, "on_demand", run.id)
    assert out == {"status": "switch_off"}
    await session.refresh(run)
    assert run.status == "queued" and run.started_at is None


def _patch_task_session(monkeypatch, session, actor):
    from src.jobs import tasks

    @contextlib.asynccontextmanager
    async def _same_session():
        yield session

    monkeypatch.setattr(tasks, "get_session_factory", lambda: _same_session)

    async def _actor(_s, _org):
        return actor

    monkeypatch.setattr(tasks, "_system_actor", _actor)
    return tasks


async def test_the_task_signals_retry_when_its_rows_are_not_visible_yet(
    session, seeded_world, actor_for, monkeypatch
):
    w = seeded_world
    actor = actor_for(w.user_exec_a)
    await _switch(session, actor, True)
    tasks = _patch_task_session(monkeypatch, session, actor)

    with pytest.raises(tasks.ResearchRowNotYetVisible):
        await tasks._research_run(w.org_a.id, uuid.uuid4(), "added", uuid.uuid4(), final=False)


async def test_the_task_gives_up_as_missing_on_its_last_try_without_writing(
    session, seeded_world, actor_for, monkeypatch
):
    w = seeded_world
    actor = actor_for(w.user_exec_a)
    await _switch(session, actor, True)
    tasks = _patch_task_session(monkeypatch, session, actor)

    out = await tasks._research_run(w.org_a.id, uuid.uuid4(), "added", uuid.uuid4(), final=True)
    assert out == {"status": "missing"}
    assert (await session.execute(select(ResearchRun))).first() is None


async def test_a_failing_research_trigger_never_fails_the_account_create(
    session, seeded_world, actor_for, monkeypatch
):
    from src.routers import accounts as accounts_router

    w = seeded_world
    actor = actor_for(w.user_exec_a)

    async def _boom(self, account):
        raise RuntimeError("research is down")

    monkeypatch.setattr(ResearchService, "on_account_created", _boom)
    out = await accounts_router.create_account(
        actor, session, AccountCreate(name="Resilient Ltd", region_id=w.region_a1.id)
    )
    assert out.name == "Resilient Ltd"


async def test_a_dead_broker_leaves_the_run_queued(session, seeded_world, actor_for, monkeypatch):
    from src.jobs import tasks

    def _dead(*_a):
        raise ConnectionError("broker down")

    monkeypatch.setattr(tasks.research_run, "delay", _dead)
    w = seeded_world
    actor = actor_for(w.user_exec_a)
    await _switch(session, actor, True)
    run = await ResearchService(session, actor).check_now("accounts", w.account_a1.id)
    assert run.status == "queued"
