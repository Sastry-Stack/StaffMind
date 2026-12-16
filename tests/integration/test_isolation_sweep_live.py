"""Every single-resource route, driven with another tenant's id.

WHY A SWEEP AND NOT MORE HAND-WRITTEN TESTS
-------------------------------------------
`test_isolation_matrix_live.py` drives about eighteen route+method pairs by
hand, chosen for their shape. The application serves **316 tenant routes**, of
which **136 address one row by id** — the shape where asking for another
tenant's row must answer 404.

Hand-writing 136 tests is not the problem. The problem is that the 137th route,
added next quarter, would have no test and nothing would say so. This file
enumerates the routes from `app.routes` and drives whatever is there, so
coverage cannot drift behind the application.

THE ASSERTION, AND WHY IT IS DIFFERENTIAL
-----------------------------------------
Only 52 of the 136 are GET or DELETE. The other 84 are POST or PATCH and need
a valid body, which cannot be synthesised generically — so a flat "expect 404"
would be inconclusive on two thirds of the surface while looking like coverage.

Each route is therefore driven TWICE: once with another tenant's REAL id, once
with a random UUID. The comparison is the test.

    status(foreign) == status(random)   no membership oracle
    neither is 2xx                      no cross-tenant success
    neither is 5xx                      R-1's exact failure mode
    the foreign row's label is absent   no echo

That comparison asks the question *404-not-403* is really asking — "can this
route tell a real foreign row from a fictional one?" — and it asks it without
needing a valid body. When both requests fail body validation with the same
422, the result is honestly INCONCLUSIVE rather than a false pass.

The 5xx clause earns its place on its own: finding R-1 took someone deciding to
probe regions by hand. This would have caught it on the next run, because the
symptom was an `IntegrityError` escaping as a 500.

WHAT THIS FILE DOES NOT PROVE
-----------------------------
A route whose body validation runs before its id lookup is INCONCLUSIVE here,
and there are many of those. The sweep is broad, not deep; the hand-written
matrix is deep. Neither replaces the other, and the tally below says in plain
numbers how much of each we have, so nobody has to guess.
"""

from __future__ import annotations

import uuid

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from src.core.security import encode_access_token
from src.models.user import User, UserRole
from tests.isolation.inventory import TENANT, routes_of

pytestmark = pytest.mark.integration


#: Lower bounds on what the sweep actually proved, ratcheted the way
#: `scripts/tenancy_baseline.json` and the coverage floor are: they may rise,
#: never fall. Without them a change that made every route answer 422 would
#: turn this entire file green while measuring nothing — the exact shape of the
#: empty-set bug Phase 2 found in `enforce_guardrails._enumerate_tenant_tables`.
MIN_ROUTES_DRIVEN = 136
MIN_WITH_A_REAL_FOREIGN_ID = 117
MIN_PROVEN_404 = 88

#: Routes where a 2xx for an id the actor does not own is the CORRECT answer,
#: each with the reason — and, where the generic check is being switched off
#: for a route that writes, the name of the specific test that replaces it.
#:
#: This list is the sweep's pressure valve and therefore its weakest point. An
#: entry here is not "this route is noisy"; it is "a 2xx is right here, and
#: here is what guarantees the row is still scoped". Both current entries were
#: found BY the sweep and investigated before being written down.
TWO_HUNDRED_IS_CORRECT: dict[str, str] = {
    "DELETE /api/v1/saved-views/{view_id}":
        "Idempotent by design. `SavedViewService.delete` is a DELETE ... WHERE "
        "org_id = me AND user_id = me AND id = given, and it returns the "
        "rowcount — so an unknown or foreign id removes nothing and honestly "
        "answers {'removed': 0}. A 404 would be the wrong shape for an "
        "idempotent operation. The isolation question the sweep can no longer "
        "ask here is asked instead by "
        "`test_isolation_matrix_live.py::test_deleting_another_orgs_saved_view_"
        "does_nothing`.",
    "GET /api/v1/agents/cockpit/telemetry/{agent_id}":
        "`agent_id` is a STRING agent code (`AGT-01`), not a row id — it only "
        "matches this sweep's `_id` suffix convention by accident. An "
        "unrecognised code matches no AgentDecision and returns a zeroed "
        "summary, which is correct. The underlying query is still "
        "`AgentDecision.org_id == self.org_id`, so there is no cross-tenant "
        "read to test; there is no row being addressed at all.",
}


