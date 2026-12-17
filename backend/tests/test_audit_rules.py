
from __future__ import annotations

from src.services.audit_rules import (
    CATEGORY_FIELD_CHANGE,
    CATEGORY_LIFECYCLE,
    CATEGORY_SYSTEM,
    DENIED_CONTEXT_KEYS,
    FK_FIELDS,
    ENTITY_TYPE_LABELS,
    action_label,
    categorize,
    category_label,
    display_value,
    entity_type_label,
    field_label,
    humanize_action,
    is_excluded_from_staffmind_log,
    normalize,
)


def _by_field(entry) -> dict:
    return {d.field: d for d in entry.changes}


class TestNestedChangesShape:

    def test_reads_a_nested_prior_new_pair(self):
        e = normalize("account.updated", {
            "changes": {"name": {"prior": "Acme", "new": "Acme Corp"}},
        })
        d = _by_field(e)["name"]
        assert (d.previous, d.current) == ("Acme", "Acme Corp")
        assert d.previous_missing is False
        assert d.label == "Name"

    def test_reads_every_field_in_one_update(self):
        e = normalize("opportunity.details_updated", {
            "changes": {
                "tcv_amount": {"prior": "1000", "new": "2000"},
                "tcv_currency": {"prior": "USD", "new": "EUR"},
                "expected_close_date": {"prior": None, "new": "2026-09-01"},
            },
        })
        assert set(_by_field(e)) == {"tcv_amount", "tcv_currency", "expected_close_date"}

    def test_a_pair_with_no_prior_key_is_marked_missing_not_empty(self):
        e = normalize("account.updated", {"changes": {"phone": {"new": "+1 415"}}})
        d = _by_field(e)["phone"]
        assert d.previous_missing is True
        assert d.previous is None

    def test_a_bare_value_under_changes_is_the_new_value(self):
        e = normalize("account.updated", {"changes": {"phone": "+1 415"}})
        d = _by_field(e)["phone"]
        assert (d.current, d.previous_missing) == ("+1 415", True)


class TestParallelDictShape:

    def test_pairs_changed_against_prior_by_field(self):
        e = normalize("lead.updated", {
            "prior": {"currency": None},
            "changed": {"currency": "USD"},
        })
        d = _by_field(e)["currency"]
        assert (d.previous, d.current) == (None, "USD")
        assert d.previous_missing is False

    def test_a_field_absent_from_prior_is_marked_missing(self):
        e = normalize("lead.updated", {
            "prior": {}, "changed": {"estimated_value": "5000"},
        })
        assert _by_field(e)["estimated_value"].previous_missing is True

    def test_changes_wins_when_both_keys_somehow_appear(self):
        e = normalize("account.updated", {
            "changes": {"name": {"prior": "A", "new": "B"}},
            "changed": {"phone": "x"},
            "prior": {"phone": None},
        })
        fields = _by_field(e)
        assert fields["name"].current == "B"
        assert "phone" in fields


class TestFlatShape:
    def test_owner_change_is_attributed_to_the_owner_field(self):
        e = normalize("opportunity.owner_changed", {
            "prior": "ec3b631d-cb5a-49f0-a5a7-492e6d9e712f",
            "new": "aa5461e2-29ec-4695-9a15-f4f278ad18b5",
        })
        d = _by_field(e)["owner_user_id"]
        assert d.label == "Owner"
        assert d.fk_kind == "user"

    def test_scalar_changes_name_their_own_field(self):
        for action, expected in (
            ("opportunity.probability_changed", "probability_pct"),
            ("opportunity.heat_changed", "heat"),
            ("opportunity.promise_set", "has_promise"),
            ("lead.mql_scored", "score"),
        ):
            e = normalize(action, {"prior": 1, "new": 2})
            assert expected in _by_field(e), action

    def test_bant_stores_dicts_in_the_flat_shape(self):
        e = normalize("lead.bant_updated", {
            "prior": {"budget": None}, "new": {"budget": True},
        })
        d = _by_field(e)["budget"]
        assert (d.previous, d.current) == (None, True)
        assert d.label == "Budget confirmed"

    def test_an_unmapped_flat_action_yields_no_phantom_field(self):
        e = normalize("something.unmapped", {"prior": "a", "new": "b"})
        assert e.changes == []
        assert e.detail["prior"] == "a"


