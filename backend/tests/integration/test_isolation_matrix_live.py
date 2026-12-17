
from __future__ import annotations

import uuid

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func as _sa_func
from sqlalchemy import select

from src.core.security import encode_access_token
from src.models.account import Account
from src.models.user import User, UserRole

pytestmark = pytest.mark.integration


@pytest_asyncio.fixture
async def matrix(session, seeded_world):
    from src.db.session import get_db_session
    from src.main import create_app

    w = seeded_world

    users: dict[str, User] = {}
    for key, org, region in (
        ("a", w.org_a, w.region_a1),
        ("b", w.org_b, w.region_b1),
    ):
        u = User(
            org_id=org.id,
            email=f"matrix-{key}-{uuid.uuid4().hex[:8]}@example.test",
            first_name="Matrix", last_name=key.upper(),
            role=UserRole.ORG_ADMIN,
            region_id=region.id,
            is_active=True,
        )
        session.add(u)
        users[key] = u
    await session.flush()

    app = create_app()

    async def _session_override():
        yield session

    app.dependency_overrides[get_db_session] = _session_override

    def _headers(key: str) -> dict[str, str]:
        u = users[key]
        token, _ = encode_access_token(
            user_id=u.id, org_id=u.org_id, role="org_admin",
            region_id=u.region_id, is_restricted_partner=False,
        )
        return {"Authorization": f"Bearer {token}"}

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        yield type("Matrix", (), {
            "client": client,
            "world": w,
            "users": users,
            "headers": staticmethod(_headers),
        })()

    app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_no_token_is_refused(matrix):
    r = await matrix.client.get("/api/v1/accounts")
    assert r.status_code in (401, 403), r.status_code


@pytest.mark.asyncio
async def test_a_garbage_token_is_refused(matrix):
    r = await matrix.client.get(
        "/api/v1/accounts", headers={"Authorization": "Bearer not-a-token"}
    )
    assert r.status_code in (401, 403), r.status_code


@pytest.mark.asyncio
async def test_a_token_naming_an_org_that_does_not_exist_is_refused(matrix):
    token, _ = encode_access_token(
        user_id=uuid.uuid4(), org_id=uuid.uuid4(), role="org_admin",
        region_id=uuid.uuid4(), is_restricted_partner=False,
    )
    r = await matrix.client.get(
        "/api/v1/accounts", headers={"Authorization": f"Bearer {token}"}
    )
    assert r.status_code in (401, 403, 404), (
        f"a token naming a non-existent org was served {r.status_code}"
    )


@pytest.mark.asyncio
async def test_an_org_suspended_by_a_direct_database_write_is_refused(matrix):
    from src.core import tenant_state
    from src.models.organization import Organization

    org = matrix.world.org_a
    before = await matrix.client.get("/api/v1/accounts", headers=matrix.headers("a"))
    assert before.status_code == 200, "the control request must succeed first"

    org.status = "suspended"
    await _session(matrix).flush()
    tenant_state.clear_cache()
    await tenant_state.clear_org_state(org.id)

    after = await matrix.client.get("/api/v1/accounts", headers=matrix.headers("a"))
    assert after.status_code in (401, 403), (
        f"a suspended org was served {after.status_code}; the suspension did "
        "not reach the trust boundary"
    )

    org.status = "active"
    await _session(matrix).flush()
    tenant_state.clear_cache()
    assert Organization


@pytest.mark.asyncio
async def test_reading_another_orgs_account_answers_404_not_403(matrix):
    foreign = matrix.world.account_b1
    r = await matrix.client.get(
        f"/api/v1/accounts/{foreign.id}", headers=matrix.headers("a")
    )
    assert r.status_code == 404, (
        f"org A got {r.status_code} for org B's account — "
        f"{'403 confirms it exists' if r.status_code == 403 else 'it was served'}"
    )


