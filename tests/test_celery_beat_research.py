"""The watch sweep is scheduled, and the schedule is operator config only."""

from __future__ import annotations

import re
from pathlib import Path

from celery.schedules import crontab

from src.core.config import get_settings
from src.jobs.celery_app import celery_app

ROOT = Path(__file__).resolve().parents[1]


def test_the_beat_entry_exists_and_never_names_a_cadence_on_any_api_response():
    entry = celery_app.conf.beat_schedule["research-watch"]
    assert entry["task"] == "src.jobs.tasks.research_watch_all_orgs"
    every = get_settings().RESEARCH_WATCH_EVERY_HOURS
    assert isinstance(entry["schedule"], crontab)
    assert entry["schedule"]._orig_hour == f"*/{every}"
    assert entry["schedule"]._orig_minute == 20

    pattern = re.compile(r"\bevery\b[^\n]{0,40}\bhours?\b|\bhours?\b[^\n]{0,40}\bevery\b", re.I)
    files = [ROOT / "src/routers/research.py", *sorted((ROOT / "src/services").glob("research*.py"))]
    offenders = [f"{f.name}: {m.group(0)}" for f in files
                 for m in pattern.finditer(f.read_text())]
    assert offenders == []
