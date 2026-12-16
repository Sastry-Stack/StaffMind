"""The two country lists must agree.

`src/services/countries.py` normalises every write; `frontend/src/lib/
countries.ts` is what the picker offers. Two lists of the same thing in two
languages, and they drift silently: the picker would offer a name the server
does not recognise, which is then stored AS GIVEN (unrecognised values are kept,
never dropped) — so the column ends up holding two spellings of one country and
the filter shows both. Exactly the mess normalising exists to prevent, arrived
at through the UI rather than an import.

The backend module was GENERATED from the frontend list, so they agreed on the
day this landed. This test is what keeps them agreeing, and it follows the
repo's own precedent: `test_agent_activity_label_parity.py` reads a frontend
file for the same reason.

If this fails, regenerate rather than hand-editing — a hand-edit is how the
next drift starts.
"""

from __future__ import annotations

import pathlib
import re

import pytest

from src.services.countries import ISO_3166_1

FRONTEND = (
    pathlib.Path(__file__).resolve().parents[1]
    / "frontend" / "src" / "lib" / "countries.ts"
)

#: Both quote styles: "Côte d'Ivoire" is double-quoted because its name holds
#: an apostrophe, and a single-quote-only pattern skips exactly that country —
#: which is how it went missing from the generated module in the first place.
_ENTRY = re.compile(
    r"""\{\s*code:\s*'([A-Z]{2})',\s*name:\s*(?:'([^']*)'|"([^"]*)")\s*\}"""
)


def _frontend_countries() -> dict[str, str]:
    src = FRONTEND.read_text(encoding="utf-8")
    found = {code: (a or b) for code, a, b in _ENTRY.findall(src)}
    # A parse that quietly returns 248 of 249 entries would make this test
    # pass while the lists differ by one country.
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