@pytest.mark.asyncio
async def test_the_refusal_does_not_echo_the_foreign_rows_name(matrix):
    foreign = matrix.world.account_b1
    r = await matrix.client.get(
        f"/api/v1/accounts/{foreign.id}", headers=matrix.headers("a")
    )
    body = r.text.lower()
    assert foreign.name.lower() not in body, (
        f"the refusal body contains the foreign account's name: {r.text[:200]}"
    )


@pytest.mark.asyncio
async def test_each_org_can_read_its_own(matrix):
    r = await matrix.client.get(
        f"/api/v1/accounts/{matrix.world.account_a1.id}",
        headers=matrix.headers("a"),
    )
    assert r.status_code == 200, r.text[:300]


@pytest.mark.asyncio
async def test_a_list_contains_no_ids_from_the_other_org(matrix):
    r = await matrix.client.get("/api/v1/accounts", headers=matrix.headers("a"))
    assert r.status_code == 200, r.text[:300]

    returned = {str(row["id"]) for row in _rows(r.json())}
    foreign = {
        str(i) for (i,) in (
            await _session(matrix).execute(
                select(Account.id).where(Account.org_id == matrix.world.org_b.id)
            )
        ).all()
    }
    assert foreign, "org B has no accounts, so this test proves nothing"
    assert not (returned & foreign), (
        f"org A's list contained org B's rows: {sorted(returned & foreign)}"
    )


@pytest.mark.asyncio
async def test_the_other_direction_too(matrix):
    r = await matrix.client.get("/api/v1/accounts", headers=matrix.headers("b"))
    assert r.status_code == 200, r.text[:300]

    returned = {str(row["id"]) for row in _rows(r.json())}
    foreign = {
        str(i) for (i,) in (
            await _session(matrix).execute(
                select(Account.id).where(Account.org_id == matrix.world.org_a.id)
            )
        ).all()
    }
    assert foreign, "org A has no accounts, so this test proves nothing"
    assert not (returned & foreign), (
        f"org B's list contained org A's rows: {sorted(returned & foreign)}"
    )


@pytest.mark.asyncio
async def test_writing_against_another_orgs_account_is_refused_and_writes_nothing(
    matrix,
):
    foreign = matrix.world.account_b1
    before = await _count_contacts(matrix, foreign.id)

    r = await matrix.client.post(
        "/api/v1/contacts",
        headers=matrix.headers("a"),
        json={"account_id": str(foreign.id), "first_name": "X", "last_name": "Y"},
    )
    assert r.status_code in (400, 403, 404, 422), (
        f"org A created a contact on org B's account: {r.status_code}"
    )
    assert await _count_contacts(matrix, foreign.id) == before, (
        "the write was refused but a row was left behind"
    )


@pytest.mark.asyncio
async def test_patching_another_orgs_account_is_refused(matrix):
    foreign = matrix.world.account_b1
    original = foreign.name

    r = await matrix.client.patch(
        f"/api/v1/accounts/{foreign.id}",
        headers=matrix.headers("a"),
        json={"name": "Renamed by the wrong tenant"},
    )
    assert r.status_code in (403, 404), r.status_code

    await _session(matrix).refresh(foreign)
    assert foreign.name == original, "org B's account was renamed by org A"


_ENTITY_PATHS = {
    "contacts": "/api/v1/contacts",
    "leads": "/api/v1/leads",
    "opportunities": "/api/v1/opportunities",
}
_ENTITIES = tuple(_ENTITY_PATHS)


def _entity_model(entity: str):
    from src.models.contact import Contact
    from src.models.lead import Lead
    from src.models.opportunity import Opportunity

    return {
        "contacts": Contact,
        "leads": Lead,
        "opportunities": Opportunity,
    }[entity]


