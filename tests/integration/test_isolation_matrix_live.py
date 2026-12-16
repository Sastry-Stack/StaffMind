"""The isolation matrix: org A driven against org B's data, over real HTTP.

WHY THIS EXISTS AND WHY IT IS NOT THE EXISTING TESTS
----------------------------------------------------
Finding H-10: the tenancy tests this repository had asserted on SOURCE TEXT —
that a service module contains the string `apply_region_scope`. That tells you
a line was written. It does not tell you a request is scoped, it passes for a
route that was deleted, and it cannot see a route that was added.

These tests send real requests through the real application with a real signed
token, and assert on what comes back.

THE SHAPE OF EACH ASSERTION
---------------------------
  * reading another org's row answers **404, not 403** — a 403 confirms the row
    exists, which is itself the leak for anything with a guessable or
    enumerable id;
  * the refusal body does not echo the foreign row's name — a 404 that names
    what it is hiding has hidden nothing;
  * a list returns **zero** ids belonging to the other org, asserted as a set
    difference rather than a count, because equal counts prove nothing;
  * a write naming a foreign parent is refused **and leaves no row behind**.

Structural coverage — that every route is classified and every anonymous one
justified — is `tests/isolation/test_route_coverage.py`, which needs no
database and runs in seconds. This file is the half that proves behaviour.
"""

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


# --------------------------------------------------------------------- wiring


@pytest_asyncio.fixture
async def matrix(session, seeded_world):
    """Both organizations, each with a real user, a real token, and a client.

    The application's session dependency is overridden to the TEST session, so
    a request sees the fixture's uncommitted rows. That is safe: the fixture
    binds its session to a connection inside an outer transaction which is
    rolled back, so a `commit()` inside a request handler releases the inner
    transaction and still leaves nothing behind.
    """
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


# ------------------------------------------------- the negative defaults tier


@pytest.mark.asyncio
async def test_no_token_is_refused(matrix):
    """The cheapest possible leak, asserted first."""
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
    """A signed token is not a trusted one.

    The signature proves we issued it; it does not prove the organization in it
    still exists, or ever did. A handler that trusts `org_id` from the claims
    without checking would serve an empty tenant to anyone able to replay an
    old token after an org was archived.
    """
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
    """The operational case behind the cache-absence fix.

    Suspension through `org_lifecycle_service` writes a Redis key, and that
    path was always enforced. This is the other one: an operator running
    `UPDATE organizations SET status='suspended'` by hand, or a restore that
    brings back a row the cache never saw.

    Before the fix, `org_denied_reason` read a MISSING key as "no denial on
    file" and let the request through — so the suspension simply did not take
    effect. The cache now answers "what is this org's state" rather than "is a
    denial recorded", so a miss consults the database.
    """
    from src.core import tenant_state
    from src.models.organization import Organization

    org = matrix.world.org_a
    before = await matrix.client.get("/api/v1/accounts", headers=matrix.headers("a"))
    assert before.status_code == 200, "the control request must succeed first"

    # Suspend WITHOUT going through the service, so nothing writes the cache.
    org.status = "suspended"
    await _session(matrix).flush()
    tenant_state.clear_cache()
    await tenant_state.clear_org_state(org.id)

    after = await matrix.client.get("/api/v1/accounts", headers=matrix.headers("a"))
    assert after.status_code in (401, 403), (
        f"a suspended org was served {after.status_code}; the suspension did "
        "not reach the trust boundary"
    )

    # Restore, so the rollback is not the only thing keeping the world sane.
    org.status = "active"
    await _session(matrix).flush()
    tenant_state.clear_cache()
    assert Organization  # imported for the reader; the row above is the subject


# ------------------------------------------------------- the read tier (404)


