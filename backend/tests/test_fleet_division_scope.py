
from __future__ import annotations

import ast
import inspect
from pathlib import Path

import pytest

from src.jobs import tasks as fleet

_SOURCE = Path(inspect.getfile(fleet)).read_text(encoding="utf-8")
_TREE = ast.parse(_SOURCE)


def _body_source(name: str) -> str:
    for node in ast.walk(_TREE):
        if isinstance(node, (ast.AsyncFunctionDef, ast.FunctionDef)) and node.name == name:
            return ast.get_source_segment(_SOURCE, node) or ""
    raise AssertionError(f"{name} not found in src/jobs/tasks.py")


def _all_fleet_loops() -> set[str]:
    return {
        node.name
        for node in ast.walk(_TREE)
        if isinstance(node, (ast.AsyncFunctionDef, ast.FunctionDef))
        and node.name.startswith("_")
        and node.name.endswith("_all_orgs")
    }


@pytest.mark.parametrize("name", sorted(fleet.SERVICES_TRUTH_JOBS))
def test_services_truth_jobs_read_only_the_services_partition(name: str):
    body = _body_source(name)
    assert "get_session_factory()()" not in body, (
        f"{name} opens an UNFILTERED session — it would sweep Staffing rows "
        "into Services output. Use services_session()."
    )
    assert "services_session()" in body


def test_the_pin_is_services():
    body = _body_source("services_session")
    assert "set_session_division(session, SERVICES)" in body


@pytest.mark.parametrize("name", sorted(_all_fleet_loops()))
def test_every_fleet_loop_has_had_the_decision_made_for_it(name: str):
    serves_everyone = {
        "_dispatch_pending_notifications_all_orgs",
        "_dispatch_digests_all_orgs",
        "_retry_pending_teams_channels_all_orgs",
        "_research_watch_all_orgs",
    }
    assert name in set(fleet.SERVICES_TRUTH_JOBS) | serves_everyone, (
        f"{name} is a new fleet loop with no division decision. Add it to "
        "SERVICES_TRUTH_JOBS if its output is Services truth, or to the "
        "`serves_everyone` set here with the reason it serves both divisions."
    )


def test_recipient_facing_jobs_are_not_pinned():
    for name in (
        "_dispatch_pending_notifications_all_orgs",
        "_dispatch_digests_all_orgs",
    ):
        assert name not in fleet.SERVICES_TRUTH_JOBS
        assert "services_session()" not in _body_source(name)


def test_every_period_the_routes_accept_is_one_the_rules_understand():
    import re
    from datetime import datetime
    from pathlib import Path

    from src.services import staffing_rules

    router = (Path(__file__).resolve().parents[1] / "src/routers/staffing.py").read_text(
        encoding="utf-8"
    )
    patterns = re.findall(r'pattern="\^\(([a-z|]+)\)\$"', router)
    period_sets = [p for p in patterns if "month" in p and "quarter" in p]
    assert period_sets, "no period pattern found — did the query parameter move?"

    now = datetime(2026, 12, 3, 9, 0)
    for spec in period_sets:
        for period in spec.split("|"):
            staffing_rules.period_window(now, period)