@pytest_asyncio.fixture
async def entities(matrix):
    from datetime import UTC, datetime

    from src.models.contact import Contact
    from src.models.lead import Lead
    from src.models.lead_source import LeadSource
    from src.models.opportunity import Opportunity, OppStage
    from src.models.service_offering import ServiceOffering

    s = _session(matrix)
    w = matrix.world
    rows: dict[tuple[str, str], object] = {}
    labels: dict[tuple[str, str], str] = {}
    support: dict[str, object] = {}
    now = datetime.now(UTC)

    for key in ("a", "b"):
        org = w.org_a if key == "a" else w.org_b
        account = w.account_a1 if key == "a" else w.account_b1
        region = w.region_a1 if key == "a" else w.region_b1
        owner = matrix.users[key]
        tag = f"ISO{key.upper()}{uuid.uuid4().hex[:8].upper()}"

        source = LeadSource(org_id=org.id, code=f"iso{key}", label="Isolation")
        offering = ServiceOffering(
            org_id=org.id, name="Isolation",
            code=f"ISO{uuid.uuid4().hex[:4].upper()}",
        )
        s.add_all([source, offering])
        await s.flush()
        support[f"source_{key}"] = source
        support[f"offering_{key}"] = offering

        contact = Contact(
            org_id=org.id, account_id=account.id,
            first_name="Iso", last_name=tag,
        )
        lead = Lead(
            org_id=org.id, subject=tag, account_id=account.id,
            region_id=region.id, owner_user_id=owner.id,
            source_channel=source.code,
        )
        opportunity = Opportunity(
            org_id=org.id, short_id=f"ISO-{uuid.uuid4().hex[:6].upper()}",
            name=tag, account_id=account.id, region_id=region.id,
            service_offering_id=offering.id, owner_user_id=owner.id,
            stage=OppStage.QUALIFYING, tcv_currency="USD", tcv_amount=1000,
            stage_changed_at=now,
        )
        s.add_all([contact, lead, opportunity])
        await s.flush()

        for entity, row in (
            ("contacts", contact),
            ("leads", lead),
            ("opportunities", opportunity),
        ):
            rows[(entity, key)] = row
            labels[(entity, key)] = tag

    return type("Entities", (), {
        "row": staticmethod(lambda e, k: rows[(e, k)]),
        "label": staticmethod(lambda e, k: labels[(e, k)]),
        "support": support,
    })()


@pytest.mark.parametrize("entity", _ENTITIES)
@pytest.mark.asyncio
async def test_reading_another_orgs_record_answers_404_not_403(
    matrix, entities, entity
):
    foreign = entities.row(entity, "b")
    r = await matrix.client.get(
        f"{_ENTITY_PATHS[entity]}/{foreign.id}", headers=matrix.headers("a")
    )
    assert r.status_code == 404, (
        f"org A got {r.status_code} for org B's {entity[:-1]} — "
        f"{'403 confirms it exists' if r.status_code == 403 else 'it was served'}"
    )


@pytest.mark.parametrize("entity", _ENTITIES)
@pytest.mark.asyncio
async def test_the_refusal_does_not_echo_the_foreign_record(
    matrix, entities, entity
):
    foreign = entities.row(entity, "b")
    label = entities.label(entity, "b")
    r = await matrix.client.get(
        f"{_ENTITY_PATHS[entity]}/{foreign.id}", headers=matrix.headers("a")
    )
    assert label.lower() not in r.text.lower(), (
        f"the refusal names org B's {entity[:-1]}: {r.text[:200]}"
    )


@pytest.mark.parametrize("entity", _ENTITIES)
@pytest.mark.asyncio
async def test_each_org_can_read_its_own_record(matrix, entities, entity):
    own = entities.row(entity, "a")
    r = await matrix.client.get(
        f"{_ENTITY_PATHS[entity]}/{own.id}", headers=matrix.headers("a")
    )
    assert r.status_code == 200, (
        f"org A cannot read its own {entity[:-1]}: "
        f"{r.status_code} {r.text[:200]}"
    )