@pytest.mark.asyncio
async def test_reading_another_orgs_account_answers_404_not_403(matrix):
    """THE test of this file.

    404 rather than 403 is not politeness. A 403 says "this exists and you may
    not have it", which for an enumerable id is a membership oracle: an
    attacker walks the id space and learns which accounts the other tenant
    holds without ever reading one.
    """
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
    """A 404 that names what it is hiding has hidden nothing."""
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
    """The control. Without it, a route that 404s for everyone would pass
    every assertion above."""
    r = await matrix.client.get(
        f"/api/v1/accounts/{matrix.world.account_a1.id}",
        headers=matrix.headers("a"),
    )
    assert r.status_code == 200, r.text[:300]


# ------------------------------------------------------- the list tier (sets)


@pytest.mark.asyncio
async def test_a_list_contains_no_ids_from_the_other_org(matrix):
    """A set difference, not a count.

    Equal counts prove nothing — two tenants with three accounts each would
    satisfy a count assertion while swapping their rows entirely.
    """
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
    """Isolation is not symmetric by default — it is two separate predicates,
    and a bug in either one is a leak. The B→A direction is asserted
    explicitly rather than assumed from A→B."""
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


# ------------------------------------------------------------- the write tier


@pytest.mark.asyncio
async def test_writing_against_another_orgs_account_is_refused_and_writes_nothing(
    matrix,
):
    """Refusal is half the assertion. The other half is that nothing was
    written — a handler that validates after inserting leaves the row behind
    and answers 403, which reads like a working control."""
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



