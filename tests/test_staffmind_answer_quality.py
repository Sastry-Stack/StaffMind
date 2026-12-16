"""Unit tests — the five Ask StaffMind defects found by the 2026-07-27 live ladder.

Each test names a real failure observed against live Claude with 24 questions
(12 as a rep, 12 as an exec). They are pure: no DB, no network.

  C1  the model drafted a real follow-up (correct opportunity + contact +
      subject) and StaffMind replied "I couldn't map that to something I can do"
      — the anti-fabrication guard fired because ACTION tools don't populate
      `tool_results`, so a success was overwritten with a refusal.
  C2  a raw Microsoft-Agent-Framework string, "Function invocation limit
      reached before a final answer could be produced.", was shown to a user.
  C5  "hello" returned the full out-of-scope paragraph.

C3b was found while writing THESE tests: the C3 fix enumerated the supported
plan services in the planner prompt, but advertised `group_by` values
(`account`, `region`) that the executor never implemented — they fell through
to a single bucket named "all", so "pipeline by account" would have returned
the grand total labelled as one account. That is the same prompt-vs-executor
disagreement C3 itself was, so the structural guards below now assert the
prompt and the executor agree, in both directions.
"""

from __future__ import annotations

import pytest

from src.services.staffmind_rules import (
    GREETING_REPLY,
    is_conversational_opener,
    is_runtime_ceiling_text,
)
from src.services.pipeline_query import (
    PIPELINE_QUERY_SYSTEM_PROMPT,
    SUPPORTED_GROUP_BY,
    SUPPORTED_SERVICES,
    _canonical_service,
    _handled_service_names,
    bucket_of,
)


class TestC5Greeting:
    """A greeting should be greeted, not lectured."""

    @pytest.mark.parametrize(
        "text",
        ["hello", "Hi", "  hey there  ", "good morning", "yo", "hi staffmind",
         "thanks", "thank you!", "hello?"],
    )
    def test_openers_are_recognised(self, text):
        assert is_conversational_opener(text) is True

    @pytest.mark.parametrize(
        "text",
        [
            "How many open opportunities do I have?",
            "hi — which deals are at risk?",          # a greeting WITH a question
            "good morning, what should I focus on today?",
            "thanks, now show me the pipeline",
            "",
        ],
    )
    def test_real_questions_are_not_treated_as_greetings(self, text):
        assert is_conversational_opener(text) is False

    def test_the_reply_is_short_and_offers_a_way_in(self):
        assert len(GREETING_REPLY) < 400, "a greeting must not be a wall of text"
        assert "?" in GREETING_REPLY, "invite the user to ask something"
        # It must not read like a refusal.
        assert "couldn't map" not in GREETING_REPLY
        assert "can only work with" not in GREETING_REPLY


class TestC2RuntimeCeiling:
    """A framework's internal error is never an answer."""

    def test_the_maf_limit_sentinel_is_detected(self):
        assert is_runtime_ceiling_text(
            "Function invocation limit reached before a final answer could be produced."
        ) is True

    def test_detection_is_case_and_whitespace_tolerant(self):
        assert is_runtime_ceiling_text(
            "  function invocation LIMIT REACHED before a final answer  "
        ) is True

    def test_maximum_iterations_phrasing_is_also_caught(self):
        assert is_runtime_ceiling_text("Maximum iterations reached.") is True

    @pytest.mark.parametrize(
        "text",
        [
            "You have 11 open opportunities.",
            "",
            "The deal is at risk because engagement has limits on the buyer side.",
        ],
    )
    def test_real_answers_are_not_flagged(self, text):
        assert is_runtime_ceiling_text(text) is False


class TestC3PlanContract:
    """The planner prompt and the executor must agree, in BOTH directions.

    C3's root cause was disagreement: the prompt showed one example, the model
    invented a name, the executor said "unsupported plan service", and the user
    was told "nothing to report" about data plainly visible in the UI. These
    are structural guards, so the next person to add a shape cannot reopen it.
    """

    def test_every_advertised_service_is_actually_handled(self):
        """A shape the prompt promises must exist, or we invite the C3 bug."""
        assert SUPPORTED_SERVICES == _handled_service_names(), (
            "SUPPORTED_SERVICES and the executor's `svc_id ==` branches have "
            "drifted apart"
        )

    def test_every_supported_service_appears_in_the_prompt(self):
        for svc in SUPPORTED_SERVICES:
            assert svc in PIPELINE_QUERY_SYSTEM_PROMPT, (
                f"{svc} is executable but the planner is never told it exists"
            )

    def test_every_alias_resolves_to_a_real_shape(self):
        """A typo'd alias would silently cost a user their answer."""
        for alias in (
            "opportunities.value_by_stage",
            "pipeline.by_stage",
            "opportunities.by_stage",
            "opportunities.total_by_stage",
        ):
            assert _canonical_service(alias) in SUPPORTED_SERVICES

    def test_a_real_service_name_passes_through_untouched(self):
        assert _canonical_service("opportunities.summary") == "opportunities.summary"
        assert _canonical_service("  opportunities.list  ") == "opportunities.list"

    def test_a_genuinely_unknown_name_is_not_silently_rewritten(self):
        """It must reach the executor and be REFUSED, not guessed at."""
        assert _canonical_service("weather.today") == "weather.today"
        assert _canonical_service("weather.today") not in SUPPORTED_SERVICES


class TestC3bGroupByHonesty:
    """C3b — every group_by the prompt advertises must really bucket.

    Before this, the prompt offered `account` and `region`; `bucket_of`
    implemented neither, so every deal landed in one bucket named "all" and the
    grand total would have been presented as a single account's pipeline. A
    confidently wrong number is worse than a refusal.
    """

    def test_advertised_group_by_values_are_all_implemented(self):
        advertised = PIPELINE_QUERY_SYSTEM_PROMPT.split("group_by: ")[1]
        advertised = advertised.split(",")[0].split(")")[0]
        for dim in advertised.split("|"):
            assert dim.strip() in SUPPORTED_GROUP_BY, (
                f"the prompt offers group_by={dim.strip()!r} but the executor "
                "cannot bucket by it"
            )

    @pytest.mark.parametrize("dim", sorted(SUPPORTED_GROUP_BY))
    def test_each_supported_dimension_is_in_the_prompt(self, dim):
        assert dim in PIPELINE_QUERY_SYSTEM_PROMPT

    def test_an_unsupported_dimension_raises_instead_of_collapsing(self):
        """The old behaviour returned "all" — one bucket holding everything."""
        with pytest.raises(ValueError, match="group_by"):
            bucket_of(object(), "account")

    def test_bucket_of_uses_the_named_dimension(self):
        class _Opp:
            class _S:
                value = "PROPOSAL"

            class _H:
                value = "WARM"

            stage = _S()
            heat = _H()
            owner_user_id = "u-1"
            close_outcome = None

        o = _Opp()
        assert bucket_of(o, "stage") == "PROPOSAL"
        assert bucket_of(o, "heat") == "WARM"
        assert bucket_of(o, "owner") == "u-1"
        assert bucket_of(o, "close_outcome") == "open"