@pytest.mark.parametrize("entity", _ENTITIES)
@pytest.mark.parametrize("mine,theirs", [("a", "b"), ("b", "a")])
@pytest.mark.asyncio
async def test_an_entity_list_contains_no_ids_from_the_other_org(
    matrix, entities, entity, mine, theirs
):
    model = _entity_model(entity)
    other_org = matrix.world.org_b if theirs == "b" else matrix.world.org_a

    r = await matrix.client.get(
        _ENTITY_PATHS[entity], headers=matrix.headers(mine)
    )
    assert r.status_code == 200, r.text[:300]
    returned = {str(row["id"]) for row in _rows(r.json())}

    foreign = {
        str(i) for (i,) in (
            await _session(matrix).execute(
                select(model.id).where(model.org_id == other_org.id)
            )
        ).all()
    }
    assert foreign, (
        f"org {theirs.upper()} owns no {entity}, so this test proves nothing"
    )
    assert not (returned & foreign), (
        f"org {mine.upper()}'s {entity} list contained org "
        f"{theirs.upper()}'s rows: {sorted(returned & foreign)}"
    )


@pytest.mark.asyncio
async def test_creating_a_lead_in_another_orgs_region_is_refused(matrix, entities):
    from src.models.lead import Lead

    source = entities.support["source_a"].code
    foreign_region = matrix.world.region_b1

    control = await matrix.client.post(
        "/api/v1/leads", headers=matrix.headers("a"),
        json={
            "subject": f"Isolation control {uuid.uuid4().hex[:8]}",
            "source_channel": source,
            "region_id": str(matrix.world.region_a1.id),
        },
    )
    assert control.status_code == 201, (
        "the control create failed, so a refusal below would prove nothing "
        f"about regions: {control.status_code} {control.text[:300]}"
    )

    async def _leads_in_foreign_region() -> int:
        return (
            await _session(matrix).execute(
                select(func_count()).select_from(Lead)
                .where(Lead.region_id == foreign_region.id)
                .where(Lead.org_id == matrix.world.org_a.id)
            )
        ).scalar_one()

    before = await _leads_in_foreign_region()
    r = await matrix.client.post(
        "/api/v1/leads", headers=matrix.headers("a"),
        json={
            "subject": f"Isolation probe {uuid.uuid4().hex[:8]}",
            "source_channel": source,
            "region_id": str(foreign_region.id),
        },
    )
    assert r.status_code in (400, 403, 404, 422), (
        f"org A created a lead in org B's region: {r.status_code} "
        f"{r.text[:200]}"
    )
    assert await _leads_in_foreign_region() == before, (
        "the create was refused but a lead is sitting in org B's region "
        "under org A's org_id — a cross-tenant FK the composite key should "
        "have made impossible"
    )


@pytest.mark.asyncio
async def test_creating_an_opportunity_on_another_orgs_account_is_refused(
    matrix, entities
):
    from src.models.opportunity import Opportunity

    foreign_account = matrix.world.account_b1

    async def _count() -> int:
        return (
            await _session(matrix).execute(
                select(func_count()).select_from(Opportunity)
                .where(Opportunity.account_id == foreign_account.id)
            )
        ).scalar_one()

    before = await _count()
    r = await matrix.client.post(
        "/api/v1/opportunities",
        headers=matrix.headers("a"),
        json={
            "name": "Isolation probe opportunity",
            "account_id": str(foreign_account.id),
            "service_offering_id": str(entities.support["offering_a"].id),
            "region_id": str(matrix.world.region_a1.id),
            "tcv_currency": "USD",
            "tcv_amount": "1000",
            "expected_close_date": "2030-01-31",
        },
    )
    assert r.status_code in (400, 403, 404, 422), (
        f"org A opened a deal on org B's account: {r.status_code}"
    )
    assert await _count() == before, (
        "the write was refused but an opportunity was left on org B's account"
    )


