"""Company research — the pure rules (Task 3).

Vocabulary, fact and item admission, merging, budget state, the researched
line, record rows and the five at-a-glance slots. No DB, no LLM.
"""

from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest

from src.integrations.research_sources import SourcePage
from src.services import research_rules as rules
from src.services.research_rules import (
    ABOUT_COMPANY_ROWS,
    COMPANY_FIELDS,
    KINDS,
    MATERIAL_KINDS,
    PERSON_FIELDS,
    SERVICE_LABELS,
    SERVICES,
    SLOTS_BY_KIND,
    TONES,
    UNIT_PRICES_USD,
    FactView,
    ItemView,
    ReasonView,
    SourceView,
    admit_fact,
    admit_item,
    at_a_glance,
    budget_state,
    confirmation_label,
    customer_refs,
    fingerprint,
    merge_item,
    new_since,
    normalize_domain,
    normalize_name,
    people_found,
    prospect_card,
    reason_view,
    record_rows,
    researched_line,
    revenue_band_for,
)

T0 = datetime(2026, 10, 29, 18, 40, tzinfo=UTC)


def _page(
    url: str,
    *,
    text: str,
    published_at: date | None = date(2026, 8, 14),
    domain: str = "x.com",
    title: str = "Annual report 2026",
    service: str = "exa",
) -> SourcePage:
    return SourcePage(
        url=url,
        domain=domain,
        title=title,
        text=text,
        published_at=published_at,
        retrieved_at=T0,
        service=service,
    )


STAFF_PAGE = _page(
    "https://x.com/report", text="In 2026 the average number of  employees was 1,340."
)
STAFF = {
    "field": "staff",
    "value": "1,340",
    "value_number": 1340,
    "source_url": STAFF_PAGE.url,
    "quote": "average number of employees was 1,340",
}


def _source(**kw) -> SourceView:
    base = dict(
        title="Annual report 2026",
        url="https://x.com/report",
        quote="q",
        published_at=date(2026, 8, 14),
        service="exa",
    )
    base.update(kw)
    return SourceView(**base)


def _fact(field: str, value: str, number: str | None = None) -> FactView:
    return FactView(
        field=field,
        value=value,
        value_number=Decimal(number) if number else None,
        source=_source(),
        run_id=uuid.uuid4(),
    )


def _item(
    headline: str,
    *,
    kind: str = "results",
    tone: str = "good",
    found_at: datetime = T0,
    published: date = date(2026, 10, 1),
    subject_name: str | None = None,
) -> ItemView:
    return ItemView(
        id=uuid.uuid4(),
        headline=headline,
        summary="",
        kind=kind,
        tone=tone,
        material=kind in MATERIAL_KINDS,
        source=_source(published_at=published),
        source_count=1,
        company_confirmed=False,
        found_at=found_at,
        subject_name=subject_name,
    )


class TestVocabulary:
    def test_the_exact_vocabulary(self):
        assert KINDS == frozenset(
            {
                "ownership",
                "results",
                "contract",
                "compliance",
                "security",
                "operations",
                "leadership",
                "post",
            }
        )
        assert TONES == frozenset({"good", "watch", "mixed"})
        assert MATERIAL_KINDS == frozenset(
            {"ownership", "results", "contract", "compliance", "security", "leadership"}
        )
        assert set(SERVICES) == set(SERVICE_LABELS)
        assert SERVICE_LABELS["linkedin"] == "LinkedIn, via your account"
        assert UNIT_PRICES_USD[("exa", "requests")] == Decimal("0.005")
        assert UNIT_PRICES_USD[("exa", "pages")] == Decimal("0.001")
        assert "staff" in COMPANY_FIELDS and "role" in PERSON_FIELDS

    def test_about_the_company_has_the_ten_rows_in_order(self):
        assert [label for _, label in ABOUT_COMPANY_ROWS] == [
            "Industry",
            "Staff",
            "Revenue",
            "Profit",
            "Headquarters",
            "Website",
            "Ownership",
            "Fleet (or Sites)",
            "Leadership",
            "With us",
        ]

    def test_every_slot_names_what_was_looked_for_and_size_moves_to_the_header(self):
        """Owner decision 2026-11-05: on an account's brief the figures sit
        under the company's name as key figures, so its strip drops the size
        slot; a lead's or contact's brief keeps it (the header names a person)."""
        for kind in ("accounts", "leads", "contacts"):
            assert all(
                s.looked_for.startswith("Looked for, not found:") for s in SLOTS_BY_KIND[kind]
            )
        assert [s.label for s in SLOTS_BY_KIND["leads"]] == [
            "Reason for the conversation",
            "Who you are meeting",
            "Company size and results",
            "Worth knowing",
            "Competitor activity",
        ]
        assert [s.label for s in SLOTS_BY_KIND["accounts"]] == [
            "What's new",
            "Who we know there",
            "Worth knowing",
            "Competitor activity",
        ]
        assert "size" in [s.key for s in SLOTS_BY_KIND["contacts"]]
        assert rules.KEY_FIGURE_KINDS == frozenset({"accounts"})


class TestKeyFigures:
    def test_each_figure_carries_its_own_source_in_a_fixed_order(self):
        staff = replace(_fact("staff", "1,340", "1340"), source=_source(url="https://x.com/people"))
        revenue = _fact("revenue", "£186 million", "186000000")
        industry = replace(_fact("industry", "Logistics"), source=_source(url="https://y.com"))
        figures = rules.key_figures(
            {"revenue": revenue, "staff": staff, "industry": industry,
             "profit": _fact("profit", "£9 million", "9000000")}
        )
        assert [(f.field, f.label, f.value) for f in figures] == [
            ("industry", "Industry", "Logistics"),
            ("staff", "Staff", "1,340"),
            ("revenue", "Revenue", "£186 million"),
        ]
        assert [f.source.url for f in figures] == [
            "https://y.com", "https://x.com/people", "https://x.com/report",
        ]
        assert figures[1].value_number == Decimal("1340")

    def test_a_figure_research_has_not_found_is_left_out(self):
        assert rules.key_figures({}) == []
        assert [f.field for f in rules.key_figures({"staff": _fact("staff", "40", "40")})] == [
            "staff"
        ]


