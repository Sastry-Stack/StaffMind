"""The frontend RBAC mirror must match the backend it claims to mirror.

`frontend/src/lib/roles.ts` says at the top that it mirrors the gates in
`src/services/base.py`, and the UI hides controls based on it. Nothing held it
to that claim from the side that matters. `roles.test.ts` compares the mirror
against a hand-TRANSCRIBED copy of the backend lists — which is a copy of a
copy: when `REGION_SCOPED_ROLES` was narrowed on 2026-08-12 (sales_rep and
sales_manager became cross-region), the transcription went stale with it and
every one of those assertions kept passing while the region picker showed a rep
exactly ONE region the API would have accepted any of.

This test is the missing half: it reads BOTH real sources — the Python
constants by import, the TypeScript ones by parsing the file — so a change to
either side that isn't made on the other fails here and names the difference.

A drift in this direction is not cosmetic. The server is the security boundary,
so a stale mirror never grants anything; it REFUSES what the server permits,
silently, with no error text to explain the missing option. That reads to a user
as a broken screen, and it is the hardest kind of bug to report.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from src.services.base import (
    CATALOG_CREATE_ROLES,
    CONTACT_WRITE_ROLES,
    DELETE_ROLES,
    LEAD_OWNER_ROLES,
    LEAD_WRITE_ROLES,
    OPPORTUNITY_OWNER_ROLES,
    PIPELINE_WRITE_ROLES,
    REGION_SCOPED_ROLES,
)

_ROLES_TS = Path(__file__).resolve().parents[1] / "frontend" / "src" / "lib" / "roles.ts"


def _parse_ts_array(name: str, source: str) -> set[str]:
    """Pull `export const NAME = [ 'a', 'b' ] as const;` out of roles.ts.

    Deliberately a parser and not an import: the point is to read the file the
    browser actually ships, without a build step in the way. Arrays defined by
    spreading another (`[...PIPELINE_WRITE_ROLES, 'marketing_lead']`) are
    resolved by recursing into the referenced name.
    """
    match = re.search(
        rf"export const {re.escape(name)}\s*=\s*\[(.*?)\]\s*as const;",
        source,
        re.DOTALL,
    )
    if match is None:
        raise AssertionError(
            f"{name} is not defined in {_ROLES_TS.name}. If it was renamed or "
            "removed, this mirror test must be updated with it."
        )
    body = match.group(1)
    roles = set(re.findall(r"'([a-z_]+)'", body))
    for spread in re.findall(r"\.\.\.([A-Z_]+)", body):
        roles |= _parse_ts_array(spread, source)
    return roles


@pytest.fixture(scope="module")
def ts_source() -> str:
    """The mirror file's text, or a skip when there is no frontend tree.

    The api image ships `src/` and `tests/` but not `frontend/`, so a run
    inside that container has nothing to compare against. That is an absent
    ENVIRONMENT, not a passing check — skip it there and say so. CI checks out
    the whole repo, which is where this test is meant to bite.

    If the frontend tree exists but this file does not, that is a REAL failure:
    the mirror was moved or renamed and this guard stopped guarding it.
    """
    if not _ROLES_TS.parents[2].exists():  # frontend/ absent entirely
        pytest.skip(
            "no frontend/ tree in this environment (backend-only container); "
            "the mirror is checked in CI, which checks out the full repo"
        )
    assert _ROLES_TS.exists(), (
        f"{_ROLES_TS} is missing while frontend/ exists — the RBAC mirror was "
        "moved or renamed and this guard must be pointed at its new home."
    )
    return _ROLES_TS.read_text(encoding="utf-8")


#: Backend-only roles the UI is RIGHT to omit: non-interactive service actors
#: that authenticate for webhook ingest and never drive a browser. Listing them
#: as an explicit, named exception (rather than unioning them away) keeps the
#: carve-out visible — anything NOT named here that drifts still fails.
_SERVICE_ACTORS = {"delivery_pmo_system"}


@pytest.mark.parametrize(
    ("ts_name", "backend"),
    [
        ("REGION_SCOPED_ROLES", REGION_SCOPED_ROLES),
        ("CATALOG_CREATE_ROLES", CATALOG_CREATE_ROLES),
        ("PIPELINE_WRITE_ROLES", PIPELINE_WRITE_ROLES),
        ("LEAD_WRITE_ROLES", LEAD_WRITE_ROLES),
        ("CONTACT_WRITE_ROLES", CONTACT_WRITE_ROLES),
        ("MANAGER_PLUS_ROLES", DELETE_ROLES),
        # Reassignment TARGET sets (2026-08-25). The owner picker is filtered by
        # these, so a stale mirror hides a legitimate owner the API would have
        # accepted — the exact failure mode this module exists to catch.
        ("OPPORTUNITY_OWNER_ROLES", OPPORTUNITY_OWNER_ROLES),
        ("LEAD_OWNER_ROLES", LEAD_OWNER_ROLES),
    ],
)
def test_frontend_mirror_matches_backend(
    ts_name: str, backend: object, ts_source: str
) -> None:
    frontend = _parse_ts_array(ts_name, ts_source)
    expected = set(backend) - _SERVICE_ACTORS  # type: ignore[arg-type]
    assert frontend == expected, (
        f"{ts_name} in roles.ts has drifted from the backend.\n"
        f"  only in frontend: {sorted(frontend - expected)}\n"
        f"  only in backend : {sorted(expected - frontend)}"
    )


def test_region_scoped_roles_do_not_silently_regain_members(ts_source: str) -> None:
    """The specific regression, pinned by name.

    sales_rep and sales_manager read and write every region as of 2026-08-12.
    Putting either back into the frontend's region-scoped list — without the
    matching backend change — re-breaks the region picker in exactly the way
    that produced "I still can't see all regions".
    """
    scoped = _parse_ts_array("REGION_SCOPED_ROLES", ts_source)
    assert "sales_rep" not in scoped
    assert "sales_manager" not in scoped
    # The two that ARE still scoped, so a blanket deletion doesn't pass either.
    assert scoped == {"pre_sales", "restricted_partner"}


_ROLE_GATES_TS = _ROLES_TS.parent / "roleGates.ts"


def test_research_spend_roles_mirror_the_ledger_gate(ts_source: str) -> None:
    """The Following page offers its Spend tab to RESEARCH_SPEND_ROLES; the
    ledger refuses everyone outside MONEY_ROLES. A stale mirror either shows a
    rep a tab that only 403s or hides the tab from a manager who may read it."""
    from src.services.research_ledger_service import MONEY_ROLES

    match = re.search(
        r"export const RESEARCH_SPEND_ROLES(?::\s*string\[\])?\s*=\s*\[(.*?)\]",
        _ROLE_GATES_TS.read_text(encoding="utf-8"),
        re.DOTALL,
    )
    assert match is not None, "RESEARCH_SPEND_ROLES is not defined in roleGates.ts"
    frontend = set(re.findall(r"'([a-z_]+)'", match.group(1)))
    assert frontend == set(MONEY_ROLES) - _SERVICE_ACTORS, (
        f"RESEARCH_SPEND_ROLES drifted from MONEY_ROLES.\n"
        f"  only in frontend: {sorted(frontend - set(MONEY_ROLES))}\n"
        f"  only in backend : {sorted(set(MONEY_ROLES) - _SERVICE_ACTORS - frontend)}"
    )