@pytest.mark.parametrize("entity", ["leads", "opportunities"])
@pytest.mark.asyncio
async def test_deleting_another_orgs_record_is_refused_and_the_row_survives(
    matrix, entities, entity
):
    model = _entity_model(entity)
    foreign_id = entities.row(entity, "b").id

    r = await matrix.client.delete(
        f"{_ENTITY_PATHS[entity]}/{foreign_id}", headers=matrix.headers("a")
    )
    assert r.status_code in (403, 404), (
        f"org A deleted org B's {entity[:-1]}: {r.status_code}"
    )

    survivor = (
        await _session(matrix).execute(
            select(model).where(model.id == foreign_id)
        )
    ).scalar_one_or_none()
    assert survivor is not None, f"org B's {entity[:-1]} row is gone entirely"
    assert not survivor.is_deleted, (
        f"org A's refused delete soft-deleted org B's {entity[:-1]} anyway — "
        "the row is still there but invisible to the tenant that owns it"
    )


_BULK_PATHS = {
    "accounts": "/api/v1/accounts",
    "contacts": "/api/v1/contacts",
    "leads": "/api/v1/leads",
    "opportunities": "/api/v1/opportunities",
}


def _bulk_body(entity: str, ids: list[str]) -> dict:
    return {"contact_ids": ids} if entity == "contacts" else {"ids": ids}


async def _is_deleted(matrix, entity: str, row_id) -> bool:
    model = _entity_model(entity) if entity != "accounts" else Account
    row = (
        await _session(matrix).execute(select(model).where(model.id == row_id))
    ).scalar_one_or_none()
    assert row is not None, f"the {entity[:-1]} row vanished entirely"
    return bool(row.is_deleted)


@pytest.mark.parametrize("entity", list(_BULK_PATHS))
@pytest.mark.asyncio
async def test_a_bulk_batch_mixing_two_tenants_is_rejected_in_full(
    matrix, entities, entity
):
    own = (
        matrix.world.account_a1 if entity == "accounts"
        else entities.row(entity, "a")
    )
    foreign = (
        matrix.world.account_b1 if entity == "accounts"
        else entities.row(entity, "b")
    )
    assert not await _is_deleted(matrix, entity, own.id), "bad precondition"

    r = await matrix.client.post(
        f"{_BULK_PATHS[entity]}/bulk-delete",
        headers=matrix.headers("a"),
        json=_bulk_body(entity, [str(own.id), str(foreign.id)]),
    )
    assert r.status_code in (400, 403, 404, 422), (
        f"a batch mixing two tenants was accepted: {r.status_code} "
        f"{r.text[:200]}"
    )
    assert not await _is_deleted(matrix, entity, own.id), (
        f"the batch was refused but org A's own {entity[:-1]} was deleted "
        "anyway — the refusal came AFTER the writes, so 'rejected in full' is "
        "not what happened"
    )
    assert not await _is_deleted(matrix, entity, foreign.id), (
        f"org B's {entity[:-1]} was soft-deleted by org A"
    )


@pytest.mark.parametrize("entity", list(_BULK_PATHS))
@pytest.mark.asyncio
async def test_the_refusal_does_not_say_which_ids_were_foreign(
    matrix, entities, entity
):
    own = (
        matrix.world.account_a1 if entity == "accounts"
        else entities.row(entity, "a")
    )
    foreign = (
        matrix.world.account_b1 if entity == "accounts"
        else entities.row(entity, "b")
    )

    real = await matrix.client.post(
        f"{_BULK_PATHS[entity]}/bulk-delete",
        headers=matrix.headers("a"),
        json=_bulk_body(entity, [str(own.id), str(foreign.id)]),
    )
    invented = await matrix.client.post(
        f"{_BULK_PATHS[entity]}/bulk-delete",
        headers=matrix.headers("a"),
        json=_bulk_body(entity, [str(own.id), str(uuid.uuid4())]),
    )

    assert str(foreign.id) not in real.text, (
        f"the refusal names org B's row id: {real.text[:200]}"
    )
    assert real.status_code == invented.status_code, (
        "a real foreign id and an invented one produce different statuses "
        f"({real.status_code} vs {invented.status_code}) — that difference is "
        "a membership oracle for the other tenant's id space"
    )