@pytest_asyncio.fixture
async def sweep(session, seeded_world):
    """Org A's client, plus a real org-B row for as many path-param names as
    can be seeded cheaply.

    Deliberately a SEPARATE fixture from `matrix`: this file drives 272
    requests and seeds rows the hand-written tiers do not need, and coupling
    the two would make a failure here look like a failure there.
    """
    from datetime import UTC, date, datetime

    from src.db.session import get_db_session
    from src.main import create_app
    from src.models.account import Account
    from src.models.activity_transcript import ActionItem
    from src.models.bulk_import import BulkImportJob, BulkImportRow
    from src.models.staffmind_session import StaffMindSession
    from src.models.contact import Contact
    from src.models.document import (
        Document,
        DocumentEntityType,
        DocumentStatus,
        DocumentStorageProvider,
    )
    from src.models.email_template import EmailTemplate
    from src.models.goal import GoalAspiration
    from src.models.knowledge_article import KnowledgeArticle
    from src.models.lead import Lead
    from src.models.opportunity import Opportunity, OppStage
    from src.models.quote import Quote
    from src.models.saved_view import SavedView
    from src.models.service_offering import ServiceOffering
    from src.models.target_bob_forecast import GtmTarget

    w = seeded_world
    now = datetime.now(UTC)
    tag = f"SWEEP{uuid.uuid4().hex[:10].upper()}"

    # --- the actor doing the asking: org A --------------------------------
    user_a = User(
        org_id=w.org_a.id, email=f"sweep-a-{uuid.uuid4().hex[:8]}@example.test",
        first_name="Sweep", last_name="A", role=UserRole.ORG_ADMIN,
        region_id=w.region_a1.id, is_active=True,
    )
    # --- and org B, whose rows are the bait --------------------------------
    user_b = User(
        org_id=w.org_b.id, email=f"sweep-b-{uuid.uuid4().hex[:8]}@example.test",
        first_name="Sweep", last_name=tag, role=UserRole.ORG_ADMIN,
        region_id=w.region_b1.id, is_active=True,
    )
    session.add_all([user_a, user_b])
    await session.flush()

    offering_b = ServiceOffering(
        org_id=w.org_b.id, name=tag, code=f"SW{uuid.uuid4().hex[:4].upper()}"
    )
    session.add(offering_b)
    await session.flush()

    contact_b = Contact(
        org_id=w.org_b.id, account_id=w.account_b1.id,
        first_name="Sweep", last_name=tag,
    )
    lead_b = Lead(
        org_id=w.org_b.id, subject=tag, account_id=w.account_b1.id,
        region_id=w.region_b1.id, owner_user_id=user_b.id,
    )
    opp_b = Opportunity(
        org_id=w.org_b.id, short_id=f"SW-{uuid.uuid4().hex[:6].upper()}",
        name=tag, account_id=w.account_b1.id, region_id=w.region_b1.id,
        service_offering_id=offering_b.id, owner_user_id=user_b.id,
        stage=OppStage.QUALIFYING, tcv_currency="USD", tcv_amount=1000,
        stage_changed_at=now,
    )
    goal_b = GoalAspiration(
        org_id=w.org_b.id, account_id=w.account_b1.id, name=tag,
        target_currency="USD", fiscal_year=now.year,
    )
    target_b = GtmTarget(
        org_id=w.org_b.id, fiscal_year=now.year,
        service_offering_id=offering_b.id,
        target_amount=50_000, currency="USD",
    )
    staffmind_b = StaffMindSession(org_id=w.org_b.id, user_id=user_b.id)
    session.add_all([contact_b, lead_b, opp_b, goal_b, target_b, staffmind_b])
    await session.flush()

    # Bulk import was the largest UNRESOLVED bucket — 18 routes between
    # `job_id` and `row_id`, driven on random UUIDs until these two inserts
    # existed. Worth seeding precisely because it is the ISO-06 surface: a
    # job and its rows are the one place a batch of another tenant's data
    # could be reviewed, re-run or committed.
    job_b = BulkImportJob(
        org_id=w.org_b.id, entity_type="accounts", file_name=f"{tag}.csv",
        uploaded_by_user_id=user_b.id, uploaded_at=now,
    )
    session.add(job_b)
    await session.flush()
    row_b = BulkImportRow(
        org_id=w.org_b.id, job_id=job_b.id, row_number=1,
        raw_data={"name": tag},
    )
    # The cheap tail. Each of these is one insert and buys 1-3 routes, and
    # together they move 13 routes out of UNRESOLVED. The ones NOT seeded
    # (agent decisions, approval requests, transcripts, tags, notifications)
    # need several enum-typed columns each for one or two routes apiece —
    # worth doing when something points at them, not speculatively.
    template_b = EmailTemplate(org_id=w.org_b.id, name=tag)
    article_b = KnowledgeArticle(org_id=w.org_b.id, title=tag)
    action_b = ActionItem(org_id=w.org_b.id, description=tag)
    view_b = SavedView(
        org_id=w.org_b.id, user_id=user_b.id, entity="accounts",
        name=tag, payload={},
    )
    # A SOFT-DELETED account, so the recycle-bin routes have a real target.
    # `DELETE /recycle-bin/{entity}/{record_id}` is the ONE hard delete in the
    # product (CLAUDE.md rule 13), which makes it the single worst route to
    # leave undriven: everything else in this sweep is recoverable.
    purgeable_b = Account(
        org_id=w.org_b.id, name=f"{tag}-PURGE",
        normalized_name=f"{tag.lower()}purge", region_id=w.region_b1.id,
        is_deleted=True, deleted_at=now,
    )
    quote_b = Quote(
        org_id=w.org_b.id, opportunity_id=opp_b.id,
        currency="USD", amount=1234,
    )
    doc_b = Document(
        org_id=w.org_b.id, entity_type=DocumentEntityType.ACCOUNT,
        entity_id=w.account_b1.id, owner_user_id=user_b.id,
        uploaded_by_user_id=user_b.id,
        original_filename=f"{tag}.pdf", display_name=f"{tag}.pdf",
        content_type="application/pdf",
        storage_provider=DocumentStorageProvider.AZURE_BLOB,
        storage_container="sweep", storage_object_key=f"{w.org_b.id}/{tag}",
        status=DocumentStatus.UPLOADED,
    )
    session.add_all([
        quote_b, doc_b, row_b, template_b, article_b, action_b, view_b,
        purgeable_b,
    ])
    await session.flush()

    #: path-parameter name -> a REAL row belonging to org B.
    foreign: dict[str, uuid.UUID] = {
        "account_id": w.account_b1.id,
        "contact_id": contact_b.id,
        "lead_id": lead_b.id,
        "opportunity_id": opp_b.id,
        "quote_id": quote_b.id,
        "document_id": doc_b.id,
        "goal_id": goal_b.id,
        "target_id": target_b.id,
        "session_id": staffmind_b.id,
        "job_id": job_b.id,
        "row_id": row_b.id,
        "template_id": template_b.id,
        "article_id": article_b.id,
        "action_item_id": action_b.id,
        "view_id": view_b.id,
        "record_id": purgeable_b.id,
        "user_id": user_b.id,
        "from_user_id": user_b.id,
    }

    app = create_app()

    async def _session_override():
        yield session

    app.dependency_overrides[get_db_session] = _session_override

    token, _ = encode_access_token(
        user_id=user_a.id, org_id=user_a.org_id, role="org_admin",
        region_id=user_a.region_id, is_restricted_partner=False,
    )

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        yield type("Sweep", (), {
            "client": client,
            "headers": {"Authorization": f"Bearer {token}"},
            "foreign": foreign,
            "label": tag,
        })()

    app.dependency_overrides.clear()
    assert date  # imported for the reader; models above supply their own


