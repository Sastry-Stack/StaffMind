
from __future__ import annotations

import pathlib
import re

import pytest

from src.services.countries import ISO_3166_1

FRONTEND = (
    pathlib.Path(__file__).resolve().parents[1]
    / "frontend" / "src" / "lib" / "countries.ts"
)

_ENTRY = re.compile(
    r"""\{\s*code:\s*'([A-Z]{2})',\s*name:\s*(?:'([^']*)'|"([^"]*)")\s*\}"""
)


def _frontend_countries() -> dict[str, str]:
    src = FRONTEND.read_text(encoding="utf-8")
    found = {code: (a or b) for code, a, b in _ENTRY.findall(src)}
    declared = src.count("{ code: '")
    assert len(found) == declared, f"parsed {len(found)} of {declared} entries"
    return found


@pytest.mark.skipif(
    not FRONTEND.exists(),
    reason="frontend not checked out (backend-only container)",
)
def test_the_backend_and_frontend_country_lists_are_identical():
    front = _frontend_countries()
    assert front == ISO_3166_1, (
        "country lists have drifted — regenerate the backend module from the "
        "frontend list rather than editing either by hand"
    )
