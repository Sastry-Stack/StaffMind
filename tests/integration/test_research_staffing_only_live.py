"""Company research is open to Talent Solutions (Staffing) only — for now.

Tombstone for `core/division.RESEARCH_DIVISIONS` (2026-12-02, at the org's
request: "use the market intelligence code for staffing StaffMind only, later we
will use for Services StaffMind also"). Driven over real HTTP where the request path
decides the division (`core/deps.py`), so what is pinned is what a person gets.

This file NEVER uses `research_open_to_services` — it is the one place the
Staffing-only rule itself is tested.

The CONTROL runs first: a Staffing account manager gets research end to end.
Every refusal asserted after it would pass vacuously if research were simply
broken for everybody.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from src.core import tenant_state
from src.core.security import encode_access_token
from src.db.division_scope import adopt_division, session_division, set_session_division
from src.db.session import get_db_session
from src.main import create_app
from src.models.account import Account
from src.models.requirement import Requirement
from src.models.research import ResearchFact, ResearchItem, ResearchRun, ResearchSubject
from src.models.user import User, UserRole
from src.services.org_settings_service import OrgSettingsService
from src.services.research_runner import ResearchRunner
from src.services.research_watch_service import ResearchWatchService
from tests.integration.research_doubles import FakeSources

pytestmark = pytest.mark.integration


def _h(user: User) -> dict[str, str]:
    token, _ = encode_access_token(
        user_id=user.id, org_id=user.org_id, role=user.role.value,
        region_id=user.region_id, is_restricted_partner=user.is_restricted_partner,
    )
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def queued(monkeypatch):
    """The research task's `.delay`, recorded instead of sent to a broker."""
    from src.jobs import tasks

    calls: list[tuple] = []
    monkeypatch.setattr(tasks.research_run, "delay", lambda *a: calls.append(a))
    return calls


@pytest.fixture
async def api(session):
    app = create_app()

    async def _override():
        yield session

    app.dependency_overrides[get_db_session] = _override
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client
    app.dependency_overrides.clear()


@pytest.fixture
async def world(session, seeded_world, actor_for):
    """seeded_world (Services) + a Staffing team, a Staffing account, and the
    org's research switch ON — so every refusal below is the division's."""
    w = seeded_world
    sfx = uuid.uuid4().hex[:6]

    def mk(role: UserRole, name: str) -> User:
        return User(
            org_id=w.org_a.id, email=f"{name}-{sfx}@example.com",
            first_name=name.title(), last_name="Test", role=role,
            region_id=w.region_a1.id, division="staffing", approval_status="approved",
        )

    w.head = mk(UserRole.STAFFING_HEAD, "head")
    w.am = mk(UserRole.ACCOUNT_MANAGER, "am")
    w.recruiter = mk(UserRole.RECRUITER, "recruiter")
    session.add_all([w.head, w.am, w.recruiter])
    await session.flush()
    w.st_account = Account(
        org_id=w.org_a.id, division="staffing", name=f"Staffing Client {sfx}",
        normalized_name=f"staffing client {sfx}", region_id=w.region_a1.id,
        owner_user_id=w.am.id,
    )
    session.add(w.st_account)
    await session.flush()
    await OrgSettingsService(session, actor_for(w.user_exec_a)).update_settings(
        {"research_enabled": True}
    )
    tenant_state.clear_cache()
    for u in (w.head, w.am, w.recruiter, w.user_rep_a1, w.user_exec_a):
        await tenant_state.clear_user_access_policy(u.id)
    return w


async def _settings(api, user) -> dict:
    r = await api.get("/api/v1/org/settings", headers=_h(user))
    assert r.status_code == 200, r.text[:300]
    return r.json()


# ---------------------------------------------------------------- the control


