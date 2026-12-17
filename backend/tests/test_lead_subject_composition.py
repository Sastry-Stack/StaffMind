
from __future__ import annotations

import pytest

from src.services.import_mapping_rules import (
    SUBJECT_JOIN,
    SUBJECT_MAX,
    compose_lead_subject,
)


def _row(**kw):
    return {"subject": "AI", **kw}


def test_the_person_is_preferred_over_the_company():
    c = compose_lead_subject(_row(
        contact_first_name="Patti", contact_last_name="Kolodziejczyk",
        account_name="Brackwater Industries",
    ))
    assert c.subject == f"AI{SUBJECT_JOIN}Patti Kolodziejczyk"
    assert c.anchor_kind == "person"


def test_an_existing_contacts_name_counts_as_the_person():
    c = compose_lead_subject(_row(
        parent_contact_name="Dana Ashcombe", account_name="Brackwater",
    ))
    assert c.subject == f"AI{SUBJECT_JOIN}Dana Ashcombe"
    assert c.anchor_kind == "person"


def test_the_company_is_the_fallback():
    c = compose_lead_subject(_row(account_name="Brackwater Industries"))
    assert c.subject == f"AI{SUBJECT_JOIN}Brackwater Industries"
    assert c.anchor_kind == "company"


def test_a_net_new_company_anchors_just_as_well():
    c = compose_lead_subject(_row(company_name="Klein Bakeries"))
    assert c.subject == f"AI{SUBJECT_JOIN}Klein Bakeries"
    assert c.anchor_kind == "company"


def test_the_separator_makes_the_composition_legible():
    assert SUBJECT_JOIN.strip() == "—"
    c = compose_lead_subject(_row(account_name="Acme"))
    assert SUBJECT_JOIN in c.subject


def test_an_already_anchored_topic_is_left_alone():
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
    c = compose_lead_subject({"subject": "", "account_name": "Acme"})
    assert c.subject == ""
    assert c.original == ""


def test_no_party_leaves_the_topic_exactly_as_written():
    c = compose_lead_subject({"subject": "AI"})
    assert c.subject == "AI"
    assert c.anchor is None


def test_the_original_topic_is_always_returned():
    c = compose_lead_subject(_row(account_name="Acme"))
    assert c.original == "AI"
    assert c.subject != c.original


def test_a_pathological_length_is_truncated_not_raised():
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