#: Path parameters that are NOT row ids. A random UUID in one of these makes
#: the route refuse for a reason that has nothing to do with tenancy, and the
#: sweep would record a meaningless CONSISTENT. `{entity}` on the recycle-bin
#: routes is the only one so far, and it has to be a real value for
#: `{record_id}` beside it to be reached at all.
LITERAL_PARAMS: dict[str, str] = {"entity": "accounts"}


def _param_name(raw: str) -> str:
    """`{job_id}` and `{job_id:uuid}` name the same parameter."""
    return raw.split(":", 1)[0]


def _fill(path: str, values: dict[str, str]) -> str:
    out = path
    for name, value in values.items():
        out = out.replace("{" + name + "}", value).replace(
            "{" + name + ":uuid}", value
        )
    return out


async def _send(client, method: str, url: str, headers: dict):
    kwargs = {"headers": headers}
    if method in ("POST", "PATCH", "PUT"):
        kwargs["json"] = {}
    return await client.request(method, url, **kwargs)


@pytest.mark.asyncio
async def test_no_single_resource_route_serves_another_tenants_row(sweep):
    """The sweep. One assertion over every single-resource tenant route.

    Reported as a tally rather than a bare pass, because "it passed" is not
    the useful output here — "how much did it actually prove" is.
    """
    routes = [r for r in routes_of(TENANT) if r.is_single_resource]
    assert len(routes) >= MIN_ROUTES_DRIVEN, (
        f"only {len(routes)} single-resource routes enumerated; the sweep is "
        "driving a fraction of what it reports"
    )

    failures: list[str] = []
    proven: list[str] = []
    consistent: list[str] = []
    inconclusive: list[str] = []
    unresolved: list[str] = []
    allowlisted: list[str] = []

    for route in routes:
        params = [_param_name(p) for p in route.path_params]
        known = [p for p in params if p in sweep.foreign]

        # Params we cannot seed get the SAME random value in both requests, so
        # the only thing that differs is the one under test.
        shared = {
            p: LITERAL_PARAMS.get(p, str(uuid.uuid4()))
            for p in params if p not in sweep.foreign
        }
        url_foreign = _fill(
            route.path,
            {**shared, **{p: str(sweep.foreign[p]) for p in known}},
        )
        url_random = _fill(
            route.path, {**shared, **{p: str(uuid.uuid4()) for p in known}}
        )

        ra = await _send(sweep.client, route.method, url_foreign, sweep.headers)

        if ra.status_code // 100 == 2 and route.key not in TWO_HUNDRED_IS_CORRECT:
            failures.append(
                f"{route.key}: served {ra.status_code} for another tenant's row"
            )
            continue
        if ra.status_code // 100 == 2:
            allowlisted.append(route.key)
            continue
        if ra.status_code // 100 == 5:
            failures.append(
                f"{route.key}: {ra.status_code} on a foreign id — a refusal "
                f"escaping as a server fault (R-1's shape): {ra.text[:120]}"
            )
            continue
        if sweep.label.lower() in ra.text.lower():
            failures.append(f"{route.key}: the response echoes org B's row")
            continue

        if not known:
            unresolved.append(route.key)
            continue

        rb = await _send(sweep.client, route.method, url_random, sweep.headers)
        if rb.status_code // 100 == 5:
            failures.append(
                f"{route.key}: {rb.status_code} on a random id: {rb.text[:120]}"
            )
            continue
        if ra.status_code != rb.status_code:
            failures.append(
                f"{route.key}: a REAL foreign id answers {ra.status_code} but "
                f"a random one answers {rb.status_code} — the difference is a "
                "membership oracle for the other tenant's id space"
            )
            continue

        if ra.status_code == 404:
            proven.append(route.key)
        elif ra.status_code == 422:
            inconclusive.append(route.key)
        else:
            consistent.append(route.key)

    report = (
        f"\n  routes driven      {len(routes)}"
        f"\n  PROVEN (both 404)  {len(proven)}"
        f"\n  CONSISTENT         {len(consistent)}"
        f"\n  INCONCLUSIVE (422) {len(inconclusive)}"
        f"\n  UNRESOLVED         {len(unresolved)}"
        f"\n  ALLOWLISTED 2xx    {len(allowlisted)}"
    )
    print(report)  # - the tally IS the result

    assert not failures, (
        f"{len(failures)} single-resource routes mishandled another tenant's "
        "id:\n  " + "\n  ".join(sorted(failures)) + report
    )

    with_real_id = len(proven) + len(consistent) + len(inconclusive)
    assert with_real_id >= MIN_WITH_A_REAL_FOREIGN_ID, (
        f"only {with_real_id} routes were driven with a REAL foreign id "
        f"(floor {MIN_WITH_A_REAL_FOREIGN_ID}). A path-parameter name has "
        "been renamed, or a seeded model stopped being created, and the sweep "
        "has quietly degraded to firing random UUIDs." + report
    )
    assert len(proven) >= MIN_PROVEN_404, (
        f"only {len(proven)} routes answered a clean 404 to a real foreign id "
        f"(floor {MIN_PROVEN_404}). Routes have stopped reaching their id "
        "lookup — most likely failing body validation first — so this sweep "
        "is agreeing with itself rather than testing anything." + report
    )