@pytest.mark.asyncio
async def test_a_staffing_account_manager_gets_research(api, session, world, queued) -> None:
    w = world
    assert (await _settings(api, w.am))["research_available"] is True

    r = await api.post(
        "/api/v1/accounts", headers=_h(w.am),
        json={"name": f"Fresh Staffing Co {uuid.uuid4().hex[:4]}", "region_id": str(w.region_a1.id)},
    )
    assert r.status_code == 201, r.text[:300]
    subject = (await session.execute(
        select(ResearchSubject).where(ResearchSubject.account_id == uuid.UUID(r.json()["id"]))
    )).scalar_one()
    run = (await session.execute(
        select(ResearchRun).where(ResearchRun.subject_id == subject.id)
    )).scalar_one()
    # The research belongs to the division of the company it is about.
    assert subject.division == "staffing" and run.division == "staffing"
    assert [c[2] for c in queued] == ["added"]

    brief = await api.get(f"/api/v1/research/brief/accounts/{w.st_account.id}", headers=_h(w.am))
    assert brief.status_code == 200, brief.text[:300]


# ---------------------------------------------------------------- Services is closed


@pytest.mark.asyncio
async def test_services_sees_research_as_off_even_with_the_switch_on(api, world, queued) -> None:
    w = world
    s = await _settings(api, w.user_rep_a1)
    # The org switch is on; it simply does not apply to Services yet.
    assert s["research_enabled"] is True and s["research_available"] is False

    brief = await api.get(
        f"/api/v1/research/brief/accounts/{w.account_a1.id}", headers=_h(w.user_rep_a1)
    )
    assert brief.status_code == 404
    feed = await api.get("/api/v1/research/following/items", headers=_h(w.user_rep_a1))
    assert feed.status_code == 404


@pytest.mark.asyncio
async def test_a_services_account_is_never_researched(api, session, world, queued) -> None:
    w = world
    r = await api.post(
        "/api/v1/accounts", headers=_h(w.user_rep_a1),
        json={"name": f"Services Only Co {uuid.uuid4().hex[:4]}", "region_id": str(w.region_a1.id)},
    )
    assert r.status_code == 201, r.text[:300]
    assert queued == []
    found = (await session.execute(
        select(ResearchSubject).where(ResearchSubject.account_id == uuid.UUID(r.json()["id"]))
    )).first()
    assert found is None


# ---------------------------------------------------------------- roles


@pytest.mark.asyncio
async def test_a_recruiter_is_not_offered_research(api, world) -> None:
    w = world
    # Their routes do not include research, so no research link may show.
    assert (await _settings(api, w.recruiter))["research_available"] is False
    r = await api.get("/api/v1/research/following/items", headers=_h(w.recruiter))
    assert r.status_code == 403


@pytest.mark.asyncio
async def test_the_staffing_head_sees_spend_and_an_account_manager_does_not(api, world) -> None:
    w = world
    head = await api.get("/api/v1/research/spend?cut=company", headers=_h(w.head))
    assert head.status_code == 200, head.text[:300]
    am = await api.get("/api/v1/research/spend?cut=company", headers=_h(w.am))
    assert am.status_code == 403


# ---------------------------------------------------------------- the background jobs


@pytest.mark.asyncio
async def test_a_background_run_writes_in_the_subjects_division(session, world, actor_for) -> None:
    """Celery has no person behind it, so its session has no division. The run
    adopts the SUBJECT'S, or every row it wrote would land in Services."""
    w = world
    subject = ResearchSubject(
        org_id=w.org_a.id, division="staffing", kind="person",
        display_name="Dana Brooks", normalized_name="dana brooks", origin="followed",
    )
    session.add(subject)
    await session.flush()
    assert session_division(session) is None  # the system actor's view

    # The fakes find nothing, so the run is short; what matters is where it landed.
    llm = SimpleNamespace(model="fake-model", provider_name="fake")
    run = await ResearchRunner(
        session, actor_for(w.user_exec_a), sources=FakeSources({}), llm=llm
    ).run(subject.id, trigger="on_demand")
    assert run.division == "staffing"


@pytest.mark.asyncio
async def test_adopting_a_division_never_overrides_a_request(session) -> None:
    set_session_division(session, "services")
    adopt_division(session, "staffing")
    assert session_division(session) == "services"