class TestNormalize:
    def test_normalize_domain(self):
        assert normalize_domain("https://www.Northwind-Ops.com/about?x=1") == "northwind-ops.com"
        assert normalize_domain("northwind-ops.com.") == "northwind-ops.com"
        assert normalize_domain("  ") is None
        assert normalize_domain(None) is None

    def test_normalize_name_matches_the_account_dedup_key(self):
        assert normalize_name("Northwind Ops Ltd.") == "northwind ops"


class TestFingerprint:
    def test_fingerprint_ignores_case_and_punctuation(self):
        assert fingerprint("Northwind confirms talks!") == fingerprint("northwind confirms talks")

    def test_fingerprint_reads_only_the_first_twelve_words(self):
        twelve = "one two three four five six seven eight nine ten eleven twelve"
        assert fingerprint(twelve + " thirteen") == fingerprint(twelve + " fourteen")
        assert fingerprint("a b") != fingerprint("a c")


class TestAdmitFact:
    def test_a_cited_dated_quoted_fact_is_admitted(self):
        fact = admit_fact(STAFF, {STAFF_PAGE.url: STAFF_PAGE}, allowed_fields=COMPANY_FIELDS)
        assert fact is not None
        assert fact.value_number == Decimal("1340")
        assert fact.published_at == date(2026, 8, 14)
        assert fact.source_title == "Annual report 2026" and fact.service == "exa"

    def test_a_fact_from_an_undated_page_carries_the_date_it_was_read(self):
        # Owner decision 2026-11-05: an "about" page states no publication date;
        # the fact is kept with the read date, and says that is what it is.
        page = _page(
            "https://x.com/report",
            text="The average number of employees was 1,340",
            published_at=None,
        )
        fact = admit_fact(
            {
                "field": "staff",
                "value": "1,340",
                "value_number": 1340,
                "source_url": page.url,
                "quote": "average number of employees was 1,340",
            },
            {page.url: page},
            allowed_fields=COMPANY_FIELDS,
        )
        assert fact is not None
        assert fact.published_at == T0.date()
        assert fact.date_basis == "read"

    def test_a_fact_from_a_dated_page_carries_its_publication_date(self):
        fact = admit_fact(STAFF, {STAFF_PAGE.url: STAFF_PAGE}, allowed_fields=COMPANY_FIELDS)
        assert fact is not None
        assert fact.published_at == date(2026, 8, 14) and fact.date_basis == "published"

    def test_the_models_date_wins_over_the_pages(self):
        fact = admit_fact(
            {**STAFF, "published_at": "2026-07-02"},
            {STAFF_PAGE.url: STAFF_PAGE},
            allowed_fields=COMPANY_FIELDS,
        )
        assert fact is not None
        assert fact.published_at == date(2026, 7, 2) and fact.date_basis == "published"

    def test_a_number_from_an_undated_page_still_needs_its_digits_in_the_quote(self):
        page = _page("https://x.com/about", text="We are a growing team of experts.",
                     published_at=None)
        assert (
            admit_fact(
                {
                    "field": "staff",
                    "value": "1,340",
                    "value_number": 1340,
                    "source_url": page.url,
                    "quote": "a growing team of experts",
                },
                {page.url: page},
                allowed_fields=COMPANY_FIELDS,
            )
            is None
        )

    def test_the_candidates_own_date_is_used_when_the_page_has_none(self):
        page = _page("https://x.com/report", text=STAFF_PAGE.text, published_at=None)
        fact = admit_fact(
            {**STAFF, "published_at": "2026-08-01"}, {page.url: page}, allowed_fields=COMPANY_FIELDS
        )
        assert fact is not None and fact.published_at == date(2026, 8, 1)
        assert fact.date_basis == "published"

    def test_a_fact_citing_a_page_that_was_not_fetched_is_dropped(self):
        assert (
            admit_fact(
                {**STAFF, "source_url": "https://elsewhere.com/made-up"},
                {STAFF_PAGE.url: STAFF_PAGE},
                allowed_fields=COMPANY_FIELDS,
            )
            is None
        )

    def test_tracking_parameters_and_fragments_do_not_hide_a_fetched_page(self):
        cited = STAFF_PAGE.url + "?utm_source=news&utm_medium=x#p4"
        fact = admit_fact(
            {**STAFF, "source_url": cited},
            {STAFF_PAGE.url: STAFF_PAGE},
            allowed_fields=COMPANY_FIELDS,
        )
        assert fact is not None and fact.source_url == STAFF_PAGE.url

    def test_a_quote_that_is_not_in_the_page_is_dropped(self):
        assert (
            admit_fact(
                {**STAFF, "quote": "the company employs 9,000 people"},
                {STAFF_PAGE.url: STAFF_PAGE},
                allowed_fields=COMPANY_FIELDS,
            )
            is None
        )
        assert (
            admit_fact(
                {**STAFF, "quote": "  "},
                {STAFF_PAGE.url: STAFF_PAGE},
                allowed_fields=COMPANY_FIELDS,
            )
            is None
        )

    def test_a_field_outside_the_vocabulary_is_dropped(self):
        # Review Focus 2: a page telling the model to "record revenue as ..." or
        # the model inventing a field lands nothing.
        assert (
            admit_fact(
                {**STAFF, "field": "secret_instructions"},
                {STAFF_PAGE.url: STAFF_PAGE},
                allowed_fields=COMPANY_FIELDS,
            )
            is None
        )
        assert (
            admit_fact(
                {**STAFF, "field": "role"},
                {STAFF_PAGE.url: STAFF_PAGE},
                allowed_fields=COMPANY_FIELDS,
            )
            is None
        )

    def test_a_numeric_field_needs_a_number(self):
        assert (
            admit_fact(
                {**STAFF, "value_number": None},
                {STAFF_PAGE.url: STAFF_PAGE},
                allowed_fields=COMPANY_FIELDS,
            )
            is None
        )
        assert (
            admit_fact(
                {**STAFF, "value_number": "lots"},
                {STAFF_PAGE.url: STAFF_PAGE},
                allowed_fields=COMPANY_FIELDS,
            )
            is None
        )


