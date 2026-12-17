
from __future__ import annotations

import asyncio
from typing import Any

import pytest

from src.agents.tools import (
    STAFFMIND_CATALOG,
    StaffMindTurnAccumulator,
    _typed,
    build_read_only_runtime_tools,
    staffmind_tool_input_schema,
    dispatch_staffmind_tool,
    registered_tool_names,
)
from src.core.exceptions import Validation
from src.services.staffmind_rules import honest_empty_required


def test_catalog_and_dispatch_stay_in_lockstep():
    assert registered_tool_names() == sorted(STAFFMIND_CATALOG.keys())


def test_typed_coercion_contract():
    assert _typed({"hours": "24"}) == {"hours": 24}
    assert _typed({"limit": 5.0}) == {"limit": 5}
    assert _typed({"fiscal_year": "2026"}) == {"fiscal_year": 2026}
    assert _typed({"question": "how many deals?"}) == {"question": "how many deals?"}
    assert _typed({"hours": "not-a-number"}) == {}
    assert _typed({}) == {}


async def test_unknown_tool_fails_closed_with_parity_message():
    with pytest.raises(Validation, match="Unknown tool: 'made_up'"):
        await dispatch_staffmind_tool(object(), object(), "made_up", {})


async def test_dispatch_invokes_service_method_with_typed_args():
    calls: dict[str, Any] = {}

    class FakeService:
        async def _tool_what_changed(self, hours: int):
            calls["hours"] = hours
            return [{"cite": "notif:1", "label": "x"}]

    rows = await dispatch_staffmind_tool(FakeService(), object(), "what_changed", {"hours": "48"})
    assert calls["hours"] == 48
    assert rows[0]["cite"] == "notif:1"


async def test_dispatch_enforces_wall_clock_bound():
    class HangingService:
        async def _tool_my_focus(self):
            await asyncio.sleep(5)
            return []

    with pytest.raises(asyncio.TimeoutError):
        await dispatch_staffmind_tool(HangingService(), object(), "my_focus", {}, timeout_s=0.05)


def test_accumulator_records_real_evidence_cites():
    acc = StaffMindTurnAccumulator()
    acc.record_rows("my_focus", [{"cite": "opp:1", "label": "Acme"}])
    assert acc.evidence_ids == {"opp:1"}


def test_accumulator_refusal_rows_are_shown_but_never_citable():
    acc = StaffMindTurnAccumulator()
    acc.record_rows(
        "revenue_review",
        [{"cite": "revenue_review:leadership_only", "label": "Leadership only",
          "detail": "leadership surface", "non_evidence": True}],
    )
    assert acc.tool_results["revenue_review"]
    assert acc.evidence_ids == set()


def test_accumulator_extra_cites_recorded_but_refusal_extra_ignored():
    acc = StaffMindTurnAccumulator()
    acc.record_rows("briefing", [{"cite": "briefing:2026", "extra_cites": ["assessment:9"]}])
    assert acc.evidence_ids == {"briefing:2026", "assessment:9"}


def test_accumulator_keeps_both_results_when_a_tool_is_called_twice():
    acc = StaffMindTurnAccumulator()
    acc.record_rows("find_records", [{"cite": "opportunity:1"}, {"cite": "opportunity:2"}])
    acc.record_rows("find_records", [])

    rows = acc.tool_results["find_records"]
    assert len(rows) == 2, "the second, empty call erased the first call's rows"
    assert acc.evidence_ids == {"opportunity:1", "opportunity:2"}
    assert honest_empty_required(acc.tool_results) is False


def test_accumulator_trace_counts_every_call_not_just_the_last():
    acc = StaffMindTurnAccumulator()
    acc.record_rows("find_records", [{"cite": "opportunity:1"}])
    acc.record_rows("find_records", [{"cite": "opportunity:2"}, {"cite": "opportunity:3"}])
    assert acc.trace_tools["find_records"] == 3


def test_a_turn_whose_tools_all_returned_nothing_is_still_honest_empty():
    acc = StaffMindTurnAccumulator()
    acc.record_rows("find_records", [])
    acc.record_rows("find_records", [])
    assert honest_empty_required(acc.tool_results) is True