class TestTransitionShape:
    def test_stage_change_reads_from_and_to(self):
        e = normalize("opportunity.stage_changed", {
            "to": "developing", "from": "qualifying", "reason": None,
        })
        d = _by_field(e)["stage"]
        assert (d.previous, d.current) == ("qualifying", "developing")
        assert d.label == "Stage"

    def test_a_regression_reason_survives_as_detail(self):
        e = normalize("opportunity.stage_changed", {
            "from": "closing", "to": "proposing", "reason": "budget pulled",
        })
        assert e.detail["reason"] == "budget pulled"

    def test_lead_status_transition_uses_the_status_field(self):
        e = normalize("lead.status_changed", {
            "from": "new", "to": "engaged", "direction": "forward", "reason": None,
        })
        assert "status" in _by_field(e)
        assert e.detail["direction"] == "forward"


class TestArbitraryShape:
    def test_a_domain_payload_becomes_detail_not_a_fake_diff(self):
        e = normalize("claim.status_refreshed", {
            "msa": "countersigned", "nda": None, "sow": "sent_to_customer",
        })
        assert e.changes == []
        assert e.detail["msa"] == "countersigned"
        assert "nda" not in e.detail

    def test_an_empty_context_is_not_an_error(self):
        e = normalize("account.created", {})
        assert e.changes == [] and e.detail == {}

    def test_none_context_is_tolerated(self):
        assert normalize("account.created", None).changes == []


class TestCategories:
    def test_clm_polling_is_system_not_a_change(self):
        assert categorize("claim.status_refreshed") == CATEGORY_SYSTEM

    def test_agent_and_notification_traffic_is_system(self):
        for a in ("agent.budget_charged", "notification.enqueued",
                  "deal_coach.assessed", "bob.closed_won_pushed"):
            assert categorize(a) == CATEGORY_SYSTEM, a

    def test_real_edits_are_field_changes(self):
        for a in ("account.updated", "opportunity.stage_changed",
                  "lead.owner_changed", "lead.bant_updated"):
            assert categorize(a) == CATEGORY_FIELD_CHANGE, a

    def test_creation_and_deletion_are_lifecycle_not_diffs(self):
        for a in ("account.created", "lead.converted", "opportunity.closed_won_hard",
                  "opportunity.deleted", "lead.mql_approved"):
            assert categorize(a) == CATEGORY_LIFECYCLE, a


class TestScopeAndRedaction:
    def test_auth_rows_are_excluded_whatever_entity_they_are_filed_under(self):
        assert is_excluded_from_staffmind_log("auth.user_provisioned", "users") is True
        assert is_excluded_from_staffmind_log("auth.login.fail", "accounts") is True

    def test_outbound_mail_rows_are_excluded(self):
        assert is_excluded_from_staffmind_log("email.captured_locally", "organizations") is True

    def test_staffmind_records_are_included(self):
        for et in ("accounts", "leads", "opportunities", "contacts"):
            assert is_excluded_from_staffmind_log("account.updated", et) is False

    def test_identity_secrets_are_never_rendered(self):
        e = normalize("auth.user_provisioned", {
            "email": "a@b.com", "entra_object_id": "6a62acfe-secret",
        })
        assert "entra_object_id" not in e.detail
        assert e.detail["email"] == "a@b.com"

    def test_the_denylist_applies_inside_nested_values(self):
        e = normalize("account.updated", {
            "changes": {"config": {"prior": {"api_key": "k"}, "new": {"api_key": "k2"}}},
        })
        d = _by_field(e)["config"]
        assert "api_key" not in (d.previous or {})
        assert "api_key" not in (d.current or {})

    def test_every_denied_key_is_lowercase_and_nonempty(self):
        assert DENIED_CONTEXT_KEYS
        assert all(k and k == k.lower() for k in DENIED_CONTEXT_KEYS)


class TestLabels:
    def test_the_purge_typo_is_mapped_not_rendered(self):
        assert action_label("opportunitie.purged") == "Opportunity permanently removed"

    def test_an_unmapped_action_still_reads_as_english(self):
        label = action_label("lead.some_brand_new_thing")
        assert "_" not in label
        assert label == "Some brand new thing"

    def test_humanize_handles_a_dotted_code_without_an_entity_prefix(self):
        assert "_" not in humanize_action("standalone_code")

    def test_fk_fields_lose_their_id_suffix_in_labels(self):
        assert field_label("industry_type_id") == "Industry"
        assert field_label("owner_user_id") == "Owner"
        assert field_label("some_other_id") == "Some other"

    def test_no_mapped_label_contains_snake_case(self):
        from src.services.audit_rules import ACTION_LABELS, FIELD_LABELS

        for src in (ACTION_LABELS, FIELD_LABELS):
            for key, label in src.items():
                assert "_" not in label, f"{key} -> {label}"

    def test_every_fk_field_has_a_human_label(self):
        for name in FK_FIELDS:
            assert not field_label(name).endswith("Id"), name