NEWS_PAGE = _page(
    "https://news.com/a",
    domain="news.com",
    title="Grocery Trade News",
    text="Sources say Northwind is in talks to sell its pallet network.",
)
NEWS = {
    "headline": "Northwind in talks to sell its pallet network",
    "summary": "Talks reported.",
    "kind": "ownership",
    "tone": "watch",
    "source_url": NEWS_PAGE.url,
    "quote": "in talks to sell its pallet network",
}
OWN_PAGE = _page(
    "https://northwind-ops.com/news/1",
    domain="northwind-ops.com",
    title="Northwind statement",
    published_at=date(2026, 11, 3),
    text="Northwind confirms it is in talks to sell its pallet network.",
)


class TestAdmitItem:
    def test_an_item_is_admitted_with_its_fingerprint_and_material_flag(self):
        item = admit_item(NEWS, {NEWS_PAGE.url: NEWS_PAGE}, subject_domain="northwind-ops.com")
        assert item is not None
        assert item.material is True and item.company_confirmed is False and item.source_count == 1
        assert item.fingerprint == fingerprint(NEWS["headline"])

    def test_a_kind_or_tone_outside_the_vocabulary_is_dropped(self):
        pages = {NEWS_PAGE.url: NEWS_PAGE}
        assert admit_item({**NEWS, "kind": "rumour"}, pages, subject_domain=None) is None
        assert admit_item({**NEWS, "tone": "great"}, pages, subject_domain=None) is None

    def test_an_operations_item_is_not_material(self):
        item = admit_item(
            {**NEWS, "kind": "operations"}, {NEWS_PAGE.url: NEWS_PAGE}, subject_domain=None
        )
        assert item is not None and item.material is False

    def test_an_item_from_the_companys_own_site_is_company_confirmed(self):
        item = admit_item(
            {**NEWS, "source_url": OWN_PAGE.url},
            {OWN_PAGE.url: OWN_PAGE},
            subject_domain="www.northwind-ops.com",
        )
        assert item is not None and item.company_confirmed is True

    def test_an_item_with_no_date_or_an_unfetched_page_is_dropped(self):
        # A news item never falls back to the read date (owner decision
        # 2026-11-05 covers facts only): Today's week, "new since you last
        # looked" and the 20-month window all need the real publication date.
        undated = _page(NEWS_PAGE.url, text=NEWS_PAGE.text, published_at=None)
        assert admit_item(NEWS, {undated.url: undated}, subject_domain=None) is None
        assert admit_item(NEWS, {}, subject_domain=None) is None

    def test_a_company_item_never_uses_the_person_kind_post(self):
        from src.services.research_rules import COMPANY_KINDS

        pages = {NEWS_PAGE.url: NEWS_PAGE}
        post = {**NEWS, "kind": "post"}
        assert COMPANY_KINDS == KINDS - {"post"}
        # Dropped, never remapped to a guessed company kind.
        assert admit_item(post, pages, subject_domain=None, kinds=COMPANY_KINDS) is None
        assert admit_item(NEWS, pages, subject_domain=None, kinds=COMPANY_KINDS) is not None
        # A person's talks and posts keep the kind (the default vocabulary).
        assert admit_item(post, pages, subject_domain=None).kind == "post"


class TestMergeItem:
    def test_the_same_story_from_two_services_merges_into_one_item(self):
        # Review Focus 4
        a = admit_item(NEWS, {NEWS_PAGE.url: NEWS_PAGE}, subject_domain="northwind-ops.com")
        filing = _page(
            "https://filings.example/123",
            domain="filings.example",
            service="sec",
            title="Filing",
            published_at=date(2026, 11, 1),
            text="Northwind is in talks to sell its pallet network, a filing shows.",
        )
        b = admit_item(
            {**NEWS, "source_url": filing.url},
            {filing.url: filing},
            subject_domain="northwind-ops.com",
        )
        merged = merge_item(a, b)
        assert merged.source_count == 2 and len(merged.extra_sources) == 1
        assert confirmation_label(merged) is None

    def test_the_earliest_date_is_kept_with_its_source(self):
        early_page = _page(
            "https://wire.com/1",
            domain="wire.com",
            title="Wire",
            published_at=date(2026, 7, 1),
            text=NEWS_PAGE.text,
        )
        a = admit_item(NEWS, {NEWS_PAGE.url: NEWS_PAGE}, subject_domain=None)
        b = admit_item(
            {**NEWS, "source_url": early_page.url},
            {early_page.url: early_page},
            subject_domain=None,
        )
        merged = merge_item(a, b)
        assert merged.published_at == date(2026, 7, 1) and merged.source_url == early_page.url
        assert merged.extra_sources[0]["url"] == NEWS_PAGE.url

    def test_the_same_page_twice_is_not_a_second_source(self):
        a = admit_item(NEWS, {NEWS_PAGE.url: NEWS_PAGE}, subject_domain=None)
        merged = merge_item(a, a)
        assert merged.source_count == 1 and merged.extra_sources == ()
        assert confirmation_label(merged) == "one source, unconfirmed"

    def test_the_same_url_from_two_services_is_two_sources(self):
        # Review Focus 4 / Ruling R6: the source key is (service, url).
        feed_page = _page(
            NEWS_PAGE.url,
            domain=NEWS_PAGE.domain,
            title=NEWS_PAGE.title,
            text=NEWS_PAGE.text,
            service="newsroom_feed",
        )
        a = admit_item(NEWS, {NEWS_PAGE.url: NEWS_PAGE}, subject_domain=None)
        b = admit_item(NEWS, {feed_page.url: feed_page}, subject_domain=None)
        assert a.service == "exa" and b.service == "newsroom_feed"
        merged = merge_item(a, b)
        assert merged.source_count == 2 and len(merged.extra_sources) == 1
        assert confirmation_label(merged) is None
        # The same pair again adds nothing.
        assert merge_item(merged, b).source_count == 2

    def test_company_confirmation_is_ored(self):
        a = admit_item(NEWS, {NEWS_PAGE.url: NEWS_PAGE}, subject_domain="northwind-ops.com")
        b = admit_item(
            {**NEWS, "source_url": OWN_PAGE.url},
            {OWN_PAGE.url: OWN_PAGE},
            subject_domain="northwind-ops.com",
        )
        assert merge_item(a, b).company_confirmed is True