async def test_a_failing_tool_is_recorded_so_it_cannot_masquerade_as_out_of_scope():
    class BoomService:
        async def _tool_my_focus(self):
            raise RuntimeError("database is on fire")

    acc = StaffMindTurnAccumulator()
    specs = build_read_only_runtime_tools(BoomService(), object(), acc)
    handler = next(sp.handler for sp in specs if sp.name == "my_focus")

    with pytest.raises(RuntimeError):
        await handler({})

    rows = acc.tool_results["my_focus"]
    assert len(rows) == 1
    assert rows[0]["non_evidence"] is True
    assert "could not run" in rows[0]["label"]
    assert acc.evidence_ids == set()
    assert honest_empty_required(acc.tool_results) is False


def test_accumulator_remembers_the_name_of_each_cited_record():
    acc = StaffMindTurnAccumulator()
    acc.record_rows(
        "opportunity_lookup",
        [{"cite": "opportunity:abc", "label": "Litware Logistics", "detail": "stage proposing"}],
    )
    assert acc.evidence_labels == {"opportunity:abc": "Litware Logistics"}


def test_extra_cites_do_not_borrow_the_parent_rows_name():
    acc = StaffMindTurnAccumulator()
    acc.record_rows(
        "revenue_briefing",
        [{"cite": "briefing:2026", "label": "Executive summary",
          "extra_cites": ["assessment:9", "opportunity:xyz"]}],
    )
    assert acc.evidence_ids == {"briefing:2026", "assessment:9", "opportunity:xyz"}
    assert acc.evidence_labels == {"briefing:2026": "Executive summary"}


def test_a_refusal_row_contributes_no_name():
    acc = StaffMindTurnAccumulator()
    acc.record_rows(
        "revenue_review",
        [{"cite": "revenue_review:leadership_only", "label": "Leadership only",
          "non_evidence": True}],
    )
    assert acc.evidence_labels == {}


def test_schema_still_emits_a_plain_scalar_for_the_original_tools():
    schema = staffmind_tool_input_schema("what_changed")
    assert schema["properties"]["hours"] == {"type": "integer"}
    assert schema["additionalProperties"] is False
    assert "required" not in schema, "an all-optional tool must not gain a required list"


def test_a_tool_can_describe_a_structured_argument():
    from src.agents import tools as tools_mod
    from src.services.staffmind_rules import ToolSpec

    probe = "structured_arg_probe"
    spec = ToolSpec(
        name=probe,
        description="probe",
        args=("entity", "filters", "limit"),
        arg_schema={
            "entity": {"type": "string", "enum": ["opportunities", "leads"]},
            "filters": {
                "type": "object",
                "properties": {"stage": {"type": "array", "items": {"type": "string"}}},
                "additionalProperties": False,
            },
        },
        required=("entity",),
    )
    previous = tools_mod.STAFFMIND_CATALOG.get(probe)
    tools_mod.STAFFMIND_CATALOG[probe] = spec
    try:
        schema = staffmind_tool_input_schema(probe)
        assert schema["properties"]["entity"]["enum"] == ["opportunities", "leads"]
        assert schema["properties"]["filters"]["type"] == "object"
        assert schema["properties"]["filters"]["properties"]["stage"]["items"] == {"type": "string"}
        assert schema["properties"]["limit"] == {"type": "integer"}
        assert schema["required"] == ["entity"]
    finally:
        if previous is None:
            tools_mod.STAFFMIND_CATALOG.pop(probe, None)
        else:
            tools_mod.STAFFMIND_CATALOG[probe] = previous


def test_a_structured_value_is_never_silently_dropped_by_coercion():
    out = _typed({"limit": {"stage": ["proposing"]}, "hours": "24", "entity": "opportunities"})
    assert out["limit"] == {"stage": ["proposing"]}, "a structured arg was coerced away"
    assert out["hours"] == 24, "scalar coercion must still apply"
    assert out["entity"] == "opportunities"
    assert _typed({"limit": ["a", "b"]})["limit"] == ["a", "b"]


def test_a_genuinely_bad_scalar_is_still_dropped_so_the_tool_default_wins():
    assert _typed({"hours": "not-a-number"}) == {}
