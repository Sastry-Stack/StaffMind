"""Tool Registry contracts (ADR-009) — catalog⇄dispatch lock-step, typed
coercion, fail-closed validation, and the timeout bound.

The registry is the execution half of staffmind_rules' written law ("add
capabilities as tools in _TOOLS … never as freestyle prompt powers"): every
catalog entry must dispatch, every dispatch entry must be cataloged, and no
tool may hang an agent turn.
"""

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
    """A tool in the catalog with no dispatch (or vice versa) is a defect —
    this is the registry-honesty lint for the tool surface."""
    assert registered_tool_names() == sorted(STAFFMIND_CATALOG.keys())


def test_typed_coercion_contract():
    assert _typed({"hours": "24"}) == {"hours": 24}
    assert _typed({"limit": 5.0}) == {"limit": 5}
    assert _typed({"fiscal_year": "2026"}) == {"fiscal_year": 2026}
    # Unknown keys pass through untouched (tools do final parsing).
    assert _typed({"question": "how many deals?"}) == {"question": "how many deals?"}
    # Invalid values are DROPPED so the tool's own default applies.
    assert _typed({"hours": "not-a-number"}) == {}
    assert _typed({}) == {}


async def test_unknown_tool_fails_closed_with_parity_message():
    with pytest.raises(Validation, match="Unknown tool: 'made_up'"):
        await dispatch_staffmind_tool(object(), object(), "made_up", {})


async def test_dispatch_invokes_service_method_with_typed_args():
    """The registry routes to the service implementation and applies the
    typed contract on the way through."""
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
    """A leadership-only / not-found refusal row is visible to the model (so it
    can decline honestly) but must NOT enter the citation set — a fabricated
    claim can't borrow its id to look grounded (MED-1)."""
    acc = StaffMindTurnAccumulator()
    acc.record_rows(
        "revenue_review",
        [{"cite": "revenue_review:leadership_only", "label": "Leadership only",
          "detail": "leadership surface", "non_evidence": True}],
    )
    # The row is retained for the model to see...
    assert acc.tool_results["revenue_review"]
    # ...but is NOT a citable evidence id.
    assert acc.evidence_ids == set()


def test_accumulator_extra_cites_recorded_but_refusal_extra_ignored():
    acc = StaffMindTurnAccumulator()
    acc.record_rows("briefing", [{"cite": "briefing:2026", "extra_cites": ["assessment:9"]}])
    assert acc.evidence_ids == {"briefing:2026", "assessment:9"}


# ── Repeat calls accumulate (the composable-tool blocker) ───────────────────


def test_accumulator_keeps_both_results_when_a_tool_is_called_twice():
    """Refining a search must not erase what the first call found.

    The accumulator was keyed by tool NAME and assigned, so a second call
    replaced the first. The real sequence that broke: look up "Acme" (3 deals),
    narrow to "Acme Renewal FY26" (0 deals) — and the turn then reported "there
    is nothing to report" while still holding the three cite ids it had just
    thrown away.

    This is a precondition for any composable query tool, which is MEANT to be
    called several times in a turn.
    """
    acc = StaffMindTurnAccumulator()
    acc.record_rows("find_records", [{"cite": "opportunity:1"}, {"cite": "opportunity:2"}])
    acc.record_rows("find_records", [])

    rows = acc.tool_results["find_records"]
    assert len(rows) == 2, "the second, empty call erased the first call's rows"
    assert acc.evidence_ids == {"opportunity:1", "opportunity:2"}
    # And the honest-empty law must not fire for a turn that DID find evidence.
    assert honest_empty_required(acc.tool_results) is False


def test_accumulator_trace_counts_every_call_not_just_the_last():
    acc = StaffMindTurnAccumulator()
    acc.record_rows("find_records", [{"cite": "opportunity:1"}])
    acc.record_rows("find_records", [{"cite": "opportunity:2"}, {"cite": "opportunity:3"}])
    assert acc.trace_tools["find_records"] == 3


def test_a_turn_whose_tools_all_returned_nothing_is_still_honest_empty():
    """The accumulation fix must not weaken the honest-empty law: genuinely
    empty is still genuinely empty."""
    acc = StaffMindTurnAccumulator()
    acc.record_rows("find_records", [])
    acc.record_rows("find_records", [])
    assert honest_empty_required(acc.tool_results) is True


# ── A crashed tool is visible, not silent ──────────────────────────────────