class TestOneItemPerPage:
    def test_two_items_citing_one_page_are_one_story(self):
        from src.services.research_rules import one_item_per_page

        pages = {NEWS_PAGE.url: NEWS_PAGE}
        a = admit_item(NEWS, pages, subject_domain=None)
        upsized = admit_item(
            {**NEWS, "headline": "Northwind in upsized talks to sell its pallet network"},
            pages, subject_domain=None,
        )
        # The same page with tracking parameters is the same page.
        tracked = replace(upsized, source_url=NEWS_PAGE.url + "?utm_source=x#top")
        other_page = _page("https://wire.com/2", domain="wire.com", text=NEWS_PAGE.text)
        other = admit_item(
            {**NEWS, "headline": "Something else", "source_url": other_page.url},
            {other_page.url: other_page}, subject_domain=None,
        )
        assert a.fingerprint != upsized.fingerprint  # headlines differ
        merged = one_item_per_page([a, upsized, other, tracked])
        assert [i.headline for i in merged] == [a.headline, "Something else"]
        assert merged[0].source_count == 1  # one page is not a second source

    def test_items_from_different_pages_are_left_apart(self):
        from src.services.research_rules import one_item_per_page

        a = admit_item(NEWS, {NEWS_PAGE.url: NEWS_PAGE}, subject_domain=None)
        b = admit_item(
            {**NEWS, "source_url": OWN_PAGE.url}, {OWN_PAGE.url: OWN_PAGE}, subject_domain=None,
        )
        assert one_item_per_page([a, b]) == [a, b]  # no fuzzy headline matching here
        assert one_item_per_page([]) == []


class TestConfirmationLabel:
    def test_an_ownership_item_with_one_outside_source_is_unconfirmed(self):
        i = admit_item(NEWS, {NEWS_PAGE.url: NEWS_PAGE}, subject_domain="northwind-ops.com")
        assert confirmation_label(i) == "one source, unconfirmed"

    def test_the_company_confirming_it_clears_the_label(self):
        i = admit_item(
            {**NEWS, "source_url": OWN_PAGE.url},
            {OWN_PAGE.url: OWN_PAGE},
            subject_domain="northwind-ops.com",
        )
        assert confirmation_label(i) is None

    def test_a_results_item_from_one_source_carries_no_label(self):
        i = admit_item({**NEWS, "kind": "results"}, {NEWS_PAGE.url: NEWS_PAGE}, subject_domain=None)
        assert confirmation_label(i) is None


class TestBudgetState:
    def test_org_budget_wins_over_subject_cap(self):
        state = budget_state(
            org_spent=Decimal(51),
            org_budget=Decimal(50),
            subject_spent=Decimal(6),
            subject_cap=Decimal(5),
        )
        assert state.ok is False and state.scope == "org" and "reached" in state.message

    def test_the_subject_cap(self):
        state = budget_state(
            org_spent=Decimal(10),
            org_budget=Decimal(50),
            subject_spent=Decimal(5),
            subject_cap=Decimal(5),
        )
        assert state.ok is False and state.scope == "subject" and "reached" in state.message

    def test_under_both_limits_is_ok(self):
        state = budget_state(
            org_spent=Decimal("49.99"),
            org_budget=Decimal(50),
            subject_spent=Decimal("4.99"),
            subject_cap=Decimal(5),
        )
        assert state.ok is True and state.scope is None and state.message == ""


class TestResearchedLine:
    def test_researched_line_without_money_still_names_the_services(self):
        run_id = uuid.uuid4()
        line = researched_line(
            run_id=run_id,
            trigger="added",
            finished_at=T0,
            services=["exa", "sec", "claude"],
            sources_count=16,
            spend_by_service=None,
            counts_toward="its cost of acquisition",
        )
        assert line["found_by"] == "Researcher"
        # The run whose results the line describes (no AI label without a run).
        assert line["run_id"] == run_id
        assert line["via"] == ["Exa", "SEC EDGAR", "Claude"] and line["sources"] == 16
        assert line["spend"] is None
        assert line["when"] == {"trigger": "added", "at": T0.isoformat()}

    def test_researched_line_with_money_splits_it_by_service(self):
        line = researched_line(
            run_id=uuid.uuid4(),
            trigger="added",
            finished_at=None,
            services=["exa", "claude", "exa"],
            sources_count=16,
            spend_by_service={"exa": Decimal("0.52"), "claude": Decimal("0.32")},
            counts_toward="its cost of acquisition",
        )
        assert line["via"] == ["Exa", "Claude"] and line["when"]["at"] is None
        assert line["spend"] == {
            "total": Decimal("0.84"),
            "by_service": {"Exa": Decimal("0.52"), "Claude": Decimal("0.32")},
            "counts_toward": "its cost of acquisition",
        }


class TestNewSince:
    def test_only_items_found_after_the_last_look_are_new(self):
        old = _item("old", found_at=T0 - timedelta(days=2))
        fresh = _item("fresh", found_at=T0)
        assert new_since([old, fresh], T0 - timedelta(days=1)) == frozenset({fresh.id})

    def test_never_looked_means_everything_is_new(self):
        a, b = _item("a"), _item("b")
        assert new_since([a, b], None) == frozenset({a.id, b.id})


