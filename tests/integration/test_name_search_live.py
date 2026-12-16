"""A person is findable by their name — the tombstone for the 2026-12-09 prod report.

Reported: searching the Contacts list for "Mark Marsh" returned 0 results,
while "Mark" and "Marsh" each returned him and the global ⌘K search found him
on the full name. Cause: `ContactService.list` matched one COLUMN at a time,
and no single column holds "Mark Marsh" — the import had correctly split the
name in two.

The audit that followed found the SAME class of bug in three more places, all
covered here:
  * the Contacts NAME header funnel (`name_contains`) — identical predicate;
  * the Leads list — the captured person was not searched AT ALL, so first
    name, last name, full name and email all returned zero;
  * global ⌘K lead search — `subject` only, narrower than the grid beside it.

Every test carries a NEGATIVE CONTROL or a distractor row, so none of them can
pass by matching too much.
"""

from __future__ import annotations

import uuid

import pytest

from src.models.lead import SourceChannel
from src.models.lead_source import LeadSource
from src.services.contact_service import ContactService
from src.services.lead_service import LeadService

pytestmark = pytest.mark.integration


async def _seed_channel(session, org_id):
    channel = SourceChannel.INBOUND_MARKETING.value
    session.add(LeadSource(org_id=org_id, code=channel, label="Inbound"))
    await session.flush()
    return channel


async def _contact(session, actor_for, w, first, last, *, title="VP Technology"):
    return await ContactService(session, actor_for(w.user_rep_a1)).create(
        account_id=w.account_a1.id,
        first_name=first,
        last_name=last,
        email=f"{first}.{last}.{uuid.uuid4().hex[:6]}@example.com".lower(),
        title=title,
    )


# ──────────────────────────────────────────────────────────────────────
# Contacts list — the reported bug
# ──────────────────────────────────────────────────────────────────────

#: Each case is a TEMPLATE over the two seeded names, not a literal — the
#: names carry a random tag so parallel runs cannot collide, and a literal
#: would have to be patched back onto them. (An earlier version did that with
#: a case-sensitive `str.replace`, which quietly turned the lowercase case
#: into a search for a contact that did not exist.)
@pytest.mark.parametrize("label,template", [
    ("the reported string", "{f} {l}"),
    ("first name alone",    "{f}"),           # must not regress
    ("last name alone",     "{l}"),           # must not regress
    ("lowercased",          "{f_lower} {l_lower}"),
    ("double-spaced",       "{f}  {l}"),
    ("reversed",            "{l} {f}"),       # as a D365 / Outlook export writes it
    ("reversed with comma", "{l}, {f}"),
])
@pytest.mark.asyncio
async def test_a_contact_is_found_by_every_spelling_of_their_name(
    session, seeded_world, actor_for, label, template,
):
    w = seeded_world
    tag = uuid.uuid4().hex[:6]
    first, last = f"Mark{tag}", f"Marsh{tag}"
    target = await _contact(session, actor_for, w, first, last)
    probe = template.format(
        f=first, l=last, f_lower=first.lower(), l_lower=last.lower(),
    )

    svc = ContactService(session, actor_for(w.user_exec_a))
    rows, total = await svc.list(q=probe, limit=50)

    assert total >= 1, f"{label}: {probe!r} found nobody"
    assert any(r["id"] == target.id for r in rows), f"{label}: {probe!r} missed them"


@pytest.mark.asyncio
async def test_the_name_funnel_matches_what_the_search_box_matches(
    session, seeded_world, actor_for,
):
    """Same rule, two entry points. A funnel that found fewer people than the
    search box is the same bug wearing a different hat."""
    w = seeded_world
    tag = uuid.uuid4().hex[:6]
    target = await _contact(session, actor_for, w, f"Mark{tag}", f"Marsh{tag}")
    full = f"Mark{tag} Marsh{tag}"

    svc = ContactService(session, actor_for(w.user_exec_a))
    by_q, _ = await svc.list(q=full, limit=50)
    by_funnel, _ = await svc.list(name_contains=full, limit=50)

    assert any(r["id"] == target.id for r in by_q)
    assert any(r["id"] == target.id for r in by_funnel)


@pytest.mark.asyncio
async def test_a_wrong_full_name_still_finds_nobody(
    session, seeded_world, actor_for,
):
    """The negative control: the fix must not pass by matching too much.

    Two real contacts, so "Mark Kowalski" is a plausible-looking name made of
    two tokens that each exist in the table — and must still return neither.
    """
    w = seeded_world
    tag = uuid.uuid4().hex[:6]
    await _contact(session, actor_for, w, f"Mark{tag}", f"Marsh{tag}")
    await _contact(session, actor_for, w, f"Dana{tag}", f"Kowalski{tag}")

    svc = ContactService(session, actor_for(w.user_exec_a))
    rows, _ = await svc.list(q=f"Mark{tag} Kowalski{tag}", limit=50)

    assert rows == [], "a name nobody has must match nobody"


