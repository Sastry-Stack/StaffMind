"""Per-column text filters narrow ONE column — the thing `q` cannot do.

The header funnel on a text column has to mean "this column contains X". The
toolbar keyword box (`q`) deliberately means something else: for opportunities
it spans name, deal id AND account at once. Both are useful; they are not
interchangeable, and a funnel sitting in the Account header that quietly
behaved like `q` would be lying about what it filters.

So the assertion that matters here is not "it filters" — it is that
`account_contains` does NOT match a deal whose NAME contains the text, which
is exactly the case `q` would return.
"""

from __future__ import annotations

import datetime as dt
import uuid

import pytest

from src.models.account import Account
from src.models.opportunity import Opportunity, OppStage
from src.services.base import ActorContext
from src.services.lead_service import LeadService
from src.services.opportunity_service import OpportunityService

pytestmark = pytest.mark.integration


def _actor(w) -> ActorContext:
    u = w.user_exec_a
    return ActorContext(
        org_id=u.org_id, user_id=u.id, role="org_admin",
        region_id=u.region_id, is_restricted_partner=False,
    )


async def _offering(session, w):
    from src.models.service_offering import ServiceOffering

    off = ServiceOffering(
        org_id=w.org_a.id, name="Cloud", code=f"C-{uuid.uuid4().hex[:5]}",
    )
    session.add(off)
    await session.flush()
    return off


async def _account(session, w, name: str) -> Account:
    a = Account(
        org_id=w.org_a.id, name=name, region_id=w.region_a1.id,
        # NOT NULL, normally derived by AccountService.create. These rows are
        # built directly so the test controls the exact display name it then
        # filters on; the normalized form plays no part in that.
        normalized_name=name.lower().replace(" ", ""),
        owner_user_id=w.user_exec_a.id,
    )
    session.add(a)
    await session.flush()
    return a


async def _opp(session, w, *, name: str, account: Account) -> Opportunity:
    off = await _offering(session, w)
    o = Opportunity(
        org_id=w.org_a.id, account_id=account.id,
        short_id=f"OPP-{uuid.uuid4().hex[:6].upper()}",
        name=name, owner_user_id=w.user_exec_a.id, region_id=w.region_a1.id,
        service_offering_id=off.id, stage=OppStage.QUALIFYING,
        stage_changed_at=dt.datetime.now(dt.UTC),
        tcv_amount=1000, tcv_currency="USD",
    )
    session.add(o)
    await session.flush()
    return o


@pytest.mark.asyncio
async def test_name_contains_narrows_the_name_column_only(session, seeded_world):
    w = seeded_world
    svc = OpportunityService(session, _actor(w))
    tag = uuid.uuid4().hex[:8]

    acct_plain = await _account(session, w, f"Plain Co {tag}")
    acct_named = await _account(session, w, f"Zenith {tag} Industries")

    by_name = await _opp(session, w, name=f"Zenith {tag} migration", account=acct_plain)
    by_account = await _opp(session, w, name=f"Datacentre refresh {tag}", account=acct_named)

    items, _ = await svc.list(name_contains=f"Zenith {tag}", limit=100)
    ids = {o.id for o in items}

    assert by_name.id in ids
    assert by_account.id not in ids, (
        "name_contains matched a deal whose ACCOUNT carries the text — it is "
        "behaving like the cross-field keyword box, not like a column filter"
    )


@pytest.mark.asyncio
async def test_account_contains_narrows_the_account_column_only(session, seeded_world):
    """THE assertion, in the other direction."""
    w = seeded_world
    svc = OpportunityService(session, _actor(w))
    tag = uuid.uuid4().hex[:8]

    acct_plain = await _account(session, w, f"Plain Co {tag}")
    acct_named = await _account(session, w, f"Zenith {tag} Industries")

    by_name = await _opp(session, w, name=f"Zenith {tag} migration", account=acct_plain)
    by_account = await _opp(session, w, name=f"Datacentre refresh {tag}", account=acct_named)

    items, _ = await svc.list(account_contains=f"Zenith {tag}", limit=100)
    ids = {o.id for o in items}

    assert by_account.id in ids
    assert by_name.id not in ids, (
        "account_contains matched a deal whose NAME carries the text"
    )

    # And the contrast that makes the point: `q` returns BOTH, which is what
    # it is for and precisely why it cannot serve as a column filter.
    q_items, _ = await svc.list(q=f"Zenith {tag}", limit=100)
    q_ids = {o.id for o in q_items}
    assert {by_name.id, by_account.id} <= q_ids


@pytest.mark.asyncio
async def test_the_filters_compose_rather_than_replace(session, seeded_world):
    w = seeded_world
    svc = OpportunityService(session, _actor(w))
    tag = uuid.uuid4().hex[:8]

    acct = await _account(session, w, f"Contoso {tag}")
    other = await _account(session, w, f"Fabrikam {tag}")
    hit = await _opp(session, w, name=f"Alpha {tag}", account=acct)
    wrong_account = await _opp(session, w, name=f"Alpha {tag}", account=other)
    wrong_name = await _opp(session, w, name=f"Beta {tag}", account=acct)

    items, _ = await svc.list(
        name_contains=f"Alpha {tag}", account_contains=f"Contoso {tag}", limit=100,
    )
    ids = {o.id for o in items}
    assert hit.id in ids
    assert wrong_account.id not in ids
    assert wrong_name.id not in ids