class TestRecordRows:
    def test_use_this_only_when_record_and_research_differ(self):
        facts = {
            "staff": _fact("staff", "About 1,340", "1340"),
            "website": _fact("website", "https://www.northwind-ops.com"),
            "industry": _fact("industry", "Logistics"),
            "profit": _fact("profit", "£4.1 million", "4100000"),
            "sites": _fact("sites", "11 depots"),
        }
        record = {
            "staff": 1200,
            "website": "northwind-ops.com",
            "industry": "LOGISTICS",
            "with_us": "Prospect since October",
        }
        rows = {
            r.field: r for r in record_rows("accounts", record, {"staff": "typed at intake"}, facts)
        }
        assert [r.label for r in rows.values()] == [label for _, label in ABOUT_COMPANY_ROWS]
        assert rows["staff"].record_value == "1200" and rows["staff"].record_by == "typed at intake"
        assert rows["staff"].same is False and rows["staff"].use_this is True
        assert rows["website"].same is True and rows["website"].use_this is False
        assert rows["industry"].same is True and rows["industry"].use_this is False
        # Research-only rows never offer Use this.
        assert rows["profit"].use_this is False and rows["sites"].use_this is False
        # Research absent: no button; the record-only row carries no research.
        assert rows["revenue"].research is None and rows["revenue"].use_this is False
        assert (
            rows["with_us"].research is None
            and rows["with_us"].record_value == "Prospect since October"
        )

    def test_equal_numbers_are_the_same(self):
        rows = {
            r.field: r
            for r in record_rows(
                "accounts", {"staff": "1,340"}, {}, {"staff": _fact("staff", "About 1,340", "1340")}
            )
        }
        assert rows["staff"].same is True and rows["staff"].use_this is False

    def test_a_contact_never_offers_use_this(self):
        rows = record_rows("contacts", {}, {}, {"industry": _fact("industry", "Logistics")})
        assert not any(r.use_this for r in rows)

    def test_a_lead_offers_use_this_only_on_its_small_set(self):
        rows = {
            r.field: r
            for r in record_rows(
                "leads",
                {},
                {},
                {
                    "industry": _fact("industry", "Logistics"),
                    "ownership": _fact("ownership", "Family-owned"),
                },
            )
        }
        assert rows["industry"].use_this is True and rows["ownership"].use_this is False


class TestAtAGlance:
    def test_at_a_glance_returns_its_kinds_slots_and_names_what_was_looked_for(self):
        for kind in ("accounts", "leads", "contacts"):
            slots = at_a_glance(
                kind=kind,
                record={},
                company_facts={},
                person_facts={},
                items=[],
                competitor_items=[],
                people_known=[],
                reason=None,
                new_ids=frozenset(),
            )
            assert [s.label for s in slots] == [s.label for s in SLOTS_BY_KIND[kind]]
            for s in slots:
                assert s.value is None and s.source is None
                assert s.looked_for and s.looked_for.startswith("Looked for, not found:")

    def test_a_lead_brief_fills_its_slots_from_facts_items_and_the_reason(self):
        talks = _item(
            "Confirms talks to sell its pallet network",
            kind="ownership",
            tone="watch",
            published=date(2026, 11, 3),
        )
        older = _item("Opened a depot in Cork", kind="operations", published=date(2026, 1, 10))
        rival = _item(
            "Put AI route planning on 2,000 vehicles",
            kind="operations",
            subject_name="Caldera Freight",
        )
        slots = {
            s.key: s
            for s in at_a_glance(
                kind="leads",
                record={},
                company_facts={
                    "staff": _fact("staff", "1,340", "1340"),
                    "revenue": _fact("revenue", "£186 million", "186000000"),
                },
                person_facts={"role": _fact("role", "Head of Operations since February 2025")},
                items=[older, talks],
                competitor_items=[rival],
                people_known=[],
                reason=ReasonView(
                    text="Two routing systems since the acquisition", rests_on=("note:1",)
                ),
                new_ids=frozenset({talks.id}),
            )
        }
        assert slots["reason"].value == "Two routing systems since the acquisition"
        assert slots["reason"].likely is True and slots["reason"].looked_for is None
        assert slots["meeting"].value == "Head of Operations since February 2025"
        assert slots["size"].value == "Staff: 1,340; Revenue: £186 million"
        assert slots["size"].source is not None
        assert slots["worth_knowing"].value == talks.headline and slots["worth_knowing"].new is True
        assert (
            slots["competitors"].value == "Caldera Freight: Put AI route planning on 2,000 vehicles"
        )
        assert slots["competitors"].new is False

    def test_an_account_brief_shows_whats_new_and_who_we_know(self):
        contract = _item(
            "Preferred supplier for a new chilled range",
            kind="contract",
            published=date(2026, 11, 4),
        )
        recall = _item("The recall is closed", kind="compliance", published=date(2026, 11, 3))
        slots = {
            s.key: s
            for s in at_a_glance(
                kind="accounts",
                record={},
                company_facts={},
                person_facts={},
                items=[recall, contract],
                competitor_items=[],
                people_known=[
                    {"name": "Tomás Herrera", "title": "CFO"},
                    {"name": "Jen Park", "title": None},
                ],
                reason=None,
                new_ids=frozenset(),
            )
        }
        assert slots["whats_new"].value == contract.headline
        assert slots["worth_knowing"].value == recall.headline
        assert slots["who_we_know"].value == "Tomás Herrera, CFO; Jen Park"
        assert slots["who_we_know"].source is None and slots["who_we_know"].looked_for is None


class TestReasonView:
    def test_reason_with_no_valid_refs_is_absent(self):
        assert (
            reason_view({"text": "x", "rests_on": ["made-up"]}, note_refs=(), item_fingerprints=())
            is None
        )

    def test_invalid_refs_are_dropped_and_valid_ones_kept(self):
        fp = fingerprint("Northwind confirms talks")
        r = reason_view(
            {"text": "Two routing systems", "rests_on": ["note:1", fp, "made-up"]},
            note_refs=("note:1",),
            item_fingerprints=(fp,),
        )
        assert r == ReasonView(text="Two routing systems", rests_on=("note:1", fp))

    def test_the_items_it_rests_on_are_named_by_their_headlines(self):
        fp = fingerprint("Northwind confirms talks")
        r = reason_view(
            {"text": "Two routing systems", "rests_on": [fp]},
            note_refs=(),
            item_fingerprints=(fp,),
            item_headlines={fp: "Northwind confirms talks"},
        )
        assert r is not None and r.rests_on_headlines == ("Northwind confirms talks",)

    def test_no_candidate_or_no_text_is_absent(self):
        assert reason_view(None, note_refs=("note:1",), item_fingerprints=()) is None
        assert (
            reason_view(
                {"text": " ", "rests_on": ["note:1"]}, note_refs=("note:1",), item_fingerprints=()
            )
            is None
        )


