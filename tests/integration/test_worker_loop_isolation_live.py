"""Regression: the Celery worker bridge (`_run`) must isolate event loops
across sequential tasks.

Leadership stress test F1: `process_transcript` failed in the real worker with
`RuntimeError: got Future attached to a different loop` / `Event loop is closed`
because the module-level async engine's connection pool bound to the first
task's event loop, and a later `asyncio.run()` (new loop) reused a pooled
connection from the dead loop.

These are SYNC tests on purpose — they call `_run` (which does `asyncio.run`),
so they must not run inside an event loop. They use the module engine (what the
worker uses), not the per-test fixture engine.
"""

from __future__ import annotations

import pytest
from sqlalchemy import text

pytestmark = pytest.mark.integration


async def _touch_db() -> int:
    from src.db.session import get_session_factory

    async with get_session_factory()() as s:
        return (await s.execute(text("select 1"))).scalar_one()


def test_run_bridge_isolates_loops_across_sequential_tasks():
    """Three sequential Celery-style tasks each open a session on their own
    fresh event loop. Before the fix, the 2nd raised 'attached to a different
    loop'."""
    from src.jobs.tasks import _run

    assert _run(_touch_db()) == 1
    assert _run(_touch_db()) == 1
    assert _run(_touch_db()) == 1


def test_run_bridge_resets_engine_between_tasks():
    """After each `_run`, the module engine + session factory are reset, so the
    next task rebuilds them bound to its own loop (the mechanism of the fix)."""
    import src.db.session as sess
    from src.jobs.tasks import _run

    _run(_touch_db())
    assert sess._engine is None
    assert sess._session_factory is None