@pytest.mark.asyncio
async def test_the_watchlist_follows_staffing_requirements_and_never_services(
    session, world, actor_for
) -> None:
    w = world
    open_req = Requirement(
        org_id=w.org_a.id, division="staffing", short_id=f"REQ-T{uuid.uuid4().hex[:4]}",
        title="Mainframe modernization", staffing_type="t_and_m",
        account_id=w.st_account.id, owner_user_id=w.am.id, status="open",
    )
    staffing_subject = ResearchSubject(
        org_id=w.org_a.id, division="staffing", kind="company", origin="record",
        display_name=w.st_account.name, normalized_name=w.st_account.normalized_name,
        account_id=w.st_account.id,
    )
    # A Services company watched by hand — it would be on the list if the
    # division were ignored.
    services_subject = ResearchSubject(
        org_id=w.org_a.id, division="services", kind="company", origin="followed",
        display_name="Services Watch Co", normalized_name="services watch co", watch=True,
    )
    session.add_all([open_req, staffing_subject, services_subject])
    await session.flush()

    watched = {s.id for s in await ResearchWatchService(session, actor_for(w.user_exec_a)).watchlist()}
    assert staffing_subject.id in watched
    assert services_subject.id not in watched


@pytest.mark.asyncio
async def test_news_on_your_accounts_is_material_news_on_accounts_you_work(
    api, session, world
) -> None:
    w = world
    other = Account(
        org_id=w.org_a.id, division="staffing", name="Not Mine Co",
        normalized_name="not mine co", region_id=w.region_a1.id, owner_user_id=w.head.id,
    )
    session.add(other)
    await session.flush()
    mine = ResearchSubject(
        org_id=w.org_a.id, division="staffing", kind="company", origin="record",
        display_name=w.st_account.name, normalized_name=w.st_account.normalized_name,
        account_id=w.st_account.id,
    )
    theirs = ResearchSubject(
        org_id=w.org_a.id, division="staffing", kind="company", origin="record",
        display_name=other.name, normalized_name=other.normalized_name, account_id=other.id,
    )
    session.add_all([mine, theirs])
    await session.flush()
    run = ResearchRun(
        org_id=w.org_a.id, division="staffing", subject_id=mine.id, subject_kind="company",
        trigger="watch", status="done", prompt_version="test", model_name="fake",
    )
    session.add(run)
    await session.flush()
    now = datetime.now(UTC)

    def item(subject, headline, material):
        return ResearchItem(
            org_id=w.org_a.id, division="staffing", subject_id=subject.id, run_id=run.id,
            fingerprint=uuid.uuid4().hex, headline=headline, summary=headline, kind="news",
            tone="good", material=material, source_title="Source",
            source_url="https://example.com/x", quote=headline,
            retrieved_at=now, published_at=now.date(), service="exa",
        )

    session.add_all([
        item(mine, "Mine and material", True),
        item(mine, "Mine but minor", False),
        item(theirs, "Someone else's account", True),
    ])
    await session.flush()

    r = await api.get(
        "/api/v1/research/following/items?filter=mine&page_size=5", headers=_h(w.am)
    )
    assert r.status_code == 200, r.text[:300]
    assert [i["headline"] for i in r.json()["items"]] == ["Mine and material"]


# ---------------------------------------------------------------- the Followed / Watched pill