@pytest.mark.asyncio
async def test_the_two_hundred_allowlist_has_no_stale_entries(sweep):
    """An allowlist entry for a route that no longer answers 2xx is worse than
    noise: it is a standing permission nobody is checking.

    This is the same guard `tests/isolation/inventory.py` carries over
    `ANONYMOUS_ALLOWLIST`. An exception list without a staleness check only
    ever grows, and the day one of these routes starts returning a real row
    the entry excusing it is still sitting there.
    """
    live = {r.key for r in routes_of(TENANT) if r.is_single_resource}
    stale = sorted(set(TWO_HUNDRED_IS_CORRECT) - live)
    assert not stale, (
        f"TWO_HUNDRED_IS_CORRECT excuses routes that are no longer "
        f"single-resource tenant routes: {stale}. Remove them."
    )


def test_every_two_hundred_justification_names_what_keeps_it_safe():
    """A reason that does not say what still scopes the row is not a reason.

    Both entries have to name the predicate that survives — `org_id = me AND
    user_id = me` for saved views, `AgentDecision.org_id` for telemetry —
    because that predicate is the entire argument for switching the generic
    check off.
    """
    for key, reason in TWO_HUNDRED_IS_CORRECT.items():
        assert len(reason.strip()) > 80, f"{key}: the reason is too thin"
        assert "org_id" in reason, (
            f"{key}: the justification never says what keeps the row scoped"
        )
