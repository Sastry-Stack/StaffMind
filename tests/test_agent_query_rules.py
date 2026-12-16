"""The composable tools' query vocabulary — what the model may ask for.

Two kinds of contract live here.

The first is coercion: every filter value the model sends is either converted
or REFUSED BY NAME. A silently dropped filter is the worst outcome available on
this path — the query still runs, returns the whole population, and the answer
describes it as though it were the narrow slice that was asked for. That is the
same failure mode as D17 (filters advertised and ignored), reached from the
other direction.

The second is drift: this table advertises capabilities the SERVICES have to
actually implement. The old design needed a test that scraped the executor's
source for `svc_id ==` branches to keep prompt and executor honest; these read
the services' own definitions instead.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import ClassVar

import pytest

from src.core.exceptions import Validation
from src.services import agent_query_rules as q


class TestTheTableMatchesTheServices:
    """The advertisement may not promise what the executor cannot do."""

    def test_every_opportunity_filter_is_a_real_list_argument(self):
        from src.services.opportunity_service import LIST_FILTER_NAMES

        unknown = set(q.OPPORTUNITY_FILTERS) - set(LIST_FILTER_NAMES)
        assert not unknown, (
            f"advertised to the model but not accepted by OpportunityService."
            f"list(): {sorted(unknown)}"
        )

    def test_every_lead_filter_is_a_real_list_argument(self):
        from src.services.lead_service import LEAD_FILTER_NAMES

        unknown = set(q.LEAD_FILTERS) - set(LEAD_FILTER_NAMES)
        assert not unknown, f"not accepted by LeadService.list(): {sorted(unknown)}"

    def test_no_real_filter_is_left_undescribed(self):
        # The other direction, and the one that fails silently: a filter added
        # to the service that nobody describes here simply never reaches the
        # model, and the capability looks absent rather than unadvertised.
        from src.services.lead_service import LEAD_FILTER_NAMES
        from src.services.opportunity_service import LIST_FILTER_NAMES

        assert set(LIST_FILTER_NAMES) - set(q.OPPORTUNITY_FILTERS) == set()
        assert set(LEAD_FILTER_NAMES) - set(q.LEAD_FILTERS) == set()

    def test_the_breakdowns_offered_are_read_from_the_service_not_restated(self):
        # Proving derivation, not agreement: a dimension added to the service
        # must appear in the advertisement with nothing else edited. A copied
        # tuple would pass an equality check and fail this.
        from src.services.opportunity_service import OpportunityService

        dims = OpportunityService._SUMMARIZE_DIMENSIONS
        invented = "test_only_dimension"
        OpportunityService._SUMMARIZE_DIMENSIONS = {**dims, invented: object()}
        try:
            assert invented in q.ENTITIES["opportunities"].group_by
            assert invented in q.group_by_property()["enum"]
        finally:
            OpportunityService._SUMMARIZE_DIMENSIONS = dims

    def test_the_sort_keys_offered_are_read_from_the_service(self):
        from src.services.opportunity_service import OpportunityService

        real = (
            set(OpportunityService._SORT_COLUMNS)
            | set(OpportunityService._SORT_EXPRESSIONS)
        )
        assert set(q.ENTITIES["opportunities"].sort) == real

    def test_leads_sort_keys_include_the_joined_ones(self):
        # `owner` and `account` sort by another table's NAME, so they live in
        # a second table on the service. Missing them would advertise a sort
        # the grid has but the agent does not.
        assert {"owner", "account"} <= set(q.ENTITIES["leads"].sort)

    def test_a_default_group_by_is_one_of_the_offered_ones(self):
        for name, spec in q.ENTITIES.items():
            if spec.default_group_by is None:
                continue  # listable, not groupable - see the test below
            assert spec.default_group_by in spec.group_by, name

    def test_an_entity_with_no_summarize_offers_no_groupings(self):
        # Accounts and contacts can be LISTED but not broken down: their
        # services have no summarize(). An empty tuple is how the executor
        # comes to say so plainly, instead of offering a dimension it would
        # then refuse.
        for name in ("accounts", "contacts"):
            spec = q.ENTITIES[name]
            assert spec.group_by == ()
            assert spec.default_group_by is None

    def test_every_entity_can_at_least_be_listed(self):
        # The gap this closed: "List our accounts" came back as an
        # out-of-scope refusal, because accounts were not an entity at all.
        for name, spec in q.ENTITIES.items():
            assert spec.filters, name
            assert spec.cite_kind, name

    def test_each_entity_cites_its_own_record_kind(self):
        kinds = {n: s.cite_kind for n, s in q.ENTITIES.items()}
        assert kinds == {
            "opportunities": "opportunity",
            "leads": "lead",
            "accounts": "account",
            "contacts": "contact",
        }

    def test_the_advertised_bucket_ceiling_is_the_one_enforced(self):
        from src.services.aggregation import DEFAULT_MAX_BUCKETS
        from src.services.staffmind_rules import _TOOLS

        prop = _TOOLS["summarize_records"].arg_schema["max_buckets"]
        assert prop["maximum"] == DEFAULT_MAX_BUCKETS


class TestNothingIsSilentlyDropped:
    def test_an_unknown_filter_is_refused_by_name(self):
        with pytest.raises(Validation) as err:
            q.coerce_filters("opportunities", {"customer": "Litware"})
        assert "customer" in str(err.value)
        # ...and the message says what IS available, so the next attempt works.
        assert "account_id" in str(err.value)

    def test_an_unknown_entity_is_refused(self):
        with pytest.raises(Validation) as err:
            q.coerce_filters("contracts", {})
        assert "contracts" in str(err.value)

    def test_filters_must_be_an_object(self):
        with pytest.raises(Validation) as err:
            q.coerce_filters("opportunities", "stage=closing")
        assert "object" in str(err.value)

    def test_an_absent_filter_block_is_not_an_error(self):
        for empty in (None, "", {}):
            assert q.coerce_filters("opportunities", empty) == {}

    def test_blank_values_are_dropped_not_refused(self):
        # The model writes `{"stage": null}` when it means "no stage filter".
        # That is not a mistake worth refusing an answer over.
        assert q.coerce_filters("opportunities", {"stage": None, "q": ""}) == {}


class TestCoercion:
    def test_an_enum_accepts_one_several_or_a_comma_list(self):
        from src.models.opportunity import OppStage

        for value in ("closing", ["closing"], "closing,proposing"):
            out = q.coerce_filters("opportunities", {"stage": value})
            assert all(isinstance(s, OppStage) for s in out["stage"])
        assert len(q.coerce_filters("opportunities", {"stage": "closing,proposing"})["stage"]) == 2

    def test_a_bad_enum_value_names_the_choices(self):
        with pytest.raises(Validation) as err:
            q.coerce_filters("opportunities", {"stage": "negotiating"})
        assert "qualifying" in str(err.value)

    def test_a_uuid_filter_refuses_a_name(self):
        # The model must look the account up first; guessing an id is not a
        # thing it can do, and a silently ignored account filter would return
        # the whole book under one customer's name.
        with pytest.raises(Validation) as err:
            q.coerce_filters("opportunities", {"account_id": "Litware Logistics"})
        assert "Look the record up by name" in str(err.value)

    def test_a_uuid_filter_accepts_ids(self):
        a, b = uuid.uuid4(), uuid.uuid4()
        out = q.coerce_filters("opportunities", {"account_id": [str(a), str(b)]})
        assert out["account_id"] == [a, b]

    def test_money_accepts_the_separators_people_write(self):
        out = q.coerce_filters("opportunities", {"tcv_min": "250,000"})
        assert out["tcv_min"] == Decimal("250000")

    def test_money_beyond_the_column_is_refused_not_passed_to_postgres(self):
        with pytest.raises(Validation) as err:
            q.coerce_filters("opportunities", {"tcv_min": "9" * 20})
        assert "larger than this column can hold" in str(err.value)

    def test_probability_is_bounded(self):
        assert q.coerce_filters("opportunities", {"prob_min": "70"})["prob_min"] == 70
        with pytest.raises(Validation):
            q.coerce_filters("opportunities", {"prob_min": 700})

    def test_booleans_accept_the_words_a_model_writes(self):
        for truthy in (True, "true", "yes", "1"):
            assert q.coerce_filters("opportunities", {"open_only": truthy})["open_only"]
        assert q.coerce_filters("opportunities", {"open_only": "false"})["open_only"] is False
        with pytest.raises(Validation):
            q.coerce_filters("opportunities", {"open_only": "maybe"})

    def test_a_close_window_becomes_dates(self):
        out = q.coerce_filters(
            "opportunities", {"close_from": "2026-01-01", "close_to": "2026-04-01"}
        )
        assert out["close_from"].isoformat() == "2026-01-01"

    def test_an_outcome_window_becomes_an_instant(self):
        # close_outcome_at is a timestamptz. A bare date handed to it is how a
        # quarter boundary quietly lands in the wrong day.
        out = q.coerce_filters("opportunities", {"outcome_from": "2026-01-01"})
        assert out["outcome_from"] == datetime(2026, 1, 1, tzinfo=UTC)

    def test_lead_dates_stay_strings_because_the_service_parses_them(self):
        # LeadService turns a local day into UTC instants itself; re-parsing
        # here would shift the boundary by the user's offset.
        out = q.coerce_filters("leads", {"date_from": "2026-01-01"})
        assert out["date_from"] == "2026-01-01"

    def test_a_malformed_date_is_still_refused(self):
        with pytest.raises(Validation) as err:
            q.coerce_filters("leads", {"date_from": "last tuesday"})
        assert "YYYY-MM-DD" in str(err.value)


class TestFirstPersonQuestions:
    """A question about "my" records must not answer about everyone's.

    A rep who owned NO leads asked how many leads they had. The tools have no
    notion of "mine", so the count came back as every lead in the org and the
    answer presented all 15 as "your leads", with advice on working through
    them. The filter existed; there was no way for the model to say "me".
    """

    def test_me_resolves_to_the_person_asking(self):
        who = uuid.uuid4()
        out = q.coerce_filters(
            "leads", {"owner_user_id": "me"}, actor_user_id=who
        )
        assert out["owner_user_id"] == [who]

    @pytest.mark.parametrize("token", ["me", "Me", "mine", "myself", "self"])
    def test_the_spellings_a_model_actually_writes(self, token):
        who = uuid.uuid4()
        out = q.coerce_filters(
            "opportunities", {"owner_user_id": token}, actor_user_id=who
        )
        assert out["owner_user_id"] == [who]

    def test_a_real_id_still_works_alongside(self):
        who, other = uuid.uuid4(), uuid.uuid4()
        out = q.coerce_filters(
            "opportunities",
            {"owner_user_id": ["me", str(other)]},
            actor_user_id=who,
        )
        assert out["owner_user_id"] == [who, other]

    def test_me_without_a_caller_is_refused_not_ignored(self):
        # Silently dropping it would return everyone's records under the label
        # of one person's - the exact defect this closes.
        with pytest.raises(Validation):
            q.coerce_filters("leads", {"owner_user_id": "me"})

    def test_a_nonsense_token_is_still_refused(self):
        with pytest.raises(Validation):
            q.coerce_filters(
                "leads", {"owner_user_id": "everyone"}, actor_user_id=uuid.uuid4()
            )

    def test_the_schema_tells_the_model_to_use_it(self):
        # The executor can only honour a filter the model thought to send.
        for entity in ("opportunities", "leads"):
            prop = q.filters_schema(entity)["properties"]["owner_user_id"]
            described = prop.get("description") or "".join(
                b.get("description", "") for b in prop.get("oneOf", [])
            )
            assert '"me"' in described, entity


class TestTurningANameIntoAnId:
    """D34. Offering, region and owner filters all want a uuid, and nothing in
    the tool surface produced one - so the model had an id-shaped hole and
    answered about everything instead, which reads like an answer to the
    question that was asked.

    Pure: these are the ranking rules, with no database anywhere near them.
    """

    OFFERINGS: ClassVar[list[tuple[str, str]]] = [
        ("1", "Cloud"),
        ("2", "Cloud Migration"),
        ("3", "Integration"),
        ("4", "Data Engineering"),
        ("5", "Database Services"),
    ]

    def test_an_exact_name_wins_outright(self):
        # "Cloud" is also a prefix of "Cloud Migration". An exact match is
        # never second-guessed, or naming a thing precisely would be the one
        # way to fail to find it.
        m = q.rank_name_matches("Cloud", self.OFFERINGS)
        assert m.id == "1" and m.substituted is None and m.ambiguous == ()

    def test_case_and_spacing_do_not_matter(self):
        assert q.rank_name_matches("  cLoUd  ", self.OFFERINGS).id == "1"

    def test_a_typo_resolves_and_is_declared(self):
        m = q.rank_name_matches("Clud", self.OFFERINGS)
        assert m.id == "1"
        # Declared, so the caller can say which name it used. A silent swap is
        # the whole defect.
        assert m.substituted == "Cloud"

    def test_a_shortened_name_resolves_and_is_declared(self):
        m = q.rank_name_matches("Cloud Mig", self.OFFERINGS)
        assert m.id == "2" and m.substituted == "Cloud Migration"

    def test_a_prefix_two_things_share_is_a_question(self):
        # "Data" is contained by two offerings. Picking either would be a coin
        # toss reported as a fact.
        m = q.rank_name_matches("Data", self.OFFERINGS)
        assert m.id is None
        assert set(m.ambiguous) == {"Data Engineering", "Database Services"}

    def test_a_name_resembling_nothing_resolves_to_nothing(self):
        m = q.rank_name_matches("Zzyzx", self.OFFERINGS)
        assert m == q.NameMatch()

    def test_two_records_with_one_name_is_a_question_not_a_guess(self):
        m = q.rank_name_matches("Cloud", [("1", "Cloud"), ("2", "Cloud")])
        assert m.id is None and len(m.ambiguous) == 2

    def test_nothing_to_match_against_is_not_a_crash(self):
        assert q.rank_name_matches("Cloud", []) == q.NameMatch()
        assert q.rank_name_matches("", self.OFFERINGS) == q.NameMatch()

    def test_a_typo_that_still_points_somewhere_is_followed(self):
        # "Servcies A" is a typo, but the trailing letter says which one is
        # meant. Refusing here would make the matcher useless for the case it
        # exists to serve.
        m = q.rank_name_matches("Servcies A", [("1", "Services A"), ("2", "Services B")])
        assert m.id == "1" and m.substituted == "Services A"

    def test_a_typo_that_points_at_both_equally_is_asked_about(self):
        # No suffix, so both candidates score identically: the winner is not
        # ahead at all, let alone by the margin.
        m = q.rank_name_matches("Servcies", [("1", "Services A"), ("2", "Services B")])
        assert m.id is None and len(m.ambiguous) == 2

    def test_the_thresholds_are_ordered_sensibly(self):
        assert q.NAME_MENTION_MIN < q.NAME_SUBSTITUTE_MIN
        assert 0 < q.NAME_MARGIN < 1


class TestTheSchemaIsTheSameTable:
    """Advertisement and execution generated from one definition."""

    @pytest.mark.parametrize("entity", sorted(q.ENTITIES))
    def test_the_schema_offers_exactly_the_filters_the_executor_accepts(self, entity):
        schema = q.filters_schema(entity)
        assert set(schema["properties"]) == set(q.ENTITIES[entity].filters)
        # An unadvertised field cannot be smuggled in.
        assert schema["additionalProperties"] is False

    @pytest.mark.parametrize("entity", sorted(q.ENTITIES))
    def test_every_advertised_field_carries_a_description(self, entity):
        for name, prop in q.filters_schema(entity)["properties"].items():
            described = prop.get("description") or any(
                b.get("description") for b in prop.get("oneOf", [])
            )
            assert described, f"{entity}.{name} is advertised with no explanation"

    def test_enum_choices_come_from_the_enum_itself(self):
        from src.models.opportunity import OppStage

        prop = q.filters_schema("opportunities")["properties"]["stage"]
        leaf = prop["oneOf"][0]
        assert leaf["enum"] == [s.value for s in OppStage]

    def test_the_shared_filters_use_any_of_so_both_entities_accept_them(self):
        # `q` and `owner_user_id` are valid on BOTH entities. Under `oneOf`
        # (exactly one branch) they would be rejected as ambiguous by every
        # validator in the chain.
        combined = q.composable_filters_schema()
        assert "anyOf" in combined and "oneOf" not in combined
        shared = set(q.OPPORTUNITY_FILTERS) & set(q.LEAD_FILTERS)
        assert {"q", "owner_user_id", "has_promise"} <= shared

    def test_group_by_says_which_entity_owns_each_dimension(self):
        prop = q.group_by_property()
        # The enum cannot express "these depend on that argument", so the
        # description has to — and the executor refuses a mismatch by name.
        assert "opportunities:" in prop["description"]
        assert "leads:" in prop["description"]
        assert set(prop["enum"]) == {
            g for spec in q.ENTITIES.values() for g in spec.group_by
        }