@pytest.mark.parametrize("entity", list(_BULK_PATHS))
@pytest.mark.asyncio
async def test_a_batch_of_only_my_own_rows_still_works(matrix, entities, entity):
    own = (
        matrix.world.account_a1 if entity == "accounts"
        else entities.row(entity, "a")
    )

    r = await matrix.client.post(
        f"{_BULK_PATHS[entity]}/bulk-delete",
        headers=matrix.headers("a"),
        json=_bulk_body(entity, [str(own.id)]),
    )
    assert r.status_code == 200, (
        f"org A cannot bulk-delete its own {entity[:-1]}: "
        f"{r.status_code} {r.text[:300]}"
    )
    assert r.json().get("affected") == 1, r.json()
    assert await _is_deleted(matrix, entity, own.id)


@pytest.mark.parametrize("entity", list(_BULK_PATHS))
@pytest.mark.asyncio
async def test_an_already_deleted_row_is_a_no_op_not_a_refusal(
    matrix, entities, entity
):
    own = (
        matrix.world.account_a1 if entity == "accounts"
        else entities.row(entity, "a")
    )
    body = _bulk_body(entity, [str(own.id)])

    first = await matrix.client.post(
        f"{_BULK_PATHS[entity]}/bulk-delete", headers=matrix.headers("a"), json=body
    )
    assert first.status_code == 200, first.text[:300]

    second = await matrix.client.post(
        f"{_BULK_PATHS[entity]}/bulk-delete", headers=matrix.headers("a"), json=body
    )
    assert second.status_code == 200, (
        "re-deleting an already-deleted row was REFUSED rather than ignored. "
        "The ISO-06 guard has gained an `is_deleted` filter, and every stale "
        f"grid selection now fails: {second.status_code} {second.text[:200]}"
    )
    assert second.json().get("affected") == 0, second.json()


@pytest.mark.asyncio
async def test_deleting_another_orgs_saved_view_does_nothing(matrix):
    from src.models.saved_view import SavedView

    view = SavedView(
        org_id=matrix.world.org_b.id,
        user_id=matrix.users["b"].id,
        entity="accounts",
        name=f"B view {uuid.uuid4().hex[:6]}",
        payload={},
    )
    _session(matrix).add(view)
    await _session(matrix).flush()

    r = await matrix.client.delete(
        f"/api/v1/saved-views/{view.id}", headers=matrix.headers("a")
    )
    assert r.status_code in (200, 204, 403, 404), r.status_code
    if r.status_code == 200:
        assert r.json().get("removed") == 0, (
            "org A's delete reported removing org B's saved view"
        )

    survivor = (
        await _session(matrix).execute(
            select(SavedView).where(SavedView.id == view.id)
        )
    ).scalar_one_or_none()
    assert survivor is not None, "org A hard-deleted org B's saved view"


@pytest.mark.asyncio
async def test_an_export_contains_no_rows_from_the_other_org(matrix):
    marker = f"ZZ-FOREIGN-{uuid.uuid4().hex[:10].upper()}"
    planted = Account(
        org_id=matrix.world.org_b.id,
        name=marker,
        normalized_name=marker.lower(),
        region_id=matrix.world.region_b1.id,
    )
    _session(matrix).add(planted)
    await _session(matrix).flush()

    r = await matrix.client.get(
        "/api/v1/exports/accounts.csv", headers=matrix.headers("a")
    )
    assert r.status_code == 200, f"export failed: {r.status_code} {r.text[:200]}"

    body = r.content.decode("utf-8", errors="replace")
    assert marker not in body, (
        "org A's export contains an account belonging to org B"
    )
    assert matrix.world.account_a1.name in body, (
        "org A's own account is missing from its own export — the assertion "
        "above would pass on an empty file and prove nothing"
    )