async def test_a_failing_tool_is_recorded_so_it_cannot_masquerade_as_out_of_scope():
    """A tool that raises must still reach the turn.

    Recording nothing left `tool_results` empty, which is indistinguishable
    from the model never calling a tool — so the turn answered with the
    out-of-scope lecture and told the user their QUESTION was the problem when
    the truth was a crash or a 30-second timeout.

    The row is non-evidence: visible to the model and the trace, never citable.
    """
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
    # Not citable — a failure must never become grounding.
    assert acc.evidence_ids == set()
    # ...and crucially NOT an empty turn, so the user is told the tool failed
    # rather than being told they asked something out of scope.
    assert honest_empty_required(acc.tool_results) is False


# ── Citations carry the record's NAME ──────────────────────────────────────


def test_accumulator_remembers_the_name_of_each_cited_record():
    """A citation should be able to read as the thing it points at.

    The rows always carried the record's name in `label`, but only the cite id
    was ever persisted — so the UI could show "Deal - 3f2a91c4" and nothing
    better. The accumulator now keeps the pairing.
    """
    acc = StaffMindTurnAccumulator()
    acc.record_rows(
        "opportunity_lookup",
        [{"cite": "opportunity:abc", "label": "Litware Logistics", "detail": "stage proposing"}],
    )
    assert acc.evidence_labels == {"opportunity:abc": "Litware Logistics"}


def test_extra_cites_do_not_borrow_the_parent_rows_name():
    """`extra_cites` point at OTHER records. Labelling them with the parent
    row's name would put the wrong name on a working link — worse than no name
    at all, because it looks authoritative."""
    acc = StaffMindTurnAccumulator()
    acc.record_rows(
        "revenue_briefing",
        [{"cite": "briefing:2026", "label": "Executive summary",
          "extra_cites": ["assessment:9", "opportunity:xyz"]}],
    )
    assert acc.evidence_ids == {"briefing:2026", "assessment:9", "opportunity:xyz"}
    assert acc.evidence_labels == {"briefing:2026": "Executive summary"}


def test_a_refusal_row_contributes_no_name():
    """Non-evidence rows are not citable, so they must not seed a label either
    — a stripped or refused source must never arrive looking well-sourced."""
    acc = StaffMindTurnAccumulator()
    acc.record_rows(
        "revenue_review",
        [{"cite": "revenue_review:leadership_only", "label": "Leadership only",
          "non_evidence": True}],
    )
    assert acc.evidence_labels == {}


# ── The tool contract can describe a query ─────────────────────────────────


def test_schema_still_emits_a_plain_scalar_for_the_original_tools():
    """The fourteen tools written against the flat vocabulary are untouched."""
    schema = staffmind_tool_input_schema("what_changed")
    assert schema["properties"]["hours"] == {"type": "integer"}
    assert schema["additionalProperties"] is False
    assert "required" not in schema, "an all-optional tool must not gain a required list"


def test_a_tool_can_describe_a_structured_argument():
    """Before this, a JSON schema could only say `{"type": "<scalar>"}` per
    argument, from a table keyed by argument NAME across every tool. A filter
    object, a list of stages, a grouping — none could be expressed, so they were
    described in English in the tool's prose and validated by nobody."""
    from src.agents import tools as tools_mod
    from src.services.staffmind_rules import ToolSpec

    # A name no real tool uses, saved and restored rather than deleted: this
    # probe once borrowed the name a real tool later took, and its `del` then
    # removed that tool from the catalogue for every test that ran after it.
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
        # `limit` has no fragment, so it keeps the historical scalar leaf.
        assert schema["properties"]["limit"] == {"type": "integer"}
        assert schema["required"] == ["entity"]
    finally:
        if previous is None:
            tools_mod.STAFFMIND_CATALOG.pop(probe, None)
        else:
            tools_mod.STAFFMIND_CATALOG[probe] = previous


def test_a_structured_value_is_never_silently_dropped_by_coercion():
    """`_ARG_TYPES` is keyed by argument NAME across every tool, so a tool
    declaring `limit` as an object would have had `int({...})` attempted on it
    — raising, and being dropped without a word. The tool then ran on its
    defaults and answered a question nobody asked: not an error, not the right
    answer, and invisible."""
    out = _typed({"limit": {"stage": ["proposing"]}, "hours": "24", "entity": "opportunities"})
    assert out["limit"] == {"stage": ["proposing"]}, "a structured arg was coerced away"
    assert out["hours"] == 24, "scalar coercion must still apply"
    assert out["entity"] == "opportunities"
    # A list survives too.
    assert _typed({"limit": ["a", "b"]})["limit"] == ["a", "b"]


def test_a_genuinely_bad_scalar_is_still_dropped_so_the_tool_default_wins():
    assert _typed({"hours": "not-a-number"}) == {}