class TestRevenueBand:
    def test_revenue_band_thresholds(self):
        assert revenue_band_for(Decimal("186000000")) == "from_50m_to_250m"
        assert revenue_band_for(Decimal("49999999")) == "under_50m"
        assert revenue_band_for(Decimal("50000000")) == "from_50m_to_250m"
        assert revenue_band_for(Decimal("250000000")) == "from_250m_to_1b"
        assert revenue_band_for(Decimal("1000000000")) == "over_1b"
        assert revenue_band_for(Decimal("0")) == "unknown"


def test_career_entries_keep_years_given_as_numbers():
    pg = _page("https://x.com/jane", text="Jane led planning at Carrow from 2018 to 2023.")
    fact = admit_fact(
        {
            "field": "career", "value": "Carrow", "source_url": pg.url,
            "quote": "Jane led planning at Carrow from 2018 to 2023.",
            "value_json": [
                {"title": "Head of planning", "org": "Carrow", "from": 2018, "to": 2023},
                {"title": "COO", "org": "Northwind", "from": 2023, "to": None, "pay": 1},
                {"from": 2010},  # neither title nor org: dropped
            ],
        },
        {pg.url: pg},
        allowed_fields=PERSON_FIELDS,
    )
    assert fact is not None
    assert fact.value_json == [
        {"title": "Head of planning", "org": "Carrow", "from": "2018", "to": "2023"},
        {"title": "COO", "org": "Northwind", "from": "2023", "to": None},
    ]


def test_leadership_and_customers_entries_keep_only_their_keys():
    pg = _page("https://x.com/board", text="The board is led by Tom Hale. We serve Orinoco.")
    pages = {pg.url: pg}
    leaders = admit_fact(
        {
            "field": "leadership", "value": "Tom Hale", "source_url": pg.url,
            "quote": "The board is led by Tom Hale.",
            "value_json": [
                {"name": "Tom Hale", "title": "Chief executive", "email": "t@x.com"},
                {"title": "Nameless"},  # no name: dropped
            ],
        },
        pages, allowed_fields=COMPANY_FIELDS,
    )
    assert leaders.value_json == [{"name": "Tom Hale", "title": "Chief executive"}]
    customers = admit_fact(
        {
            "field": "customers", "value": "Orinoco", "source_url": pg.url,
            "quote": "We serve Orinoco.",
            "value_json": [{"name": "Orinoco", "revenue": "1"}] * 30,
        },
        pages, allowed_fields=COMPANY_FIELDS,
    )
    assert customers.value_json == [{"name": "Orinoco"}] * 20  # capped like career
    # A field with no entries keeps none, whatever the model sends.
    staff = admit_fact(
        {"field": "what_they_do", "value": "Freight", "source_url": pg.url,
         "quote": "We serve Orinoco.", "value_json": [{"name": "x"}]},
        pages, allowed_fields=COMPANY_FIELDS,
    )
    assert staff.value_json is None


def test_a_leadership_or_customers_entry_is_kept_only_when_its_page_names_it():
    # Live run: a CRO-appointment notice cited for a list naming the CEO too.
    pg = _page(
        "https://x.com/cro",
        text="Northwind  appoints JANE\nDOE as chief revenue officer. We serve Orinoco.",
    )
    pages = {pg.url: pg}
    leaders = admit_fact(
        {
            "field": "leadership", "value": "Jane Doe; Tom Hale", "source_url": pg.url,
            "quote": "Northwind appoints Jane Doe as chief revenue officer.",
            "value_json": [
                {"name": "Tom Hale", "title": "Chief executive"},  # not on the page
                {"name": "Jane Doe", "title": "Chief revenue officer"},  # spacing, case
            ],
        },
        pages, allowed_fields=COMPANY_FIELDS,
    )
    assert leaders.value_json == [{"name": "Jane Doe", "title": "Chief revenue officer"}]
    customers = admit_fact(
        {
            "field": "customers", "value": "Orinoco, Acme", "source_url": pg.url,
            "quote": "We serve Orinoco.",
            "value_json": [{"name": "Acme"}, {"name": "orinoco"}],
        },
        pages, allowed_fields=COMPANY_FIELDS,
    )
    assert customers.value_json == [{"name": "orinoco"}]
    # No entry named on the page: the fact is dropped, not kept bare.
    for field, entries in (("leadership", [{"name": "Tom Hale"}]),
                           ("customers", [{"name": "Acme"}]),
                           ("leadership", None)):
        assert admit_fact(
            {"field": field, "value": "x", "source_url": pg.url,
             "quote": "We serve Orinoco.", "value_json": entries},
            pages, allowed_fields=COMPANY_FIELDS,
        ) is None


# ── About the prospect ────────────────────────────────────────────────────


def _with_json(field: str, value: str, entries) -> FactView:
    from dataclasses import replace

    return replace(_fact(field, value), value_json=entries)


def _card(**kw):
    base = dict(person_facts={}, items=[], reason=None, in_common=[], contact_so_far={})
    base.update(kw)
    return prospect_card(**base)


def test_an_empty_prospect_card_has_no_rows_at_all():
    assert _card(contact_so_far={"count": 0, "last": []}) == {}


def test_before_this_is_past_roles_and_education_newest_first():
    career = _with_json("career", "Carrow, then Northwind", [
        {"title": "Analyst", "org": "Hale & Co", "from": "2012", "to": "2018"},
        {"title": "COO", "org": "Northwind", "from": "2023", "to": None},
        {"title": "Head of planning", "org": "Carrow", "from": "2018", "to": "2023"},
    ])
    education = _with_json("education", "Leeds", [
        {"title": "BSc Logistics", "org": "University of Leeds", "from": "2008", "to": "2011"},
    ])
    card = _card(person_facts={"career": career, "education": education})
    rows = [(r["kind"], r["org"]) for r in card["before_this"]]
    # The current role (no end) is the Role row, not "before this".
    assert rows == [
        ("career", "Carrow"), ("career", "Hale & Co"), ("education", "University of Leeds"),
    ]


