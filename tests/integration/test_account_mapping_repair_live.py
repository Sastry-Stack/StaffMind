"""Account mappings are correctable — the three gaps the D365 audit exposed.

Context (2026-08-31). The org reported that account / contact / lead mappings
"are not being done properly" after the Dynamics load. The importer turned out
to be faithful; three things underneath it were not:

  1. `ContactService.update` took no `account_id`. `create` did. So a contact
     filed under the WRONG company — and a corrupt source batch filed 141 of
     them, a @usbank.com director under "Accenture" — could not be moved by
     anyone, from anywhere. Not the UI, not an import repair, not an admin.

  2. `LeadService.update` set `account_id` but could not clear `company_name`.
     Linking a net-new-company lead to its real account therefore left BOTH
     set, which rule 14 forbids: a lead is an existing-account lead OR a
     net-new company, never both.

  3. `normalize_name` peeled a corporate suffix only after whitespace, so
     "Blue Ocean Hotels, LLC" normalized to "blue ocean hotels," — comma and
     all — and never matched its own twin "Blue Ocean Hotels". Exact-match
     account resolution is how the importer links a contact or lead to an
     account, so every company written with a comma before its suffix imported
     UNPARENTED or created a duplicate account. 27 of 1,002 live accounts
     carried the artifact.

Each test below pins one of those, plus the guards that keep the new write
paths inside Iron Rule 4.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from src.core.exceptions import NotFound, PermissionDenied
from src.models.audit_log import AuditLog
from src.models.lead_source import LeadSource
from src.services.account_service import normalize_name
from src.services.base import ActorContext
from src.services.contact_service import ContactService
from src.services.lead_service import LeadService

pytestmark = pytest.mark.asyncio


def _admin(w):
    return ActorContext(
        org_id=w.org_a.id, user_id=w.user_exec_a.id, role="org_admin",
        region_id=w.region_a1.id, is_restricted_partner=False,
    )


def _rep(w):
    return ActorContext(
        org_id=w.org_a.id, user_id=w.user_rep_a1.id, role="sales_rep",
        region_id=w.region_a1.id, is_restricted_partner=False,
    )


async def _source(session, w) -> str:
    """A lead needs a real source channel; the seeded world ships none."""
    code = f"src{uuid.uuid4().hex[:6]}"
    session.add(LeadSource(org_id=w.org_a.id, code=code, label="T"))
    await session.flush()
    return code


async def _make_contact(session, w, actor, *, account_id, email):
    svc = ContactService(session, actor)
    return await svc.create(
        account_id=account_id,
        first_name="Nuwan",
        last_name="Ariyawansa",
        email=email,
        owner_user_id=w.user_rep_a1.id,
    )


# --------------------------------------------------------------- 1. contacts
async def test_a_contact_filed_under_the_wrong_company_can_be_moved(session, seeded_world):
    """The gap that made the corrupt batch unfixable: reparenting now exists."""
    w = seeded_world
    admin = _admin(w)
    contact = await _make_contact(
        session, w, admin, account_id=w.account_a1.id, email="wrong.file@usbank.test"
    )
    assert contact.account_id == w.account_a1.id

    moved = await ContactService(session, admin).update(
        contact.id, account_id=w.account_a2.id
    )
    assert moved.account_id == w.account_a2.id


async def test_reparenting_a_contact_writes_an_audit_row_naming_both_accounts(
    session, seeded_world
):
    """Data may move; the trail of where it came from may not be lost."""
    w = seeded_world
    admin = _admin(w)
    contact = await _make_contact(
        session, w, admin, account_id=w.account_a1.id, email="audit.me@usbank.test"
    )
    await session.flush()
    before = (
        await session.execute(select(AuditLog).where(AuditLog.entity_id == contact.id))
    ).scalars().all()

    await ContactService(session, admin).update(contact.id, account_id=w.account_a2.id)
    await session.flush()

    rows = (
        await session.execute(select(AuditLog).where(AuditLog.entity_id == contact.id))
    ).scalars().all()
    assert len(rows) > len(before), "the reparent wrote no audit row"
    # The audit convention on this table records the PRIOR value; the row
    # itself carries the new one. Both halves are asserted so the trail can
    # actually answer "where did this person come from".
    assert str(w.account_a1.id) in str(rows[-1].context), (
        "the account the contact was moved OFF is not recorded"
    )
    moved = await ContactService(session, admin).get(contact.id)
    assert moved.account_id == w.account_a2.id


async def test_a_rep_cannot_reparent_a_contact(session, seeded_world):
    """Moving a person between books of business is a manager+ decision.

    A rep editing their own contact's phone is ordinary work; silently moving
    that person's company reassigns whose pipeline they belong to."""
    w = seeded_world
    contact = await _make_contact(
        session, w, _admin(w), account_id=w.account_a1.id, email="rep.blocked@usbank.test"
    )
    with pytest.raises(PermissionDenied):
        await ContactService(session, _rep(w)).update(
            contact.id, account_id=w.account_a2.id
        )


async def test_a_contact_cannot_be_reparented_onto_an_account_in_another_org(
    session, seeded_world
):
    """Iron Rule 4 on the FK — the same guard `create` uses, not a new one."""
    w = seeded_world
    admin = _admin(w)
    contact = await _make_contact(
        session, w, admin, account_id=w.account_a1.id, email="tenancy@usbank.test"
    )
    with pytest.raises(NotFound):
        await ContactService(session, admin).update(
            contact.id, account_id=w.account_b1.id
        )


async def test_an_omitted_account_id_leaves_the_contact_where_it_is(session, seeded_world):
    """PATCH semantics: the new field must not disturb every other edit."""
    w = seeded_world
    admin = _admin(w)
    contact = await _make_contact(
        session, w, admin, account_id=w.account_a1.id, email="untouched@usbank.test"
    )
    updated = await ContactService(session, admin).update(contact.id, title="CTO")
    assert updated.title == "CTO"
    assert updated.account_id == w.account_a1.id


# ------------------------------------------------------------------ 2. leads
async def test_linking_a_lead_to_an_account_clears_the_typed_company(
    session, seeded_world
):
    """Rule 14: existing-account OR net-new company, never both at once."""
    w = seeded_world
    admin = _admin(w)
    leads = LeadService(session, admin)
    lead = await leads.create(
        subject="Net-new company that turns out to be a real account",
        source_channel=await _source(session, w),
        company_name="Blue Ocean Hotels",
        contact_first_name="Urvazi",
        contact_last_name="Ichhaporia",
        region_id=w.region_a1.id,
    )
    assert lead.account_id is None and lead.company_name == "Blue Ocean Hotels"

    linked = await leads.update(lead.id, account_id=w.account_a1.id)
    assert linked.account_id == w.account_a1.id
    assert linked.company_name is None, (
        "the lead now shows an account AND a typed company — two competing "
        "company chips on one row"
    )