@pytest.mark.asyncio
async def test_the_export_is_attributable_to_the_tenant_that_took_it(matrix):
    from src.models.audit_log import AuditLog

    before = (
        await _session(matrix).execute(
            select(func_count()).select_from(AuditLog)
            .where(AuditLog.org_id == matrix.world.org_a.id)
            .where(AuditLog.action == "export.generated")
        )
    ).scalar_one()

    r = await matrix.client.get(
        "/api/v1/exports/accounts.csv", headers=matrix.headers("a")
    )
    assert r.status_code == 200

    rows = (
        await _session(matrix).execute(
            select(AuditLog.org_id, AuditLog.action)
            .where(AuditLog.action == "export.generated")
            .where(AuditLog.org_id == matrix.world.org_a.id)
        )
    ).all()
    assert len(rows) > before, (
        "the export produced a file but no audit row — it cannot be attributed "
        "to anyone, which is the whole of R-12"
    )
    assert all(org_id == matrix.world.org_a.id for org_id, _ in rows), (
        "an export audit row is attributed to the wrong organization"
    )


@pytest.mark.asyncio
async def test_both_orgs_export_only_their_own(matrix):
    a_name = matrix.world.account_a1.name
    b_name = matrix.world.account_b1.name

    ra = await matrix.client.get(
        "/api/v1/exports/accounts.csv", headers=matrix.headers("a")
    )
    rb = await matrix.client.get(
        "/api/v1/exports/accounts.csv", headers=matrix.headers("b")
    )
    assert ra.status_code == 200 and rb.status_code == 200

    a_body = ra.content.decode("utf-8", errors="replace")
    b_body = rb.content.decode("utf-8", errors="replace")

    assert a_name in a_body and b_name not in a_body, "org A's export is not clean"
    assert b_name in b_body and a_name not in b_body, "org B's export is not clean"


async def _make_opportunity(matrix, org_key: str, amount: int) -> None:
    from datetime import UTC, datetime

    from src.models.opportunity import Opportunity, OppStage
    from src.models.service_offering import ServiceOffering

    w = matrix.world
    org = w.org_a if org_key == "a" else w.org_b
    account = w.account_a1 if org_key == "a" else w.account_b1
    region = w.region_a1 if org_key == "a" else w.region_b1
    owner = matrix.users[org_key]

    offering = ServiceOffering(
        org_id=org.id, name="Agg", code=f"AGG{uuid.uuid4().hex[:4].upper()}"
    )
    _session(matrix).add(offering)
    await _session(matrix).flush()

    from src.models.opportunity import CloseOutcome

    now = datetime.now(UTC)
    _session(matrix).add(Opportunity(
        org_id=org.id,
        short_id=f"AGG-{uuid.uuid4().hex[:6].upper()}",
        name=f"Aggregate probe {uuid.uuid4().hex[:6]}",
        account_id=account.id, region_id=region.id,
        service_offering_id=offering.id, owner_user_id=owner.id,
        stage=OppStage.CLOSING, tcv_currency="USD", tcv_amount=amount,
        close_outcome=CloseOutcome.WON, close_outcome_at=now,
        stage_changed_at=now,
    ))
    await _session(matrix).flush()


def _totals(payload: dict) -> dict:
    return {
        k: str(v) for k, v in payload.items()
        if k.endswith("_total") or k.endswith("_pct")
    }


@pytest.mark.asyncio
async def test_another_orgs_pipeline_does_not_move_this_orgs_numbers(matrix):
    first = await matrix.client.get(
        "/api/v1/reports/bob-cockpit", headers=matrix.headers("a")
    )
    assert first.status_code == 200, first.text[:300]
    before = _totals(first.json())
    assert before, "the cockpit returned no totals; this test would prove nothing"

    await _make_opportunity(matrix, "b", amount=9_876_543)

    second = await matrix.client.get(
        "/api/v1/reports/bob-cockpit", headers=matrix.headers("a")
    )
    assert second.status_code == 200
    after = _totals(second.json())

    moved = {k: (before[k], after[k]) for k in before if before[k] != after.get(k)}
    assert not moved, (
        "org B's pipeline changed org A's Book of Business figures — "
        f"an aggregate is missing its org predicate: {moved}"
    )