@pytest.mark.asyncio
async def test_the_account_pill_says_followed_watched_or_nothing(api, session, world) -> None:
    """Followed = someone followed it by hand. Watched = not followed, but an
    open requirement keeps it on the 6-hourly watch. Researched once and
    nothing else = no pill, because nothing is checking it."""
    w = world
    sfx = uuid.uuid4().hex[:4]

    def acct(name: str) -> Account:
        return Account(
            org_id=w.org_a.id, division="staffing", name=f"{name} {sfx}",
            normalized_name=f"{name.lower()} {sfx}", region_id=w.region_a1.id,
            owner_user_id=w.am.id,
        )

    followed, watched, researched, untouched = (
        acct("Followed Co"), acct("Watched Co"), acct("Researched Co"), acct("Untouched Co"),
    )
    session.add_all([followed, watched, researched, untouched])
    await session.flush()

    def subject(a: Account, **kw) -> ResearchSubject:
        return ResearchSubject(
            org_id=w.org_a.id, division="staffing", kind="company", origin="record",
            display_name=a.name, normalized_name=a.normalized_name, account_id=a.id, **kw,
        )

    session.add_all([
        subject(followed, watch=True, followed_by_user_id=w.head.id, followed_at=datetime.now(UTC)),
        subject(watched),
        subject(researched),
        Requirement(
            org_id=w.org_a.id, division="staffing", short_id=f"REQ-P{sfx}",
            title="Java developers", staffing_type="t_and_m", account_id=watched.id,
            owner_user_id=w.am.id, status="open",
        ),
    ])
    await session.flush()

    ids = ",".join(str(a.id) for a in (followed, watched, researched, untouched))
    r = await api.get(f"/api/v1/research/accounts/status?ids={ids}", headers=_h(w.am))
    assert r.status_code == 200, r.text[:300]
    items = r.json()["items"]
    assert items[str(followed.id)]["state"] == "followed"
    assert items[str(followed.id)]["followed_by"] == w.head.first_name + " Test"
    assert items[str(watched.id)] == {
        "state": "watched", "reason": "open_requirement", "followed_by": None, "followed_at": None,
    }
    assert str(researched.id) not in items  # researched once, not watched
    assert str(untouched.id) not in items  # never researched


@pytest.mark.asyncio
async def test_the_account_pill_is_not_offered_outside_research(api, world) -> None:
    """Services and recruiters get no status at all — the same refusals as
    every other research route."""
    w = world
    ids = str(w.st_account.id)
    services = await api.get(f"/api/v1/research/accounts/status?ids={ids}", headers=_h(w.user_rep_a1))
    assert services.status_code == 404
    recruiter = await api.get(f"/api/v1/research/accounts/status?ids={ids}", headers=_h(w.recruiter))
    assert recruiter.status_code == 403


# ---------------------------------------------------------------- Use this on a Staffing account


async def _researched_account(session, w, *, city=None, state=None, phone=None):
    """A Staffing account whose latest run found HQ, phone and staff."""
    sfx = uuid.uuid4().hex[:4]
    a = Account(
        org_id=w.org_a.id, division="staffing", name=f"MedTek {sfx}",
        normalized_name=f"medtek {sfx}", region_id=w.region_a1.id, owner_user_id=w.am.id,
        address_city=city, address_state=state, phone=phone, country="United States",
    )
    session.add(a)
    await session.flush()
    s = ResearchSubject(
        org_id=w.org_a.id, division="staffing", kind="company", origin="record",
        display_name=a.name, normalized_name=a.normalized_name, account_id=a.id,
    )
    session.add(s)
    await session.flush()
    run = ResearchRun(
        org_id=w.org_a.id, division="staffing", subject_id=s.id, subject_kind="company",
        trigger="on_demand", status="done", prompt_version="test", model_name="fake",
    )
    session.add(run)
    await session.flush()
    s.last_run_id = run.id
    now = datetime.now(UTC)

    def fact(field, value, quote, number=None):
        return ResearchFact(
            org_id=w.org_a.id, division="staffing", subject_id=s.id, run_id=run.id,
            field=field, value=value, value_number=number, source_title="MedTek",
            source_url="https://medtekss.com/contact", quote=quote,
            published_at=now.date(), retrieved_at=now, service="exa", date_basis="read",
        )

    facts = {
        "headquarters": fact("headquarters", "Woodland Hills, CA", "Based in Woodland Hills, CA."),
        "phone": fact("phone", "+1 818-555-0142", "Call +1 (818) 555-0142."),
        "staff": fact("staff", "120", "We have 120 employees.", number=120),
    }
    session.add_all(facts.values())
    await session.flush()
    return a, facts