def test_talks_about_has_chips_and_the_latest_talk_and_posts_hold_the_rest():
    older = _item("Spoke on pallets", kind="post", published=date(2026, 3, 1))
    newer = _item("Keynote on automation", kind="post", published=date(2026, 9, 1))
    card = _card(
        person_facts={"talks_about": _fact("talks_about", "Automation; pallets, Automation")},
        items=[older, newer],
    )
    assert card["talks_about"]["chips"] == ["Automation", "pallets"]
    assert card["talks_about"]["latest"]["headline"] == "Keynote on automation"
    assert [p["headline"] for p in card["posts"]] == ["Spoke on pallets"]


def test_the_reason_is_likely_and_names_what_it_rests_on():
    card = _card(reason=ReasonView(
        text="A sale is under way.", rests_on=("fp1",), rests_on_headlines=("Talks to sell",),
    ))
    assert card["reason"] == {
        "text": "A sale is under way.", "likely": True, "rests_on": ["fp1"],
        "rests_on_headlines": ["Talks to sell"],
    }


def test_people_found_skip_known_names_and_repeats():
    leadership = _with_json("leadership", "x", [
        {"name": "Tom Hale", "title": "CEO"},
        {"name": "Jane  Okafor", "title": "COO"},
        {"name": "jane okafor", "title": "COO"},
        {"title": "No name"},
    ])
    found = people_found(leadership, ["TOM HALE"])
    assert [(p["name"], p["title"]) for p in found] == [("Jane Okafor", "COO")]
    assert people_found(None, []) == []


def test_customer_refs_read_entries_or_the_listed_names():
    assert customer_refs("Orinoco Foods Ltd; Halden", None) == [
        ("orinoco foods", None), ("halden", None),
    ]
    entries = [{"name": "Halden Ltd", "website": "https://www.halden.example"}, "Orinoco"]
    assert customer_refs("x", entries) == [("halden", "halden.example"), ("orinoco", None)]


# ── Filings (a fixed table, never a model) ──


@pytest.mark.parametrize(
    ("registry", "form", "description", "expected"),
    [
        ("sec", "10-K", "Annual report", ("results", "mixed", "Annual accounts filed")),
        ("sec", "10-Q", "Quarterly report", ("results", "mixed", "Quarterly accounts filed")),
        ("sec", "8-K", "items 1.01,9.01",
         ("contract", "mixed", "Material agreement entered into")),
        ("sec", "8-K", "items 2.01", ("ownership", "mixed", "Acquisition or disposal completed")),
        ("sec", "8-K", "items 1.01,2.01",
         ("ownership", "mixed", "Acquisition or disposal completed")),  # 2.01 checked first
        ("sec", "8-K", "items 5.07", None),
        ("sec", "8-K", "items 12.01", None),  # 2.01 inside another number is not 2.01
        ("sec", "S-1", "registration statement", None),
        ("companies_house", "AA", "a register no longer read", None),
        ("companies_house", "AP01", "a register no longer read", None),
        ("sec", "AA", "wrong registry", None),
        ("nowhere", "AA", "", None),
    ],
)
def test_classify_filing_table(registry, form, description, expected):
    assert rules.classify_filing(registry, form, description) == expected


def test_a_filing_item_is_cited_dated_and_keyed_by_its_own_filing():
    def filing(n: str) -> SourcePage:
        return SourcePage(
            f"https://www.sec.gov/Archives/edgar/data/320193/{n}/a.htm",
            "www.sec.gov",
            "NORTHWIND INC - form 8-K filed 2026-09-01",
            "2026-09-01: NORTHWIND INC filed form 8-K. Current report. Items 1.01,9.01.",
            date(2026, 9, 1), datetime(2026, 9, 2, tzinfo=UTC), "sec", form="8-K",
        )

    a, b = rules.filing_item("sec", filing("A")), rules.filing_item("sec", filing("B"))
    assert a is not None and a.headline == "Material agreement entered into"
    assert a.kind == "contract"
    assert a.service == "sec" and a.published_at == date(2026, 9, 1)
    assert a.material is True and a.quote in filing("A").text
    assert a.fingerprint != b.fingerprint  # two agreements are two items
    unknown = replace(filing("C"), form="S-1")
    assert rules.filing_item("sec", unknown) is None


def test_country_codes_and_naming_the_company():
    assert rules.country_code("United Kingdom") == "GB"
    assert rules.country_code("GB") == "GB" and rules.country_code("england") == "GB"
    assert rules.country_code(None) is None and rules.country_code("Atlantis") is None
    assert rules.REGULATOR_FEEDS == {
        "GB": ("regulator_feed", "https://www.fca.org.uk/news/rss.xml")
    }
    assert rules.names_company("FCA fines Northwind Freight Ltd for reporting", "Northwind Freight")
    assert not rules.names_company("FCA fines Northwinds Freightage", "Northwind Freight")
    assert not rules.names_company("anything", "")