# -------------------------------------------------- the entity tier (CRUD)
#
# Every tier above proves its shape on ACCOUNTS. This one asserts the same
# shapes hold for the other three business entities, because isolation is not
# one predicate — it is one predicate per service, and a service that forgot
# its `org_id` stays invisible until something asks it the question directly.
#
# They are driven together rather than assumed to behave alike, because they
# reach their tenant by three different routes: a contact inherits it through
# its account, a lead carries `org_id` AND a region FK, and an opportunity
# carries `org_id` plus three separate foreign keys that can each name another
# tenant's row.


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
    """One contact, one lead and one opportunity in EACH organization.

    `seeded_world` seeds accounts and nothing else, so without this every
    assertion in this tier would run against empty tables — the same vacuity
    the account list tests guard against with their `assert foreign` line.

    The rows are inserted DIRECTLY rather than through the create API. A
    seeding step that runs through the surface under test cannot tell
    "isolation holds" apart from "creation failed", so a broken endpoint would
    report as a green isolation result.

    Each row carries a high-entropy tag in its human-readable field. That is
    what makes the no-echo assertions mean anything: searching a refusal body
    for "Contact" would match the word in a schema name.
    """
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

        # A registered, active source for this org. The lead WRITE test below
        # posts a real payload, and an unregistered channel would make the
        # service refuse for a reason that has nothing to do with tenancy.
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
    """The account test's shape, asserted once per entity.

    404 rather than 403 for the same reason it matters on accounts: a 403 is a
    membership oracle. Opportunities make that concrete — they carry a
    SEQUENTIAL `short_id`, so a tenant able to tell "exists, forbidden" from
    "does not exist" can measure the other tenant's deal count without
    reading a single deal.
    """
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
    """A 404 that names what it is hiding has hidden nothing."""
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
    """The control. Without it, a route that 404s for EVERYONE — a typo in the
    path, a service raising on every read — satisfies both tests above."""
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
    """A set difference per entity, in BOTH directions.

    NAMED DISTINCTLY ON PURPOSE. The first draft of this reused the account
    tier's name, and in Python the later definition silently REPLACES the
    earlier one — the account list test would have stopped existing while the
    suite still reported green. `ruff` caught it as F811. A duplicate test
    name is not a style complaint; it is a deleted test.

    Both directions are driven rather than inferred, for the reason the
    account tier gives: isolation is two separate predicates — the scope
    applied to A's query and the scope applied to B's — and a bug in either
    one is a leak. Six cases here: three entities by two directions.
    """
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
    """C-10, finally asserted over HTTP — AND THE DEFECT IT FOUND.

    The finding was that inbound paths resolved a region BY CODE with no org
    predicate — "regions are global reference data", said the comment. Phase 11
    gave `regions` an `org_id` and hardened those call sites, but nothing until
    now drove the ORDINARY create endpoint with a foreign `region_id` and
    watched what came back.

    WHAT CAME BACK THE FIRST TIME WAS A 500 — FINDING R-1, now fixed. Written
    out, because it is the whole reason the matrix was extended past accounts:

      * `LeadService.create` guarded the account and the source channel, but
        its only region check was `if self.is_region_scoped and region_id !=
        self.actor.region_id`. That is the REGION layer, not the TENANT layer,
        and `is_region_scoped` excludes `org_admin`, `exec`, and since the
        2026-08-12 amendment `sales_rep` and `sales_manager` — so for the
        roles that do most of the writing the branch never ran and the region
        was never checked against the org at all.
      * The request reached the INSERT, where Phase 12's
        `fk_leads_region_same_org` refused it. DEFENCE IN DEPTH WORKED: no
        cross-tenant row was written. That composite FK had never before been
        observed doing the job it was added for.
      * But the caller got a 500 from an unhandled `IntegrityError`, and the
        request transaction aborted, taking any other write in the handler
        with it. A tenancy refusal must be a 4xx the caller can act on.

    The fix is `TenantScopedService.assert_region_in_org`, applied at the ten
    write sites across four services that accept a `region_id` — not only the
    three this test happened to probe. `users.region_id` was the worst of
    them: that service had no region guard of any kind, and the column feeds
    Iron Rule 4, so a wrong value there mis-scopes a person rather than
    mis-filing a record.

    Never reachable for Pinacca, which owns every region in a one-org
    deployment. It becomes reachable the day a second org exists, which is
    this programme's entire premise.

    The control runs FIRST with org A's OWN region, so a refusal below cannot
    be blamed on a bad source channel, a short subject or a missing field: the
    same shape of payload has just been accepted.

    THE SUBJECTS DIFFER, AND THAT IS NOT COSMETIC. The first draft reused one
    payload and only swapped the region — and the probe came back 409, which
    passes a naive `status_code != 201` check while proving nothing. Leads
    carry an org-scoped duplicate-SUBJECT guard, so the control had taken the
    name and the probe was refused for being a duplicate before the region was
    ever examined. A test that cannot distinguish "the region was rejected"
    from "the subject was taken" is not evidence of isolation.

    So the only difference that can *earn a refusal* is the region, and the
    row count is checked afterwards, because a 4xx returned after an insert
    looks exactly like a working control.
    """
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
    """Refusal is half the assertion; the other half is that no row was left.

    A handler that validates AFTER inserting answers 403 and reads like a
    working control, which is why the count on org B's account is taken before
    and after rather than trusting the status code alone.
    """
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
    """Destruction is the half that gets forgotten.

    These are SOFT deletes (CLAUDE.md rule 13), so a refusal that ran anyway
    would answer 404 and leave a row that is merely INVISIBLE to its owner —
    a successful cross-tenant write wearing the costume of a correct refusal.
    The row is therefore read back and its delete flag inspected, rather than
    counted.

    Contacts are absent from this parametrisation because the API has no
    single-record DELETE for them. That is an honest gap, not an untested one:
    their destructive surface is `/contacts/bulk-delete`, which belongs to
    ISO-06.
    """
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


# --------------------------------------------------- the bulk tier (ISO-06)
#
# ISO-06: a batch mixing two tenants is rejected IN FULL. Nine routes take a
# list of ids, and before this they silently dropped whatever the actor could
# not see and applied the rest — so a request naming fifty rows could change
# forty-seven of them and report a number, with no way for the caller to learn
# which three were skipped or why.
#
# That was never a leak. The count only ever counted the actor's OWN flipped
# rows, so it told them nothing about the other tenant. What it was, was a
# half-applied batch, which is the thing ISO-06 exists to forbid.
#
# The fix is scoped to the TENANT layer on purpose. The region and
# restricted-partner layers still skip silently, because those are reachable
# inside one organization — a partner's allow-list can change between the page
# loading and the user pressing the button — and refusing there would be a
# regression for the tenant this work is meant not to disturb.