@pytest.mark.asyncio
async def test_a_staffing_brief_offers_use_this_only_for_fields_the_account_shows(
    api, session, world
) -> None:
    a, _ = await _researched_account(session, world)
    r = await api.get(f"/api/v1/research/brief/accounts/{a.id}", headers=_h(world.am))
    assert r.status_code == 200, r.text[:300]
    rows = {x["field"]: x for x in r.json()["about_company"]["rows"]}
    assert rows["headquarters"]["use_this"] is True
    assert rows["phone"]["use_this"] is True  # Phone is a Staffing row now
    assert rows["staff"]["use_this"] is False  # shown as research, never copied
    assert rows["staff"]["research"]["value"] == "120"


@pytest.mark.asyncio
async def test_staff_cannot_be_copied_onto_a_staffing_account(api, session, world) -> None:
    a, facts = await _researched_account(session, world)
    r = await api.post(
        f"/api/v1/research/brief/accounts/{a.id}/use",
        headers=_h(world.am), json={"fact_id": str(facts["staff"].id)},
    )
    assert r.status_code == 422


@pytest.mark.asyncio
async def test_hq_fills_city_and_state_only_and_phone_fills_phone(api, session, world) -> None:
    a, facts = await _researched_account(session, world)
    url = f"/api/v1/research/brief/accounts/{a.id}/use"
    assert (await api.post(url, headers=_h(world.am), json={"fact_id": str(facts["headquarters"].id)})).status_code == 200
    assert (await api.post(url, headers=_h(world.am), json={"fact_id": str(facts["phone"].id)})).status_code == 200
    await session.refresh(a)
    assert (a.address_city, a.address_state) == ("Woodland Hills", "CA")
    assert a.country == "United States"  # never touched on a Staffing account
    assert a.phone == "+1 818-555-0142"


@pytest.mark.asyncio
async def test_a_value_the_user_typed_is_replaced_only_after_they_agree(api, session, world) -> None:
    a, facts = await _researched_account(session, world, city="Dallas", state="TX")
    url = f"/api/v1/research/brief/accounts/{a.id}/use"
    body = {"fact_id": str(facts["headquarters"].id)}

    asked = await api.post(url, headers=_h(world.am), json=body)
    assert asked.status_code == 409
    err = asked.json()["error"]
    assert err["code"] == "USE_THIS_NEEDS_CONFIRM"
    assert err["details"]["current"] == "Dallas, TX"
    assert err["details"]["new"] == "Woodland Hills, CA"
    await session.refresh(a)
    assert (a.address_city, a.address_state) == ("Dallas", "TX")  # nothing changed yet

    agreed = await api.post(url, headers=_h(world.am), json={**body, "replace": True})
    assert agreed.status_code == 200, agreed.text[:300]
    await session.refresh(a)
    assert (a.address_city, a.address_state) == ("Woodland Hills", "CA")


@pytest.mark.asyncio
async def test_an_hq_with_no_state_clears_the_old_state_after_asking(api, session, world) -> None:
    """Research's "Dublin, Ireland" is a city with no state: replacing
    "Hyderabad, Telangana" must not leave "Dublin, Telangana" behind."""
    a, facts = await _researched_account(session, world, city="Hyderabad", state="Telangana")
    facts["headquarters"].value = "Dublin, Ireland"
    await session.flush()
    url = f"/api/v1/research/brief/accounts/{a.id}/use"
    body = {"fact_id": str(facts["headquarters"].id)}

    asked = await api.post(url, headers=_h(world.am), json=body)
    assert asked.status_code == 409
    assert asked.json()["error"]["details"]["current"] == "Hyderabad, Telangana"
    assert asked.json()["error"]["details"]["new"] == "Dublin"

    assert (await api.post(url, headers=_h(world.am), json={**body, "replace": True})).status_code == 200
    await session.refresh(a)
    assert (a.address_city, a.address_state) == ("Dublin", None)