@pytest.mark.asyncio
async def test_but_this_orgs_own_pipeline_does_move_them(matrix):
    first = await matrix.client.get(
        "/api/v1/reports/bob-cockpit", headers=matrix.headers("a")
    )
    before = _totals(first.json())

    await _make_opportunity(matrix, "a", amount=4_242_424)

    second = await matrix.client.get(
        "/api/v1/reports/bob-cockpit", headers=matrix.headers("a")
    )
    after = _totals(second.json())

    assert before != after, (
        "adding a deal worth 4,242,424 to org A changed none of its own Book "
        "of Business figures. The metric is not live, so the isolation test "
        "beside this one is measuring nothing."
    )


@pytest.mark.asyncio
async def test_a_staffmind_session_is_not_visible_to_the_other_org(matrix):
    created = await matrix.client.post(
        "/api/v1/ask-staffmind/sessions", headers=matrix.headers("b")
    )
    assert created.status_code in (200, 201), created.text[:300]
    foreign_id = created.json()["id"]

    listed = await matrix.client.get(
        "/api/v1/ask-staffmind/sessions", headers=matrix.headers("a")
    )
    assert listed.status_code == 200
    ids = {str(row["id"]) for row in _rows(listed.json())}
    assert str(foreign_id) not in ids, (
        "org A's session list contains a conversation belonging to org B"
    )


@pytest.mark.asyncio
async def test_reading_another_orgs_conversation_is_refused(matrix):
    created = await matrix.client.post(
        "/api/v1/ask-staffmind/sessions", headers=matrix.headers("b")
    )
    foreign_id = created.json()["id"]

    r = await matrix.client.get(
        f"/api/v1/ask-staffmind/sessions/{foreign_id}/messages",
        headers=matrix.headers("a"),
    )
    assert r.status_code in (403, 404), (
        f"org A read org B's conversation transcript: {r.status_code}"
    )


@pytest.mark.asyncio
async def test_deleting_another_orgs_conversation_is_refused_and_does_nothing(
    matrix,
):
    from src.models.staffmind_session import StaffMindSession

    created = await matrix.client.post(
        "/api/v1/ask-staffmind/sessions", headers=matrix.headers("b")
    )
    foreign_id = uuid.UUID(str(created.json()["id"]))

    r = await matrix.client.delete(
        f"/api/v1/ask-staffmind/sessions/{foreign_id}", headers=matrix.headers("a")
    )
    assert r.status_code in (403, 404), r.status_code

    still_there = (
        await _session(matrix).execute(
            select(StaffMindSession).where(StaffMindSession.id == foreign_id)
        )
    ).scalar_one_or_none()
    assert still_there is not None, (
        "org A's refused delete removed org B's conversation anyway"
    )


def _session(matrix):
    from sqlalchemy.orm import object_session as _os

    return _os(matrix.world.org_a).sync_session if False else _SESSION_HOLDER[0]


_SESSION_HOLDER: list = [None]


@pytest_asyncio.fixture(autouse=True)
async def _hold_session(session):
    _SESSION_HOLDER[0] = session
    yield
    _SESSION_HOLDER[0] = None


def _rows(payload):
    if isinstance(payload, dict):
        for key in ("items", "results", "data", "rows"):
            if isinstance(payload.get(key), list):
                return payload[key]
        return []
    return payload if isinstance(payload, list) else []


async def _count_contacts(matrix, account_id) -> int:
    from sqlalchemy import func

    from src.models.contact import Contact

    return (
        await _session(matrix).execute(
            select(func.count()).select_from(Contact)
            .where(Contact.account_id == account_id)
        )
    ).scalar_one()


def func_count():
    return _sa_func.count()