@pytest.mark.asyncio
async def test_matching_is_case_insensitive_and_partial(session, seeded_world):
    w = seeded_world
    svc = OpportunityService(session, _actor(w))
    tag = uuid.uuid4().hex[:8]
    acct = await _account(session, w, f"Plain {tag}")
    o = await _opp(session, w, name=f"Northwind {tag} Rollout", account=acct)

    for probe in (f"northwind {tag}", f"NORTHWIND {tag}", tag):
        items, _ = await svc.list(name_contains=probe, limit=100)
        assert o.id in {x.id for x in items}, f"no match for {probe!r}"


@pytest.mark.asyncio
async def test_blank_is_not_a_filter(session, seeded_world):
    """An empty or whitespace value must not narrow to nothing — clearing the
    box has to restore the list, not empty it."""
    w = seeded_world
    svc = OpportunityService(session, _actor(w))
    acct = await _account(session, w, f"Plain {uuid.uuid4().hex[:6]}")
    await _opp(session, w, name="Anything", account=acct)

    _, base = await svc.list(limit=200)
    for blank in ("", "   ", None):
        _, n = await svc.list(name_contains=blank, limit=200)
        assert n == base, f"{blank!r} was treated as a filter"


@pytest.mark.asyncio
async def test_lead_account_filter_matches_both_company_shapes(session, seeded_world):
    """A lead is EITHER against an existing account OR a typed net-new company
    (rule 11). The Account column shows whichever it has, so a filter on that
    column that matched only one shape would hide half the leads that plainly
    satisfy it — and nothing on screen would explain why.
    """
    w = seeded_world
    from src.models.lead_source import LeadSource

    svc = LeadService(session, _actor(w))
    tag = uuid.uuid4().hex[:8]

    # The source channel is a per-org catalog row, not a free string.
    channel = f"ref{tag[:5]}"
    session.add(LeadSource(org_id=w.org_a.id, code=channel, label="Referral"))
    await session.flush()

    acct = await _account(session, w, f"Linked {tag} Ltd")
    linked = await svc.create(
        subject=f"Linked lead {tag}", source_channel=channel,
        region_id=w.region_a1.id, account_id=acct.id,
    )
    typed = await svc.create(
        subject=f"Typed lead {tag}", source_channel=channel,
        region_id=w.region_a1.id, company_name=f"Linked {tag} Ltd",
    )

    items, _ = await svc.list(account_contains=f"Linked {tag}", limit=100)
    ids = {x.id for x in items}
    assert linked.id in ids, "the linked-account lead was missed"
    assert typed.id in ids, "the typed net-new company lead was missed"


# ── Accounts and Contacts ───────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_account_name_filter_narrows_the_name_only(session, seeded_world):
    """`q` on accounts also matches the INDUSTRY, so a funnel in the Name
    column driven by it would return accounts whose name does not contain the
    text at all."""
    from src.services.account_service import AccountService

    w = seeded_world
    svc = AccountService(session, _actor(w))
    tag = uuid.uuid4().hex[:8]

    hit = await _account(session, w, f"Northwind {tag} Group")
    miss = await _account(session, w, f"Southbrook {tag} Ltd")

    items, _ = await svc.list(name_contains=f"Northwind {tag}", limit=200)
    ids = {a.id for a in items}
    assert hit.id in ids
    assert miss.id not in ids

    # Blank is not a filter — clearing the box restores the list.
    _, base = await svc.list(limit=200)
    _, blank = await svc.list(name_contains="   ", limit=200)
    assert blank == base


@pytest.mark.asyncio
async def test_contact_filters_narrow_one_column_each(session, seeded_world):
    """Name, email and account each narrow their own column.

    `q` spans first name, last name, email and title together, so a funnel in
    the Email header driven by it would match on somebody's title.
    """
    from src.models.contact import Contact
    from src.services.contact_service import ContactService

    w = seeded_world
    svc = ContactService(session, _actor(w))
    tag = uuid.uuid4().hex[:8]

    acct = await _account(session, w, f"Contoso {tag}")
    other = await _account(session, w, f"Fabrikam {tag}")

    def mk(first, last, email, account):
        c = Contact(
            org_id=w.org_a.id, account_id=account.id,
            first_name=first, last_name=last, email=email,
            owner_user_id=w.user_exec_a.id,
        )
        session.add(c)
        return c

    by_name = mk(f"Zara{tag}", "Khan", f"zk-{tag}@example.com", other)
    by_email = mk("Omar", "Said", f"zara{tag}@example.com", other)
    by_acct = mk("Lena", "Park", f"lp-{tag}@example.com", acct)
    await session.flush()

    # Name: matches the name column, NOT the matching email address.
    rows, _ = await svc.list(name_contains=f"Zara{tag}", limit=200)
    ids = {r["id"] for r in rows}
    assert by_name.id in ids
    assert by_email.id not in ids, "name filter matched an email address"

    # Email: the mirror image.
    rows, _ = await svc.list(email_contains=f"zara{tag}", limit=200)
    ids = {r["id"] for r in rows}
    assert by_email.id in ids
    assert by_name.id not in ids, "email filter matched a person's name"

    # Account.
    rows, _ = await svc.list(account_contains=f"Contoso {tag}", limit=200)
    ids = {r["id"] for r in rows}
    assert by_acct.id in ids
    assert by_name.id not in ids
