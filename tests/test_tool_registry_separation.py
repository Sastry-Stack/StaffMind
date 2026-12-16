"""Tool Registry separation (ADR-009 item 1) — the tools are owned by neither
agent, shared by both, typed, and single-implementation. Pure/structural."""

from __future__ import annotations

import inspect
import typing
import uuid
from types import SimpleNamespace

from src.agents.tools import (
    StaffMindTurnAccumulator,
    build_staffmind_runtime_tools,
    build_read_only_runtime_tools,
    registered_tool_names,
)
from src.services.agent_read_tools import AgentReadTools, ToolRow, ToolRows
from src.services.base import ActorContext


def _actor() -> ActorContext:
    return ActorContext(
        org_id=uuid.uuid4(), user_id=uuid.uuid4(), role="sales_rep",
        region_id=uuid.uuid4(), is_restricted_partner=False,
    )


def test_tools_are_not_owned_by_staffmind():
    """AskStaffMindService no longer hosts ANY tool implementation — the impls
    moved to the shared AgentReadTools host."""
    from src.services.ask_staffmind_service import AskStaffMindService

    assert not [m for m in dir(AskStaffMindService) if m.startswith("_tool_")], (
        "AskStaffMindService must not own any _tool_* implementation (moved to "
        "AgentReadTools)."
    )


def test_every_registered_tool_resolves_on_the_shared_host():
    """One implementation per registered tool, all on AgentReadTools."""
    for name in registered_tool_names():
        method = getattr(AgentReadTools, f"_tool_{name}", None)
        assert callable(method), f"tool {name!r} must resolve to AgentReadTools._tool_{name}"


def test_analyst_does_not_depend_on_staffmind():
    """The researcher builds the SHARED host, never Ask StaffMind."""
    src = inspect.getsource(
        __import__("src.services.analyst_service", fromlist=["x"])
    )
    assert "AgentReadTools" in src
    assert "AskStaffMindService" not in src, (
        "the Analyst must not import or construct AskStaffMindService — tools are "
        "shared, not owned by StaffMind."
    )


def test_read_only_builder_has_no_governed_write_tools():
    host = AgentReadTools(session=None, actor=_actor())
    specs = build_read_only_runtime_tools(
        host, SimpleNamespace(anchors={}), StaffMindTurnAccumulator()
    )
    assert specs
    assert all(not s.governed_write for s in specs), (
        "the shared read surface (used by both agents) must expose no "
        "governed-write tools."
    )
    # It carries exactly the registered read tools.
    assert {s.name for s in specs} == set(registered_tool_names())


def test_staffmind_builder_adds_only_the_two_governed_proposals():
    staffmind_svc = SimpleNamespace(session=None, actor=_actor())
    specs = build_staffmind_runtime_tools(
        staffmind_svc, SimpleNamespace(anchors={}), StaffMindTurnAccumulator()
    )
    writes = [s.name for s in specs if s.governed_write]
    assert set(writes) == {"propose_create_task", "propose_follow_up"}, (
        "StaffMind adds exactly its two governed action PROPOSALS on top of the "
        "shared read tools."
    )
    # Read tools are shared (same set as the read-only builder).
    reads = {s.name for s in specs if not s.governed_write}
    assert reads == set(registered_tool_names())


def test_output_type_is_declared():
    """Typed outputs: a tool row is a ToolRow (TypedDict) and ToolRows is the
    list alias the dispatch + accumulator use."""
    assert typing.is_typeddict(ToolRow)
    assert "cite" in ToolRow.__annotations__
    assert ToolRows == list[ToolRow]
