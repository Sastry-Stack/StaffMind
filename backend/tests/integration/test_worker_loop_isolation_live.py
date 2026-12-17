
from __future__ import annotations

import pytest
from sqlalchemy import text

pytestmark = pytest.mark.integration


async def _touch_db() -> int:
    from src.db.session import get_session_factory

    async with get_session_factory()() as s:
        return (await s.execute(text("select 1"))).scalar_one()


def test_run_bridge_isolates_loops_across_sequential_tasks():
    from src.jobs.tasks import _run

    assert _run(_touch_db()) == 1
    assert _run(_touch_db()) == 1
    assert _run(_touch_db()) == 1


def test_run_bridge_resets_engine_between_tasks():
    import src.db.session as sess
    from src.jobs.tasks import _run

    _run(_touch_db())
    assert sess._engine is None
    assert sess._session_factory is None