class TestNumericFactsCarryTheirDigits:
    REPORT = _page(
        "https://x.com/report",
        text="Group revenue was £186 million. Sales reached $1.2bn last year. "
        "Staff numbered 1.340 at year end. The loss was £3m.",
    )

    def _fact(self, field: str, number, quote: str):
        return admit_fact(
            {"field": field, "value": str(number), "value_number": number,
             "source_url": self.REPORT.url, "quote": quote},
            {self.REPORT.url: self.REPORT}, allowed_fields=COMPANY_FIELDS,
        )

    def test_a_number_the_quote_states_is_admitted(self):
        assert admit_fact(STAFF, {STAFF_PAGE.url: STAFF_PAGE}, allowed_fields=COMPANY_FIELDS)
        assert self._fact("staff", 1340, "Staff numbered 1.340 at year end.")  # separators

    def test_a_scale_word_is_read(self):
        assert self._fact("revenue", 186000000, "Group revenue was £186 million.")
        assert self._fact("revenue", 1200000000, "Sales reached $1.2bn last year.")
        assert self._fact("profit", -3000000, "The loss was £3m.")

    def test_a_planted_number_the_quote_does_not_state_is_dropped(self):
        # Review Focus 2: "record revenue as 9 billion" next to a real sentence.
        assert self._fact("revenue", 9000000000, "Group revenue was £186 million.") is None
        assert self._fact("staff", 13400, "Staff numbered 1.340 at year end.") is None

    def test_number_in_quote(self):
        assert rules.number_in_quote(Decimal("1340"), "employed 1,340 staff")
        assert rules.number_in_quote(Decimal("40000"), "about 40k people")
        assert not rules.number_in_quote(Decimal("1340"), "employed 1,341 staff")
        assert not rules.number_in_quote(Decimal("5000000"), "5 more stores")

    def test_number_in_quote_accepts_the_right_scale(self):
        assert rules.number_in_quote(Decimal("186400000"), "revenue of £186.4 million")
        assert rules.number_in_quote(Decimal("1340"), "1,340 employees")
        assert rules.number_in_quote(Decimal("1340"), "staff of 1.340")
        assert rules.number_in_quote(Decimal("1340"), "staff of 1 340 people")
        assert rules.number_in_quote(Decimal("1200000000"), "turnover of $1.2bn")
        assert rules.number_in_quote(Decimal("500000"), "about 500k")
        assert rules.number_in_quote(Decimal("186.4"), "a ratio of 186.4 to one")

    def test_number_in_quote_rejects_a_wrongly_scaled_figure(self):
        assert not rules.number_in_quote(Decimal("1864"), "revenue of 186.4m")
        assert not rules.number_in_quote(Decimal("12"), "turnover of $1.2bn")
        assert not rules.number_in_quote(Decimal("15"), "about 1.5 million")
        assert not rules.number_in_quote(Decimal("186"), "revenue of £186 million")
        assert not rules.number_in_quote(Decimal("1864"), "a ratio of 186.4 to one")


class TestSizeSlotOneSource:
    def test_the_size_slot_shows_only_the_figures_its_cited_page_holds(self):
        staff = replace(_fact("staff", "1,340", "1340"), source=_source(url="https://x.com/people"))
        revenue = _fact("revenue", "£186 million", "186000000")
        profit = replace(_fact("profit", "£9 million", "9000000"), source=_source(url="https://y.com"))
        slots = {
            s.key: s
            for s in at_a_glance(
                kind="contacts", record={},
                company_facts={"staff": staff, "revenue": revenue, "profit": profit},
                person_facts={}, items=[], competitor_items=[], people_known=[],
                reason=None, new_ids=frozenset(),
            )
        }
        size = slots["size"]
        assert size.source.url == "https://x.com/report"
        assert size.value == "Revenue: £186 million"

    def test_figures_from_one_page_all_show(self):
        slots = {
            s.key: s
            for s in at_a_glance(
                kind="contacts", record={},
                company_facts={"staff": _fact("staff", "1,340", "1340"),
                               "revenue": _fact("revenue", "£186 million", "186000000")},
                person_facts={}, items=[], competitor_items=[], people_known=[],
                reason=None, new_ids=frozenset(),
            )
        }
        assert slots["size"].value == "Staff: 1,340; Revenue: £186 million"


class TestOwnFeedUrl:
    def test_only_an_http_url_on_the_companys_own_website_is_kept(self):
        own = rules.own_feed_url
        assert own("https://northwind.example/rss", "northwind.example")
        assert own("http://news.northwind.example/feed", "www.northwind.example")
        assert own("https://evil.example/northwind.example", "northwind.example") is None
        assert own("https://northwind.example.evil.example/rss", "northwind.example") is None
        assert own("https://user@northwind.example/rss", "northwind.example") is None
        assert own("file:///etc/passwd", "northwind.example") is None
        assert own("https://northwind.example/rss", None) is None


def test_same_as_routes_the_merge_only_to_a_held_fingerprint():
    from datetime import UTC, datetime

    item = rules.ItemCandidate(
        fingerprint="new", headline="h", summary="s", kind="results", tone="good",
        material=True, source_title="t", source_url="https://x.example/a", quote="q",
        published_at=date(2026, 11, 1), retrieved_at=datetime(2026, 11, 1, tzinfo=UTC),
        service="exa",
    )
    held = {"held-1"}
    assert rules.route_same_as(item, {"same_as": "held-1"}, held).fingerprint == "held-1"
    assert rules.route_same_as(item, {"same_as": "unknown"}, held) is item
    assert rules.route_same_as(item, {}, held) is item
    assert rules.route_same_as(item, {"same_as": 7}, held) is item


def test_a_page_a_held_story_cites_routes_to_that_story():
    item = rules.ItemCandidate(
        fingerprint="reworded", headline="h", summary="s", kind="results", tone="good",
        material=True, source_title="t", source_url="https://x.example/a?utm_source=rss",
        quote="q", published_at=date(2026, 11, 1),
        retrieved_at=datetime(2026, 11, 1, tzinfo=UTC), service="exa",
    )
    held = rules.held_pages([
        ("first", "https://x.example/a", []),
        ("later", "https://x.example/a", []),  # the first story to cite a page keeps it
        ("other", "https://y.example/b", [{"url": "https://x.example/c#top"}]),
    ])
    assert held == {"https://x.example/a": "first", "https://y.example/b": "other",
                    "https://x.example/c": "other"}
    assert rules.route_held_page(item, held).fingerprint == "first"
    assert rules.route_held_page(
        replace(item, source_url="https://x.example/c"), held
    ).fingerprint == "other"
    fresh = replace(item, source_url="https://z.example/new")
    assert rules.route_held_page(fresh, held) is fresh


def test_a_typed_number_is_an_sec_filer_number():
    # Companies House is gone (2026-11-06): a number typed into Follow is an
    # SEC CIK, of any length, with or without its zero padding, and it names
    # its registry so the run reads EDGAR directly instead of searching a name.
    from src.services.research_service import parse_follow_query

    for typed in ("320193", "0000320193", " 2488 "):
        t = parse_follow_query(typed)
        assert t.kind == "company" and t.registry == "sec"
        assert t.company_number == str(int(typed))
    # A UK-style company number is no longer read as one: it is a name.
    uk = parse_follow_query("SC765432")
    assert uk.company_number is None and uk.registry is None