_BULK_PATHS = {
    "accounts": "/api/v1/accounts",
    "contacts": "/api/v1/contacts",
    "leads": "/api/v1/leads",
    "opportunities": "/api/v1/opportunities",
}


def _bulk_body(entity: str, ids: list[str]) -> dict:
    """The id field is named per entity — contacts went its own way."""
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
    """THE ISO-06 test, and the word that matters is IN FULL.

    A status-code assertion alone would pass against the old behaviour in one
    of its worst shapes: a handler that deletes everything it can see and THEN
    notices the stray id would answer 4xx while having already destroyed the
    caller's own rows. So the refusal is checked, and then the actor's OWN row
    is read back and asserted untouched. The second half is the test.
    """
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
    """A refusal that echoes the id it rejected confirms the row exists.

    The message carries a COUNT — "1 of 2 ... were not found" — which a real
    user can act on and an attacker cannot: a foreign id and an invented one
    produce the same sentence, so nothing distinguishes "that belongs to
    someone else" from "that was never real".
    """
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
    """The control, and it is not optional.

    Every assertion above is satisfied by a guard that refuses EVERYTHING.
    This is what separates "mixed batches are rejected" from "bulk delete is
    broken", and it is the test that would catch the guard being wired with
    the wrong model or the wrong id field.
    """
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
    """THE REGRESSION GUARD FOR THE DESIGN CHOICE, and the reason the guard
    omits an `is_deleted` filter.

    The obvious implementation — "refuse anything the scoped fetch cannot
    reach" — would break a real workflow that has nothing to do with tenancy:
    a user selects fifty rows, a colleague deletes one, and the whole batch
    now fails. `test_bulk_lifecycle_live.py` already asserts the no-op
    (`bulk_soft_delete(ids) == 0` on a second call); this asserts it over
    HTTP, next to the guard that could take it away.

    Deleted rows still resolve under the ORG predicate, which is why the
    stale selection survives.
    """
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
    """The replacement for a generic check the sweep had to switch off.

    `DELETE /saved-views/{id}` is idempotent by design — it answers 200 with
    `{"removed": 0}` rather than 404, which is correct for an idempotent
    operation and which also makes `test_isolation_sweep_live` unable to tell
    a correct no-op apart from a successful cross-tenant delete. So it is
    allowlisted there, and the question the sweep can no longer ask is asked
    here instead.

    An allowlist entry that only silences a finding is how a real one gets
    lost. This is the half that keeps it honest.

    Saved views are one of the few HARD deletes in the product (rule 13
    protects business records; a personal shortcut is not one), so there is no
    recycle bin behind this. If it goes, it is gone.
    """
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


# ------------------------------------------------- the export tier (ISO-07)
#
# Exports rank above the screens for one reason: a file leaves the building.
# A row shown on the wrong dashboard is recoverable; a spreadsheet already in
# someone's inbox is not. ISO-07 therefore asks two separate things of an
# export — that it contains ONE tenant, and that it can be attributed to that
# tenant afterwards.


@pytest.mark.asyncio
async def test_an_export_contains_no_rows_from_the_other_org(matrix):
    """Content, asserted against the bytes rather than against a parsed model.

    The export path is "the list route, rendered" — the same router function
    the grid calls — so filter parity is meant to be structural. This checks
    the property that claim exists to deliver, by looking for the other
    tenant's data in the file itself.

    A distinctive name is planted first: searching the body for a value that
    could occur by chance would make a pass meaningless.
    """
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
    """ISO-07's second half, and R-12's insider-exfiltration control.

    `ExportService.render` writes an `export.generated` audit row inside the
    request transaction — no audit, no download. That row is what makes a file
    traceable after it has left, which a filename timestamp cannot do.
    """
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
    """The reverse direction, and the control that makes the first test mean
    something: each org's file must contain its own row and not the other's."""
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