class TestDisplayValue:
    def test_none_stays_none_so_the_caller_decides_the_wording(self):
        assert display_value(None) is None
        assert display_value("   ") is None

    def test_booleans_read_as_yes_no(self):
        assert display_value(True) == "Yes"
        assert display_value(False) == "No"

    def test_stored_enum_values_are_humanized(self):
        assert display_value("closed_won") == "Closed won"
        assert display_value("attempting_contact") == "Attempting contact"

    def test_single_word_enums_are_humanized_too(self):
        assert display_value("developing") == "Developing"
        assert display_value("qualifying") == "Qualifying"
        assert display_value("cold") == "Cold"

    def test_ordinary_text_is_left_alone(self):
        assert display_value("Acme Corp") == "Acme Corp"

    def test_addresses_domains_and_paths_are_never_title_cased(self):
        for raw in ("a@b.com", "acme.com", "https://x.io/a", "some/path"):
            assert display_value(raw) == raw

    def test_numeric_strings_are_left_alone(self):
        assert display_value("5000") == "5000"
        assert display_value("2026-09-01") == "2026-09-01"

    def test_numbers_render(self):
        assert display_value(70) == "70"


class TestReaderFacingLabels:

    def test_every_category_has_a_human_label(self):
        for category in (CATEGORY_FIELD_CHANGE, CATEGORY_LIFECYCLE, CATEGORY_SYSTEM):
            label = category_label(category)
            assert "_" not in label, f"{category} label still carries an underscore"
            assert label[0].isupper()

    def test_category_label_never_returns_the_raw_code(self):
        assert category_label(CATEGORY_FIELD_CHANGE) == "Field change"
        assert "_" not in category_label("some_new_category")

    def test_entity_types_read_singular_and_human(self):
        assert entity_type_label("opportunities") == "Opportunity"
        assert entity_type_label("approval_requests") == "Approval"
        assert entity_type_label("quotes") == "Proposal"

    def test_no_mapped_entity_label_carries_a_table_name(self):
        for table, label in ENTITY_TYPE_LABELS.items():
            assert "_" not in label, f"{table} label still carries an underscore"
            assert not label.endswith("s"), f"{table} label is not singular"

    def test_an_unmapped_table_still_reads_as_english(self):
        assert entity_type_label("service_offerings") == "Service offering"
        assert entity_type_label("region") == "Region"


class TestIntentLabels:
    def test_every_registered_intent_has_a_label(self):
        from src.services.action_engine import _REGISTRY
        from src.services.audit_rules import INTENT_LABELS

        missing = sorted(set(_REGISTRY) - set(INTENT_LABELS))
        assert missing == [], (
            f"intents with no reader-facing label: {missing}. Without one they "
            "reach the user as their dispatch key."
        )

    def test_every_intent_status_has_a_label(self):
        from src.models.action_intent import IntentStatus
        from src.services.audit_rules import INTENT_STATUS_LABELS

        missing = sorted(
            {s.value for s in IntentStatus} - set(INTENT_STATUS_LABELS)
        )
        assert missing == []

    def test_no_label_is_snake_case(self):
        from src.services.audit_rules import INTENT_LABELS, INTENT_STATUS_LABELS

        for label in (*INTENT_LABELS.values(), *INTENT_STATUS_LABELS.values()):
            assert "_" not in label, label
            assert label[:1].isupper(), label

    def test_an_unmapped_intent_still_reads_as_english(self):
        from src.services.audit_rules import intent_label, intent_status_label

        assert intent_label("some_future_intent") == "Some future intent"
        assert intent_status_label("half_done") == "Half done"

    def test_the_reported_row_reads_as_english(self):
        from src.services.audit_rules import intent_label, intent_status_label

        assert intent_label("send_proposal") == "Proposal sent"
        assert intent_status_label("executed") == "Done"

    def test_action_engine_no_longer_carries_its_own_map(self):
        import pathlib
        import re

        raw = pathlib.Path("src/services/action_engine.py").read_text(encoding="utf-8")
        src = re.sub(r"^\s*#.*$", "", raw, flags=re.MULTILINE)
        assert '"record_meeting_summary": "Scribe saved your meeting summary"' not in src
        assert 'f"{intent.intent_type} executed"' not in src