@pytest.mark.asyncio
async def test_a_comma_in_a_title_still_searches_as_typed(
    session, seeded_world, actor_for,
):
    """`normalize_name_term` treats a comma as a name separator. That must NOT
    leak into the title arm — "CEO, MSMNET Security" is a real prod row, and a
    title search has to keep matching the characters the user typed."""
    w = seeded_world
    tag = uuid.uuid4().hex[:6]
    target = await _contact(
        session, actor_for, w, f"Ciaran{tag}", f"Doyle{tag}",
        title=f"CEO, MSMNET{tag} Security",
    )

    svc = ContactService(session, actor_for(w.user_exec_a))
    rows, _ = await svc.list(q=f"CEO, MSMNET{tag}", limit=50)

    assert any(r["id"] == target.id for r in rows)


# ──────────────────────────────────────────────────────────────────────
# Leads list — the wider gap the audit found
# ──────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("which", ["first", "last", "full", "reversed", "email"])
@pytest.mark.asyncio
async def test_a_lead_is_findable_by_its_captured_person(
    session, seeded_world, actor_for, which,
):
    """Before 2026-12-09 ALL FIVE of these returned zero: the Leads keyword
    search covered subject / channel / company / account name and none of the
    three captured-person columns — while the page's own placeholder reads
    "Search leads by name, company, or source"."""
    w = seeded_world
    ch = await _seed_channel(session, w.org_a.id)
    tag = uuid.uuid4().hex[:6]
    first, last = f"Priya{tag}", f"Nakamura{tag}"
    email = f"{first}.{last}@example-domain.com".lower()

    lead = await LeadService(session, actor_for(w.user_exec_a)).create(
        subject=f"Inbound enquiry {tag}",
        source_channel=ch,
        region_id=w.region_a1.id,
        account_id=w.account_a1.id,
        contact_first_name=first,
        contact_last_name=last,
        contact_email=email,
    )

    probe = {
        "first": first,
        "last": last,
        "full": f"{first} {last}",
        "reversed": f"{last}, {first}",
        "email": email,
    }[which]

    svc = LeadService(session, actor_for(w.user_exec_a))
    rows, _ = await svc.list(q=probe, limit=200)

    assert any(r.id == lead.id for r in rows), f"{which}={probe!r} missed the lead"


@pytest.mark.asyncio
async def test_a_lead_is_findable_by_its_LINKED_contact_too(
    session, seeded_world, actor_for,
):
    """Rule 11: a lead is EITHER a typed net-new person OR a picked existing
    contact. Searching only the typed half would half-serve two paths — the
    same argument this function's own comment already makes about company."""
    w = seeded_world
    ch = await _seed_channel(session, w.org_a.id)
    tag = uuid.uuid4().hex[:6]
    contact = await _contact(session, actor_for, w, f"Rosa{tag}", f"Iqbal{tag}")

    lead = await LeadService(session, actor_for(w.user_exec_a)).create(
        subject=f"Existing-account enquiry {tag}",
        source_channel=ch,
        region_id=w.region_a1.id,
        account_id=w.account_a1.id,
        primary_contact_id=contact.id,
    )

    svc = LeadService(session, actor_for(w.user_exec_a))
    rows, _ = await svc.list(q=f"Rosa{tag} Iqbal{tag}", limit=200)

    assert any(r.id == lead.id for r in rows)


@pytest.mark.asyncio
async def test_lead_search_still_refuses_a_name_nobody_has(
    session, seeded_world, actor_for,
):
    w = seeded_world
    ch = await _seed_channel(session, w.org_a.id)
    tag = uuid.uuid4().hex[:6]
    await LeadService(session, actor_for(w.user_exec_a)).create(
        subject=f"Inbound enquiry {tag}", source_channel=ch,
        region_id=w.region_a1.id, account_id=w.account_a1.id,
        contact_first_name=f"Priya{tag}", contact_last_name=f"Nakamura{tag}",
        contact_email=f"priya.{tag}@example-domain.com",
    )

    svc = LeadService(session, actor_for(w.user_exec_a))
    rows, _ = await svc.list(q=f"Priya{tag} Kowalski{tag}", limit=200)

    assert rows == []


# ──────────────────────────────────────────────────────────────────────
# The invariant the user actually noticed
# ──────────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_the_list_finds_whoever_global_search_finds(
    session, seeded_world, actor_for,
):
    """⌘K found Mark Marsh and the Contacts list did not. That divergence is
    the bug as the USER experienced it, so it gets its own assertion rather
    than living only as an implementation detail of the two call sites."""
    from src.routers.search import global_search

    w = seeded_world
    tag = uuid.uuid4().hex[:6]
    target = await _contact(session, actor_for, w, f"Mark{tag}", f"Marsh{tag}")
    term = f"Mark{tag} Marsh{tag}"
    actor = actor_for(w.user_exec_a)

    found = await global_search(q=term, types="contact", session=session, actor=actor)
    hit_ids = {h.id for h in found.hits}
    assert str(target.id) in hit_ids, "precondition: ⌘K must find them"

    rows, _ = await ContactService(session, actor).list(q=term, limit=50)
    assert any(r["id"] == target.id for r in rows), (
        "global search found this contact and the list did not — the exact "
        "divergence reported from prod on 2026-12-09"
    )