# ------------------------------------- the aggregate tier (reports, revenue)
#
# These need a DIFFERENT assertion from the entity routes above. A list can be
# checked for foreign ids; an aggregate has none — it is a single number, and a
# leak shows up as that number being too large. So the test is differential:
# record it, change the OTHER org's data, and assert it did not move.
#
# The second half matters as much as the first. A metric that is broken, or
# always zero, satisfies "it did not move" perfectly. So each test also proves
# the number DOES respond to its own org's data, which is what makes the
# isolation assertion mean something.


async def _make_opportunity(matrix, org_key: str, amount: int) -> None:
    """One deal of a known value, for the org named."""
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

    # WON, and closed inside the current fiscal year.
    #
    # A bare qualifying opportunity moves nothing: `cumulative_forecast` counts
    # `close_outcome IN (WON, WON_PROVISIONAL)` with `close_outcome_at` inside
    # the fiscal window, so a pipeline row with neither contributes to no
    # total. The first version of this helper created exactly that, and the
    # control test below correctly reported the metric as dead — which is what
    # the control is for.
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
    """The money figures from the cockpit, as comparable strings."""
    return {
        k: str(v) for k, v in payload.items()
        if k.endswith("_total") or k.endswith("_pct")
    }


@pytest.mark.asyncio
async def test_another_orgs_pipeline_does_not_move_this_orgs_numbers(matrix):
    """THE aggregate test.

    `/reports/bob-cockpit` is the Book of Business headline — target, forecast,
    won, actuals, gap. Every figure is a full-population SQL aggregate, which
    is precisely where one missing `org_id` predicate disappears: the number is
    simply larger, and nothing about the response looks wrong.
    """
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
    """The control, and the reason the test above is not vacuous.

    A cockpit that returned constants — or zeros, or an error body with no
    `_total` keys — would satisfy "nothing moved" perfectly while measuring
    nothing at all.
    """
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



# ------------------------------------------------ StaffMind tier (AI surface)
#
# StaffMind is the surface where a leak would be hardest to SEE. Everywhere else a
# breach is a row with an id in a response body; here it is a sentence. The
# assistant retrieves rows and narrates them, so a missing predicate surfaces
# as prose mentioning a deal that belongs to someone else — nothing a schema
# check would catch.
#
# CLAUDE.md's rule is that StaffMind composes existing tenant-scoped services and
# adds no store of its own, so the retrieval should be scoped by construction.
# These tests check the conversation itself, which is StaffMind's own data and the
# part that is NOT inherited from another service.


@pytest.mark.asyncio
async def test_a_staffmind_session_is_not_visible_to_the_other_org(matrix):
    """A conversation is as private as the records it discusses.

    Transcripts hold the user's questions and the assistant's answers over
    their own book — so a readable session is a readable summary of someone
    else's pipeline, without ever touching the pipeline itself.
    """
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
    """Destruction is the half people forget to test.

    A refusal that still deleted the row would answer 404 and look correct —
    so the row is read back afterwards rather than trusting the status code.
    """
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


# ----------------------------------------------------------------- helpers


def _session(matrix):
    """The test session, reached through the fixture world."""
    from sqlalchemy.orm import object_session as _os

    return _os(matrix.world.org_a).sync_session if False else _SESSION_HOLDER[0]


_SESSION_HOLDER: list = [None]


@pytest_asyncio.fixture(autouse=True)
async def _hold_session(session):
    """Make the test session reachable from helpers without threading it
    through every signature."""
    _SESSION_HOLDER[0] = session
    yield
    _SESSION_HOLDER[0] = None


def _rows(payload):
    """List endpoints return either a bare list or `{items: [...]}`."""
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
    """`func.count()` without shadowing the module-level `select` import."""
    return _sa_func.count()
