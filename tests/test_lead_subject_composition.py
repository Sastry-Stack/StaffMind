"""A Dynamics Topic is a category, not a name — so a colliding one is composed.

In the org's own export 151 leads are called "AI", 64 "Microservices" and 61
"Imagine23 Booth List". Lead names are unique ORG-WIDE
(`LeadService._assert_subject_unique`, 2026-08-12, so the Leads list cannot
show two identical rows), so only the first of each topic could ever import —
**476 leads were refused on that alone**.

Resolution (org, 2026-08-21): compose the topic with the party it belongs to.
"AI" becomes "AI — Patti Kolodziejczyk".

The two things this file protects are the boundaries of that rule, because
both were got wrong on the first attempt:

  1. it applies ONLY to a topic that collides. Composing every imported lead
     renamed a rep's twenty-row trade-show list whose subjects were already
     fine, and broke twelve existing tests saying so;
  2. it is decided for the WHOLE FILE, so it cannot depend on row order.
"""

from __future__ import annotations

import pytest

from src.services.import_mapping_rules import (
    SUBJECT_JOIN,
    SUBJECT_MAX,
    compose_lead_subject,
)


def _row(**kw):
    return {"subject": "AI", **kw}


# ── the anchor ───────────────────────────────────────────────────────────────


def test_the_person_is_preferred_over_the_company():
    """More specific. Two "AI" leads at the SAME company would still collide
    on the company alone, so the person is the better disambiguator wherever
    the file gives one."""
    c = compose_lead_subject(_row(
        contact_first_name="Patti", contact_last_name="Kolodziejczyk",
        account_name="Brackwater Industries",
    ))
    assert c.subject == f"AI{SUBJECT_JOIN}Patti Kolodziejczyk"
    assert c.anchor_kind == "person"


def test_an_existing_contacts_name_counts_as_the_person():
    """The D365 lead export's "Parent Contact for lead" — 43% blank, real
    where it is set."""
    c = compose_lead_subject(_row(
        parent_contact_name="Dana Ashcombe", account_name="Brackwater",
    ))
    assert c.subject == f"AI{SUBJECT_JOIN}Dana Ashcombe"
    assert c.anchor_kind == "person"


def test_the_company_is_the_fallback():
    """Every lead has one — the rule-11 branch guarantees either an existing
    account or a net-new company — so there is always something to anchor
    with."""
    c = compose_lead_subject(_row(account_name="Brackwater Industries"))
    assert c.subject == f"AI{SUBJECT_JOIN}Brackwater Industries"
    assert c.anchor_kind == "company"


def test_a_net_new_company_anchors_just_as_well():
    c = compose_lead_subject(_row(company_name="Klein Bakeries"))
    assert c.subject == f"AI{SUBJECT_JOIN}Klein Bakeries"
    assert c.anchor_kind == "company"


def test_the_separator_makes_the_composition_legible():
    """An em-dash, not the bare space the old D365 path used.

    "AI Patti Kolodziejczyk" reads ambiguously — is the lead called "AI
    Patti"? The separator is the only thing that shows a composed name AS
    composed, and it is safe to change now because that path retires with B6.
    """
    assert SUBJECT_JOIN.strip() == "—"
    c = compose_lead_subject(_row(account_name="Acme"))
    assert SUBJECT_JOIN in c.subject


# ── idempotency and edges ────────────────────────────────────────────────────


def test_an_already_anchored_topic_is_left_alone():
    """A re-run passes the same rows through again. Without this, "AI — Patti
    Kolodziejczyk" would become "AI — Patti Kolodziejczyk — Patti
    Kolodziejczyk", the name would differ from what run one created, and the
    re-import would create a SECOND lead instead of skipping."""
    already = f"AI{SUBJECT_JOIN}Patti Kolodziejczyk"
    c = compose_lead_subject({
        "subject": already,
        "contact_first_name": "Patti", "contact_last_name": "Kolodziejczyk",
    })
    assert c.subject == already


def test_a_topic_that_already_names_its_company_is_left_alone():
    c = compose_lead_subject({
        "subject": "Brackwater cloud migration", "account_name": "Brackwater",
    })
    assert c.subject == "Brackwater cloud migration"


def test_no_topic_composes_to_nothing_rather_than_inventing_a_name():
    """A lead with no subject has no name to be unique about, and building one
    from the company would put a fabricated topic in the Leads list. The
    caller refuses the row."""
    c = compose_lead_subject({"subject": "", "account_name": "Acme"})
    assert c.subject == ""
    assert c.original == ""


def test_no_party_leaves_the_topic_exactly_as_written():
    """The branch rule refuses this row anyway, but the composer must not
    invent a distinguisher for it."""
    c = compose_lead_subject({"subject": "AI"})
    assert c.subject == "AI"
    assert c.anchor is None


def test_the_original_topic_is_always_returned():
    """Composing MUTATES the lead's name, so "what was this called in
    Dynamics?" has to stay answerable or the migration is lossy in a way
    nobody can see. `_commit_lead` writes it to the audit trail."""
    c = compose_lead_subject(_row(account_name="Acme"))
    assert c.original == "AI"
    assert c.subject != c.original


def test_a_pathological_length_is_truncated_not_raised():
    """`leads.subject` is String(500). A topic plus a name never approaches
    that, but a source value can be anything and the DB must not be the thing
    that refuses it."""
    c = compose_lead_subject({
        "subject": "T" * 480, "account_name": "C" * 200,
    })
    assert len(c.subject) <= SUBJECT_MAX


@pytest.mark.parametrize(
    "topic", ["AI", "  AI  ", "Imagine23 Booth List", "Microservices"],
)
def test_real_topics_from_the_org_export_all_compose(topic: str):
    c = compose_lead_subject({"subject": topic, "account_name": "Acme"})
    assert c.subject.startswith(topic.strip())
    assert c.subject.endswith("Acme")
