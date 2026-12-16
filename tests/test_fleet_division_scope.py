"""The nightly fleet must not fold Staffing rows into Services truth.

THE LEAK
--------
`db/division_scope.py` leaves a session with NO division unfiltered, and calls
that "the system actor's view". For work that serves everybody — dispatching a
notification, retrying a Teams channel — that is right.

It is wrong for work that WRITES Services truth. `_snapshot_revenue_all_orgs`
and `_autonomous_ops_nightly_all_orgs` read accounts, leads, opportunities and
activities and persist the result into `revenue_snapshots`, `revenue_reviews`
and `operations_reviews`. Those three tables have no `division` column.

That asymmetry is what makes it serious rather than untidy: a request-side
filter can hide a Staffing row from a Services page, but it cannot un-add it
from a number that was computed last night and stored. A CRO opening Mission
Control would read Staffing accounts inside the Services forecast, with no
surface anywhere saying so.

THE DECISION, PER JOB
---------------------
`SERVICES_TRUTH_JOBS` is a deliberate list, not a blanket rule. Notification
dispatch, digests and the Teams retry stay unpinned because their recipients
include Staffing people, and pinning them would quietly stop delivering to
half the organisation — the opposite failure, and just as silent.

WHY SERVICES AND NOT A PER-DIVISION LOOP
----------------------------------------
Because the Services revenue model is currently the only one. Staffing has no
targets, no forecast and no Book of Business; its money lives on requirements
and stops there. A per-division loop would compute a second set of numbers
from formulas that do not exist. When Staffing revenue reporting is built it
earns its own cadence.
"""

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
    """Every session they open is pinned, not just the one someone remembered."""
    body = _body_source(name)
    assert "get_session_factory()()" not in body, (
        f"{name} opens an UNFILTERED session — it would sweep Staffing rows "
        "into Services output. Use services_session()."
    )
    assert "services_session()" in body


def test_the_pin_is_services():
    """`services_session` must pin Services specifically.

    A helper that pinned the wrong division, or quietly stopped pinning, would
    leave every test above passing on the name alone.
    """
    body = _body_source("services_session")
    assert "set_session_division(session, SERVICES)" in body


@pytest.mark.parametrize("name", sorted(_all_fleet_loops()))
def test_every_fleet_loop_has_had_the_decision_made_for_it(name: str):
    """A new `*_all_orgs` job must be classified, not defaulted.

    This is the part that outlives today's fix. Without it, the next fleet
    loop inherits the unfiltered default silently — which is exactly how this
    one happened.

    The jobs NOT in `SERVICES_TRUTH_JOBS` are deliberately unpinned, and named
    here so the list cannot be padded without an edit that says so.
    """
    serves_everyone = {
        "_dispatch_pending_notifications_all_orgs",
        "_dispatch_digests_all_orgs",
        "_retry_pending_teams_channels_all_orgs",
        # Company research: watches only subjects in RESEARCH_DIVISIONS and
        # writes each sweep in the SUBJECT's division (adopt_division), so it
        # serves whichever divisions research is open to — not Services truth.
        "_research_watch_all_orgs",
    }
    assert name in set(fleet.SERVICES_TRUTH_JOBS) | serves_everyone, (
        f"{name} is a new fleet loop with no division decision. Add it to "
        "SERVICES_TRUTH_JOBS if its output is Services truth, or to the "
        "`serves_everyone` set here with the reason it serves both divisions."
    )


def test_recipient_facing_jobs_are_not_pinned():
    """The control, and the reason the pinning above is a decision.

    Pinning everything would pass every other test in this file and stop
    Staffing users receiving anything at all.
    """
    for name in (
        "_dispatch_pending_notifications_all_orgs",
        "_dispatch_digests_all_orgs",
    ):
        assert name not in fleet.SERVICES_TRUTH_JOBS
        assert "services_session()" not in _body_source(name)


# ── The route and the service must accept the same periods ───────────────────


def test_every_period_the_routes_accept_is_one_the_rules_understand():
    """A value the API admits and the code beneath it refuses is a 422 with a
    message nobody can act on.

    That is exactly what shipped: the route pattern gained `week`, the Today
    page offered it, and `_period_start` — a third copy of the window maths —
    still raised "Period must be month, quarter, year or all". The copies are
    gone; this keeps the two ends in step.
    """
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
            # Must not raise. `all` legitimately returns (None, None).
            staffing_rules.period_window(now, period)
