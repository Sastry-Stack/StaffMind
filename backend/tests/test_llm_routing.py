
from __future__ import annotations

import pytest

from src.services.llm_routing import (
    AGENT_CLASS,
    model_price,
    parse_routes,
    resolve_model,
)


class TestParseRoutes:
    def test_parses_comma_separated_key_value_pairs(self):
        assert parse_routes("extraction=gpt-4o-mini,reasoning=claude-3-5-sonnet") == {
            "extraction": "gpt-4o-mini",
            "reasoning": "claude-3-5-sonnet",
        }

    def test_tolerates_whitespace_and_empty_segments(self):
        assert parse_routes(" extraction = a , , reasoning=b , ") == {
            "extraction": "a",
            "reasoning": "b",
        }

    def test_garbage_is_ignored_not_fatal(self):
        assert parse_routes("no-equals-sign") == {}
        assert parse_routes("=novalue,key=") == {}
        assert parse_routes("") == {}
        assert parse_routes(None) == {}


class TestResolveModel:
    ROUTES = {
        "AGT-05": "per-agent-model",
        "extraction": "class-model",
    }

    def test_exact_agent_route_wins(self):
        assert resolve_model("AGT-05", self.ROUTES, "default-model") == "per-agent-model"

    def test_falls_back_to_the_agent_class(self):
        assert AGENT_CLASS["AGT-16"] == "extraction"
        assert resolve_model("AGT-16", self.ROUTES, "default-model") == "class-model"

    def test_falls_back_to_the_default_when_no_route_matches(self):
        assert resolve_model("AGT-COACH", self.ROUTES, "default-model") == "default-model"

    def test_unknown_agent_id_never_raises(self):
        assert resolve_model("AGT-DOES-NOT-EXIST", self.ROUTES, "d") == "d"
        assert resolve_model("", {}, "d") == "d"
        assert resolve_model(None, {}, "d") == "d"

    def test_empty_routes_always_yields_the_default(self):
        assert resolve_model("AGT-05", {}, "default-model") == "default-model"

    def test_every_rostered_class_is_a_known_bucket(self):
        assert set(AGENT_CLASS.values()) <= {"extraction", "narration", "reasoning"}


class TestModelPrice:
    def test_known_model_returns_input_and_output_rates(self):
        rate_in, rate_out = model_price("gpt-4o-mini")
        assert rate_in > 0 and rate_out > 0

    def test_unknown_model_prices_at_zero_rather_than_guessing(self):
        assert model_price("some-model-we-have-never-seen") == (0.0, 0.0)

    def test_lookup_is_case_and_prefix_insensitive(self):
        assert model_price("openai/GPT-4o-mini") == model_price("gpt-4o-mini")
